"""Text-to-speech: Kokoro (ONNX, CPU only) by default, with Piper, Windows SAPI and AllTalk as the
other choices, plus the playback queue.

Why CPU only: KSP with 4K texture mods already uses about 13 of 16 GB of video memory. Kokoro runs
through the CPU `onnxruntime` wheel with `providers=["CPUExecutionProvider"]`, 4 threads by default,
and startup refuses to continue if onnxruntime reports anything else. The official PyTorch `kokoro`
package is deliberately not used: it pulls PyTorch and picks CUDA by itself.

Order for every spoken callout:
    pronunciations -> split into sentences -> speak each one -> join with silence -> Kerbal pitch
    -> radio effect (squelch, band-pass, static, end beep).
"""
from __future__ import annotations

import io
import logging
import re
import socket
import threading
import time
import traceback
import urllib.request
from collections import deque
from pathlib import Path
from typing import Callable, Optional

import numpy as np
import yaml

from . import radio

log = logging.getLogger("jebcom.tts")

ROOT = Path(__file__).resolve().parent.parent
VOICES_DIR = ROOT / "voices"
PRONUNCIATIONS_PATH = ROOT / "pronunciations.yaml"

TTS_DEFAULTS: dict = {
    "engine": "kokoro",          # kokoro, piper, sapi, alltalk
    "voice": "bm_george",        # Kokoro voice (bm_ voices are British)
    "speed": 0.9,
    "lang": "",                  # "" = work it out from the voice (bm_ -> en-gb)
    "threads": 4,                # onnxruntime CPU threads, so speech cannot starve KSP
    "gap_period_ms": 350,        # silence after a sentence that ends in . or ?
    "gap_bang_ms": 500,          # after a sentence that ends in !
    "gap_countdown_ms": 500,     # before a countdown number
    "radio_effect": True,
    "static_amount": 30,
    "kerbal_mode": False,
    "pitch_semitones": 4,
    "babble": "off",             # off, rare, occasional, chatty
    "muted": False,
    "piper_voice": "en_US-lessac-medium",
    "alltalk_url": "http://127.0.0.1:7851",
}

BABBLE_INTERVALS = {"rare": (25.0, 50.0), "occasional": (10.0, 20.0), "chatty": (4.0, 9.0)}
FALLBACK_ORDER = ["kokoro", "piper", "sapi"]
MAX_PENDING = 3                  # spoken callouts waiting their turn; older ones are dropped


class EngineError(Exception):
    """An engine cannot run. The message is plain language for the user."""


# ---------------------------------------------------------------- pronunciations

class Pronunciations:
    """Respellings for words Kokoro says wrongly (pronunciations.yaml). Applied to the text sent to
    the voice ONLY, never to the log, captions or the LLM prompt. Whole words, any case, longest
    match first, one pass (a respelling is never respelled again). The file is re-read when edited."""

    def __init__(self, path: Path = PRONUNCIATIONS_PATH):
        self.path = Path(path)
        self._mtime = None
        self._regex = None
        self._map: dict = {}

    def _load(self) -> None:
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            self._mtime, self._regex, self._map = None, None, {}
            return
        if mtime == self._mtime:
            return
        self._mtime = mtime
        try:
            raw = yaml.safe_load(self.path.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001 - a typo in the file must not stop the voice
            log.warning("Could not read %s; speaking without respellings.", self.path)
            raw = {}
        if not isinstance(raw, dict):
            raw = {}
        entries = {str(k): str(v) for k, v in raw.items() if v is not None and str(k)}
        self._map = {k.lower(): v for k, v in entries.items()}
        parts = []
        for key in sorted(entries, key=len, reverse=True):
            left = r"(?<![\w'])" if re.match(r"\w", key[0]) else ""
            right = r"(?![\w'])" if re.match(r"\w", key[-1]) else ""
            parts.append(left + re.escape(key) + right)
        self._regex = re.compile("|".join(parts), re.IGNORECASE) if parts else None

    def apply(self, text: str) -> str:
        self._load()
        if not self._regex:
            return text
        return self._regex.sub(lambda m: self._map.get(m.group(0).lower(), m.group(0)), text)


# ---------------------------------------------------------------- sentences and silence

_NUMBER_WORDS = set(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty".split())


def split_sentences(text: str) -> list:
    """Split after . ! ? followed by a space. "24.5" has no space after its dot, so it stays whole."""
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s.strip()]


def is_countdown(sentence: str) -> bool:
    """A lone number: "10", "Three.", "T minus 10". Countdown numbers get a longer pause before them."""
    s = re.sub(r"[^\w\s-]", "", sentence.lower()).strip()
    s = re.sub(r"^t[\s-]*minus\s+", "", s)
    return bool(re.fullmatch(r"\d{1,3}", s) or s in _NUMBER_WORDS)


def gap_ms_after(sentence: str, next_sentence: Optional[str], cfg: dict) -> int:
    if next_sentence is None:
        return 0                                       # nothing after the last sentence: the beep follows
    if is_countdown(next_sentence):
        return int(cfg["gap_countdown_ms"])
    return int(cfg["gap_bang_ms"] if sentence.rstrip().endswith("!") else cfg["gap_period_ms"])


def join_with_gaps(sentences: list, parts: list, sr: int, cfg: dict) -> np.ndarray:
    """Join the spoken sentences with exact silences (zeros at the sample rate)."""
    out = []
    for i, audio in enumerate(parts):
        out.append(np.asarray(audio, dtype=np.float32))
        nxt = sentences[i + 1] if i + 1 < len(sentences) else None
        ms = gap_ms_after(sentences[i], nxt, cfg)
        if ms > 0:
            out.append(np.zeros(int(sr * ms / 1000), dtype=np.float32))
    return np.concatenate(out) if out else np.zeros(0, dtype=np.float32)


def compose_callout(text: str, synth: Callable, pron: Pronunciations, cfg: dict) -> tuple:
    """Speak `text` sentence by sentence and join the pieces. Returns (audio, sample_rate)."""
    sentences = split_sentences(pron.apply(text))
    if not sentences:
        raise ValueError("There is nothing to say.")
    parts, sr = [], None
    for s in sentences:
        audio, rate = synth(s)
        if sr is not None and rate != sr:
            raise EngineError("The voice changed sample rate in the middle of a callout.")
        sr = rate
        parts.append(audio)
    return join_with_gaps(sentences, parts, sr, cfg), sr


# ---------------------------------------------------------------- engines

def kokoro_lang(cfg: dict) -> str:
    return cfg.get("lang") or ("en-gb" if str(cfg.get("voice", "")).startswith("b") else "en-us")


class KokoroEngine:
    name, label = "kokoro", "Kokoro (CPU)"

    def __init__(self, cfg: dict, voices_dir: Path):
        self.cfg, self.voices_dir = cfg, Path(voices_dir)
        self.kokoro = None
        self.providers: list = []

    @staticmethod
    def check(voices_dir: Path) -> tuple:
        missing = [n for n in ("kokoro-v1.0.onnx", "voices-v1.0.bin") if not (Path(voices_dir) / n).exists()]
        if missing:
            return False, "The Kokoro voice files are missing from the voices folder. Run setup.bat again to download them."
        return True, ""

    def load(self, cfg: dict) -> None:
        ok, why = self.check(self.voices_dir)
        if not ok:
            raise EngineError(why)
        import onnxruntime as ort
        from kokoro_onnx import Kokoro
        so = ort.SessionOptions()
        so.intra_op_num_threads = int(cfg.get("threads", 4))
        so.inter_op_num_threads = 1
        session = ort.InferenceSession(str(self.voices_dir / "kokoro-v1.0.onnx"), sess_options=so,
                                       providers=["CPUExecutionProvider"])
        self.providers = list(session.get_providers())
        log.info("Kokoro onnxruntime providers: %s, threads: %s", self.providers, so.intra_op_num_threads)
        if self.providers != ["CPUExecutionProvider"]:
            raise EngineError(f"Kokoro is not running on the CPU (providers: {self.providers}). "
                              "That could use the video card KSP needs, so it was not started.")
        self.kokoro = Kokoro.from_session(session, str(self.voices_dir / "voices-v1.0.bin"))
        voices = self.kokoro.get_voices()
        if cfg["voice"] not in voices:
            raise EngineError(f"The voice '{cfg['voice']}' is not in the Kokoro voices file. Pick another voice "
                              f"(for example bm_george).")
        try:                                                  # a test line proves eSpeak works too
            self.synth("Radio check.", cfg)
        except Exception as exc:  # noqa: BLE001
            raise EngineError(
                f"Kokoro could not speak a test line ({type(exc).__name__}). If this is about eSpeak, install "
                "the eSpeak NG MSI from https://github.com/espeak-ng/espeak-ng/releases and set "
                "PHONEMIZER_ESPEAK_LIBRARY to C:\\Program Files\\eSpeak NG\\libespeak-ng.dll") from exc

    def synth(self, text: str, cfg: dict) -> tuple:
        # Sentence gaps are ours (compose_callout), so Kokoro's own sentence pause is switched off.
        samples, sr = self.kokoro.create(text, voice=cfg["voice"], speed=float(cfg["speed"]),
                                         lang=kokoro_lang(cfg), sentence_pause=0.0)
        return np.asarray(samples, dtype=np.float32), int(sr)


class PiperEngine:
    name, label = "piper", "Piper (CPU)"

    def __init__(self, cfg: dict, voices_dir: Path):
        self.voices_dir = Path(voices_dir)
        self.voice = None

    def _path(self, cfg: dict) -> Path:
        return self.voices_dir / f"{cfg.get('piper_voice', 'en_US-lessac-medium')}.onnx"

    @classmethod
    def check_for(cls, voices_dir: Path, cfg: dict) -> tuple:
        p = Path(voices_dir) / f"{cfg.get('piper_voice', 'en_US-lessac-medium')}.onnx"
        if not p.exists() or not Path(str(p) + ".json").exists():
            return False, "The Piper voice is not downloaded. Run setup.bat again to get it."
        return True, ""

    def load(self, cfg: dict) -> None:
        ok, why = self.check_for(self.voices_dir, cfg)
        if not ok:
            raise EngineError(why)
        from piper_tts import PiperVoice
        self.voice = PiperVoice.load(self._path(cfg), use_cuda=False)      # never CUDA

    def synth(self, text: str, cfg: dict) -> tuple:
        chunks = list(self.voice.synthesize(text))
        if not chunks:
            raise EngineError("Piper returned no audio.")
        audio = np.concatenate([np.asarray(c.audio_float_array, dtype=np.float32).reshape(-1) for c in chunks])
        return audio, int(chunks[0].sample_rate)


class SapiEngine:
    """Windows' built-in voice through pyttsx3. Always there; no model files."""
    name, label = "sapi", "Windows voice (SAPI)"

    def __init__(self, cfg: dict, voices_dir: Path):
        pass

    @staticmethod
    def check() -> tuple:
        try:
            import pyttsx3  # noqa: F401
            return True, ""
        except Exception:  # noqa: BLE001
            return False, "The Windows voice library (pyttsx3) is not installed. Run setup.bat again."

    def load(self, cfg: dict) -> None:
        ok, why = self.check()
        if not ok:
            raise EngineError(why)

    def synth(self, text: str, cfg: dict) -> tuple:
        import tempfile

        import pyttsx3
        import soundfile as sf
        com = None
        try:
            import comtypes                   # SAPI is COM; every thread must start it
            comtypes.CoInitialize()
            com = comtypes
        except Exception:  # noqa: BLE001
            pass
        fd, path = tempfile.mkstemp(suffix=".wav", prefix="jebcom_sapi_")
        try:
            import os
            os.close(fd)
            engine = pyttsx3.init()
            engine.setProperty("rate", 175)
            engine.save_to_file(text, path)
            engine.runAndWait()
            engine.stop()
            data, sr = sf.read(path, dtype="float32")
        finally:
            try:
                Path(path).unlink()
            except OSError:
                pass
            if com is not None:
                try:
                    com.CoUninitialize()
                except Exception:  # noqa: BLE001
                    pass
        if data.ndim > 1:
            data = data.mean(axis=1)
        return data.astype(np.float32), int(sr)


class AllTalkEngine:
    """Optional: AllTalk's OpenAI-style speech endpoint, only if it is already running.
    NOT tested against a real AllTalk (none was running when this was written)."""
    name, label = "alltalk", "AllTalk (if running)"

    def __init__(self, cfg: dict, voices_dir: Path):
        pass

    @staticmethod
    def check(cfg: dict) -> tuple:
        url = cfg.get("alltalk_url", "http://127.0.0.1:7851")
        host_port = re.sub(r"^https?://", "", url).split("/")[0]
        host, _, port = host_port.partition(":")
        try:
            with socket.create_connection((host, int(port or 80)), timeout=0.4):
                return True, ""
        except OSError:
            return False, f"AllTalk is not running at {url}. Start it first, or pick another voice engine."

    def load(self, cfg: dict) -> None:
        ok, why = self.check(cfg)
        if not ok:
            raise EngineError(why)

    def synth(self, text: str, cfg: dict) -> tuple:
        import json

        import soundfile as sf
        url = cfg.get("alltalk_url", "http://127.0.0.1:7851").rstrip("/") + "/v1/audio/speech"
        body = json.dumps({"model": "tts-1", "input": text, "voice": "alloy", "response_format": "wav"}).encode()
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data, sr = sf.read(io.BytesIO(resp.read()), dtype="float32")
        if data.ndim > 1:
            data = data.mean(axis=1)
        return data, int(sr)


ENGINE_CLASSES = {"kokoro": KokoroEngine, "piper": PiperEngine, "sapi": SapiEngine, "alltalk": AllTalkEngine}
ENGINE_LABELS = {k: v.label for k, v in ENGINE_CLASSES.items()}


def engine_availability(cfg: dict, voices_dir: Path = VOICES_DIR) -> dict:
    """{engine: (available, plain reason)} without loading anything (for the dropdown)."""
    return {
        "kokoro": KokoroEngine.check(voices_dir),
        "piper": PiperEngine.check_for(voices_dir, cfg),
        "sapi": SapiEngine.check(),
        "alltalk": AllTalkEngine.check(cfg),
    }


class SynthManager:
    """Loads the chosen engine on first use. If it cannot start, falls back Kokoro -> Piper -> Windows
    voice and remembers why, so the dashboard can say so in plain words."""

    def __init__(self, get_cfg: Callable[[], dict], voices_dir: Path = VOICES_DIR,
                 classes: Optional[dict] = None):
        self.get_cfg = get_cfg
        self.voices_dir = Path(voices_dir)
        self.classes = classes or ENGINE_CLASSES
        self._loaded: dict = {}
        self._failed: dict = {}
        self._requested: Optional[str] = None
        self._lock = threading.RLock()      # the speaker thread and a settings change may both call ensure()
        self.active: Optional[str] = None
        self.message = ""
        self.providers: list = []

    def reset(self) -> None:
        """Call after the engine setting changes: try again from the top (and forget the old message)."""
        with self._lock:
            self._failed.clear()
            self.active = None
            self._requested = None
            self.message = ""

    def ensure(self):
        with self._lock:
            return self._ensure()

    def _ensure(self):
        cfg = self.get_cfg()
        requested = cfg["engine"] if cfg["engine"] in self.classes else "kokoro"
        if self.active and self._requested == requested:
            return self._loaded[self.active]
        self._requested = requested
        chain = [requested] + [e for e in FALLBACK_ORDER if e != requested]
        problems = []
        for name in chain:
            if name in self._failed:
                problems.append((name, self._failed[name]))
                continue
            try:
                eng = self._loaded.get(name)
                if eng is None:
                    eng = self.classes[name](cfg, self.voices_dir)
                    eng.load(cfg)
                    self._loaded[name] = eng
                self.active = name
                self.providers = list(getattr(eng, "providers", []) or [])
                if problems:
                    first_name, first_why = problems[0]
                    self.message = (f"{ENGINE_LABELS.get(first_name, first_name)} could not start: {first_why} "
                                    f"Using {eng.label} instead.")
                    log.warning(self.message)
                else:
                    self.message = ""
                return eng
            except Exception as exc:  # noqa: BLE001
                why = str(exc) if isinstance(exc, EngineError) else f"{type(exc).__name__}: {exc}"
                log.warning("Voice engine %s failed to start: %s", name, why)
                if not isinstance(exc, EngineError):
                    log.warning("%s", traceback.format_exc())
                self._failed[name] = why
                problems.append((name, why))
        self.message = "No voice engine could start. " + " ".join(f"{n}: {w}" for n, w in problems)
        raise EngineError(self.message)

    def synth(self, text: str) -> tuple:
        eng = self.ensure()
        return eng.synth(text, self.get_cfg())


class VoiceRenderer:
    """Turns text into the final audio: speak, (Kerbal pitch), radio effect. Also makes babble."""

    def __init__(self, manager: SynthManager, get_cfg: Callable[[], dict], pron: Pronunciations,
                 rng: Optional[np.random.Generator] = None):
        self.manager, self.get_cfg, self.pron = manager, get_cfg, pron
        self.rng = rng or np.random.default_rng()

    def warm_up(self) -> None:
        self.manager.ensure()
        try:                                  # first use of librosa is slow; do it before a callout needs it
            radio.kerbal_pitch(np.zeros(4096, dtype=np.float32), 24000, 1.0)
        except Exception:  # noqa: BLE001
            log.warning("Pitch shifter warm-up failed:\n%s", traceback.format_exc())

    def callout(self, text: str) -> tuple:
        cfg = self.get_cfg()
        audio, sr = compose_callout(text, self.manager.synth, self.pron, cfg)
        if cfg.get("kerbal_mode") and float(cfg.get("pitch_semitones", 0)) > 0:
            audio = radio.kerbal_pitch(audio, sr, float(cfg["pitch_semitones"]))
        if cfg.get("radio_effect", True):
            audio = radio.radio_effect(audio, sr, float(cfg.get("static_amount", 30)), rng=self.rng)
        return audio, sr

    def babble(self) -> tuple:
        cfg = self.get_cfg()
        return radio.babble_clip(self.manager.synth, float(cfg.get("static_amount", 30)), self.rng)


# ---------------------------------------------------------------- playback

class WinsoundOutput:
    """Plays through the default Windows audio device with winsound. winsound cannot play from memory
    and stay asynchronous, so each clip goes to a small temporary WAV first."""

    def __init__(self, folder: Path):
        import winsound
        self._ws = winsound
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self._n = 0
        self._end = 0.0

    def play(self, audio: np.ndarray, sr: int) -> None:
        import soundfile as sf
        self._n += 1
        path = self.folder / f"out_{self._n % 4}.wav"          # rotate files so one is never rewritten mid-play
        sf.write(str(path), np.clip(audio, -1.0, 1.0), int(sr), subtype="PCM_16")
        self._end = time.monotonic() + len(audio) / sr + 0.05
        self._ws.PlaySound(str(path), self._ws.SND_FILENAME | self._ws.SND_ASYNC)

    def stop(self) -> None:
        self._ws.PlaySound(None, self._ws.SND_PURGE)

    def wait(self, cancel: threading.Event) -> bool:
        """Block until the clip ends or `cancel` is set. True if it played to the end."""
        while time.monotonic() < self._end and not cancel.is_set():
            cancel.wait(0.02)
        return not cancel.is_set()


class _Current:
    def __init__(self, kind: str):
        self.kind = kind
        self.cancel = threading.Event()


class Speaker:
    """One worker thread that speaks. Rules:
      * callouts never overlap: they are spoken one at a time, in order (at most MAX_PENDING wait);
      * a real callout cuts babble the instant it arrives;
      * babble only plays when nothing is playing or queued, and only in Kerbal mode;
      * Mute silences everything, babble included, and empties the queue."""

    def __init__(self, renderer, output, get_cfg: Callable[[], dict],
                 rng: Optional[np.random.Generator] = None, clock: Callable[[], float] = time.monotonic):
        self.renderer, self.output, self.get_cfg = renderer, output, get_cfg
        self.rng = rng or np.random.default_rng()
        self.clock = clock
        self._cv = threading.Condition()
        self._q: deque = deque()
        self._muted = bool(get_cfg().get("muted", False))
        self._current: Optional[_Current] = None
        self._next_babble: Optional[float] = None
        self._stop = False
        self._thread: Optional[threading.Thread] = None
        self.error = ""                 # last plain-language problem (shown in the dashboard)

    # -- control (called from other threads)
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="jebcom-voice", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        with self._cv:
            self._stop = True
            self._cv.notify_all()
        try:
            self.output.stop()
        except Exception:  # noqa: BLE001
            pass

    @property
    def muted(self) -> bool:
        return self._muted

    def clear(self) -> None:
        """Forget everything waiting and cut what is playing (the flight ended; nothing else is worth saying).
        Babble keeps its normal rules afterwards."""
        with self._cv:
            self._q.clear()
            cur = self._current
            if cur is not None:
                cur.cancel.set()
            self._cv.notify_all()
        if cur is not None:
            self.output.stop()

    def say(self, text: str, max_wait_s: Optional[float] = None) -> bool:
        """Queue a callout. False if muted or empty. With `max_wait_s`, a line that is still waiting after
        that many seconds is dropped instead of spoken (it describes a moment that has long passed)."""
        if not (text or "").strip():
            return False
        cut = False
        with self._cv:
            if self._muted:
                return False
            while len(self._q) >= MAX_PENDING:
                self._q.popleft()
            self._q.append((text, None if max_wait_s is None else self.clock() + max_wait_s))
            cur = self._current
            if cur is not None and cur.kind == "babble":      # a real callout cuts babble immediately
                cur.cancel.set()
                cut = True
            self._cv.notify_all()
        if cut:
            self.output.stop()
        return True

    def set_muted(self, muted: bool) -> None:
        with self._cv:
            self._muted = bool(muted)
            if muted:
                self._q.clear()
                if self._current is not None:
                    self._current.cancel.set()
            self._cv.notify_all()
        if muted:
            self.output.stop()

    def status(self) -> dict:
        with self._cv:
            cur = self._current
        return {"muted": self._muted, "speaking": cur.kind if cur else "", "pending": len(self._q),
                "error": self.error}

    # -- the worker
    def _babble_window(self) -> Optional[tuple]:
        cfg = self.get_cfg()
        if not cfg.get("kerbal_mode"):
            return None
        return BABBLE_INTERVALS.get(cfg.get("babble", "off"))

    def _run(self) -> None:
        try:
            warm = getattr(self.renderer, "warm_up", None)
            if warm:
                warm()
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc) if isinstance(exc, EngineError) else f"The voice could not start ({type(exc).__name__})."
            log.warning("Voice warm-up failed: %s", self.error)
        while True:
            item, babble = None, False
            with self._cv:
                if self._stop:
                    return
                window = self._babble_window()
                now = self.clock()
                if window is None:
                    self._next_babble = None
                elif self._next_babble is None or self._next_babble - now > window[1]:
                    self._next_babble = now + float(self.rng.uniform(*window))
                if not self._q and not self._muted:
                    wait = 0.25 if window is None else max(0.0, min(0.25, self._next_babble - now))
                    self._cv.wait(timeout=wait)
                    if self._stop:
                        return
                if self._muted:
                    self._cv.wait(timeout=0.25)
                    continue
                if self._q:
                    item, deadline = self._q.popleft()
                    if deadline is not None and self.clock() > deadline:
                        continue                          # waited too long: skip it
                elif window is not None and self.clock() >= self._next_babble:
                    babble = True
            if item is not None:
                self._speak(item)
                window = self._babble_window()
                if window is not None:
                    self._next_babble = self.clock() + max(3.0, float(self.rng.uniform(*window)) * 0.5)
            elif babble:
                self._babble()
                window = self._babble_window()
                self._next_babble = self.clock() + float(self.rng.uniform(*(window or (10.0, 20.0))))

    def _play(self, kind: str, audio: np.ndarray, sr: int) -> None:
        with self._cv:
            if self._muted or (kind == "babble" and self._q):
                return
            cur = _Current(kind)
            self._current = cur
        try:
            self.output.play(audio, sr)
            if cur.cancel.is_set():                    # muted or cut between the check above and play()
                self.output.stop()
            self.output.wait(cur.cancel)
        finally:
            with self._cv:
                self._current = None

    def _speak(self, text: str) -> None:
        try:
            audio, sr = self.renderer.callout(text)
            self.error = ""
        except Exception as exc:  # noqa: BLE001 - a failed callout must never kill the voice thread
            self.error = str(exc) if isinstance(exc, EngineError) else f"The voice failed ({type(exc).__name__})."
            log.warning("Callout failed: %s\n%s", self.error, traceback.format_exc())
            return
        self._play("callout", audio, sr)

    def _babble(self) -> None:
        try:
            audio, sr = self.renderer.babble()
        except Exception as exc:  # noqa: BLE001
            log.warning("Babble failed: %s", type(exc).__name__)
            return
        self._play("babble", audio, sr)
