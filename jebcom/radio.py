"""Radio effect, Kerbal-mode pitch, and procedural babble. Everything is generated in code with
numpy and scipy (and librosa for the pitch shift). No audio files, no game or mod sounds.

All functions take and return mono float32 arrays in the range -1..1 at the sample rate you give.
Runs on the CPU only.
"""
from __future__ import annotations

from typing import Callable, Optional

import numpy as np
from scipy import signal

# ---------------------------------------------------------------- basics

def _rng(rng: Optional[np.random.Generator]) -> np.random.Generator:
    return rng if rng is not None else np.random.default_rng()


def _bandpass(x: np.ndarray, sr: int, lo: float, hi: float, order: int = 3) -> np.ndarray:
    """Butterworth band-pass (scipy.signal.butter with output='sos', then sosfilt)."""
    if len(x) == 0:
        return np.asarray(x, dtype=np.float32)
    hi = min(hi, sr / 2 * 0.95)
    sos = signal.butter(order, [lo, hi], btype="band", fs=sr, output="sos")
    return signal.sosfilt(sos, x).astype(np.float32)


def _fade(x: np.ndarray, sr: int, ms: float = 4.0) -> np.ndarray:
    n = min(int(sr * ms / 1000), len(x) // 2)
    if n > 0:
        ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)
        x = x.copy()
        x[:n] *= ramp
        x[-n:] *= ramp[::-1]
    return x


def silence(sr: int, ms: float) -> np.ndarray:
    return np.zeros(int(sr * ms / 1000), dtype=np.float32)


# ---------------------------------------------------------------- the pieces of the radio effect

def squelch(sr: int, rng: Optional[np.random.Generator] = None, ms: float = 40.0) -> np.ndarray:
    """A short decaying noise burst, like a radio opening (roughly 20 to 60 ms)."""
    rng = _rng(rng)
    n = int(sr * ms / 1000)
    t = np.arange(n) / sr
    burst = rng.standard_normal(n).astype(np.float32) * np.exp(-t / (ms / 1000 / 4)).astype(np.float32)
    burst = _bandpass(burst, sr, 600, 4000, 2)
    peak = float(np.max(np.abs(burst))) or 1.0
    return _fade(0.35 * burst / peak, sr, 1.0)


def quindar(sr: int, ms: float = 160.0, freq: float = 2525.0) -> np.ndarray:
    """A brief clean beep in the style of the Quindar tones (about 2500 Hz)."""
    n = int(sr * ms / 1000)
    t = np.arange(n) / sr
    return _fade((0.28 * np.sin(2 * np.pi * freq * t)).astype(np.float32), sr, 6.0)


def static_noise(n: int, sr: int, amount: float, rng: Optional[np.random.Generator] = None) -> np.ndarray:
    """Band-limited hiss with a few short crackle pops. `amount` is 0..100 (the slider)."""
    amount = float(np.clip(amount, 0, 100)) / 100.0
    if n <= 0 or amount <= 0:
        return np.zeros(max(n, 0), dtype=np.float32)
    rng = _rng(rng)
    hiss = _bandpass(rng.standard_normal(n).astype(np.float32), sr, 300, 3500, 2)
    hiss *= 0.06 * amount / (float(np.std(hiss)) or 1.0)           # hiss RMS is 0.06 at slider 100
    pops = np.zeros(n, dtype=np.float32)
    count = rng.poisson(max(0.0, 4.0 * amount * n / sr))            # about 4 pops a second at 100
    if count:
        idx = rng.integers(0, n, size=count)
        pops[idx] = rng.uniform(-1, 1, size=count).astype(np.float32) * 0.12 * amount
        pops = _bandpass(pops, sr, 400, 3500, 2) * 2.0
    return hiss + pops


def radio_effect(audio: np.ndarray, sr: int, static_amount: float = 30.0, beep: bool = True,
                 rng: Optional[np.random.Generator] = None) -> np.ndarray:
    """squelch click -> band-pass speech with static under it -> Quindar-style beep.
    The output is longer than the input (click at the start, beep at the end) and never clips."""
    rng = _rng(rng)
    speech = _bandpass(np.asarray(audio, dtype=np.float32), sr, 300, 3000, 3)   # the thin "radio" sound
    peak = float(np.max(np.abs(speech))) if len(speech) else 0.0
    if peak > 0:
        speech = speech * (0.8 / peak)                                           # the filter lowered the level
    body = speech + static_noise(len(speech), sr, static_amount, rng)
    parts = [squelch(sr, rng), silence(sr, 25), body]
    if beep:
        parts += [silence(sr, 60), quindar(sr)]
    out = np.concatenate(parts).astype(np.float32)
    top = float(np.max(np.abs(out))) if len(out) else 0.0
    if top > 0.95:
        out *= 0.95 / top
    return out


# ---------------------------------------------------------------- Kerbal mode

def kerbal_pitch(audio: np.ndarray, sr: int, semitones: float) -> np.ndarray:
    """Raise the pitch without changing the length: librosa.effects.pitch_shift (documented to return
    the same length as its input). A real pitch shifter, not a resample chipmunk."""
    audio = np.asarray(audio, dtype=np.float32)
    if semitones <= 0 or len(audio) < 2048:
        return audio
    import librosa                      # imported late: it is slow to import and only Kerbal mode needs it
    shifted = librosa.effects.pitch_shift(audio, sr=sr, n_steps=float(semitones))
    return librosa.util.fix_length(shifted, size=len(audio)).astype(np.float32)


# ---------------------------------------------------------------- Chatterer-style babble (all procedural)

# Made-up syllables, picked so none of them is a normal English word.
SYLLABLES = ["ba", "kee", "lodd", "jah", "vem", "merk", "zop", "teb", "flee", "nuk", "gub", "dax", "pim",
             "sul", "wex", "yoh", "quah", "rin", "moob", "zeg", "plo", "snee", "krav", "ulu", "bix", "fon",
             "jeb", "hoo", "trem", "vask", "lum", "zin", "orp", "dree", "kaz", "wub"]


def babble_text(rng: Optional[np.random.Generator] = None) -> str:
    """Nonsense words (never English words, never digits) for the TTS engine to speak."""
    rng = _rng(rng)
    words = []
    for _ in range(int(rng.integers(3, 7))):
        k = int(rng.integers(1, 3))
        words.append("".join(rng.choice(SYLLABLES, size=k)))
    return " ".join(words)


def chirp(sr: int, rng: Optional[np.random.Generator] = None) -> np.ndarray:
    """A short synthesized radio chirp: a rising or falling sweep, a double beep, or a noise hit."""
    rng = _rng(rng)
    kind = int(rng.integers(0, 3))
    if kind == 0:                                     # frequency sweep
        n = int(sr * rng.uniform(0.08, 0.2))
        f0, f1 = (rng.uniform(500, 900), rng.uniform(1500, 2600))
        if rng.random() < 0.5:
            f0, f1 = f1, f0
        freqs = np.linspace(f0, f1, n)
        phase = 2 * np.pi * np.cumsum(freqs) / sr
        return _fade((0.25 * np.sin(phase)).astype(np.float32), sr, 5.0)
    if kind == 1:                                     # two short beeps
        f = rng.uniform(1000, 2200)
        n = int(sr * 0.06)
        t = np.arange(n) / sr
        beep = _fade((0.25 * np.sin(2 * np.pi * f * t)).astype(np.float32), sr, 4.0)
        return np.concatenate([beep, silence(sr, 50), beep])
    n = int(sr * rng.uniform(0.03, 0.08))             # a burst of noise, like a key click
    hit = _bandpass(rng.standard_normal(n).astype(np.float32), sr, 800, 5000, 2)
    return _fade(0.3 * hit / (float(np.max(np.abs(hit))) or 1.0), sr, 2.0)


def speed_up(audio: np.ndarray, factor: float) -> np.ndarray:
    """Faster AND higher, like a sped-up tape (resample only). That is what babble wants."""
    from math import gcd
    up = 100
    down = int(round(factor * 100))
    g = gcd(up, down)
    return signal.resample_poly(np.asarray(audio, dtype=np.float32), up // g, down // g).astype(np.float32)


def babble_clip(synth: Callable[[str], tuple], static_amount: float = 30.0,
                rng: Optional[np.random.Generator] = None) -> tuple:
    """One piece of between-calls radio chatter: chirps, and usually some sped-up nonsense speech.
    `synth(text) -> (samples, sample_rate)` is the current TTS engine. Returns (audio, sample_rate)."""
    rng = _rng(rng)
    parts, sr = [], None
    if rng.random() < 0.7:
        samples, sr = synth(babble_text(rng))
        fast = speed_up(samples, float(rng.uniform(1.45, 1.7)))
        parts.append(radio_effect(fast, sr, static_amount * 0.7, beep=False, rng=rng))
    if sr is None:
        sr = 24000
    if rng.random() < 0.6 or not parts:
        parts.insert(0, chirp(sr, rng))
    if rng.random() < 0.4:
        parts.append(silence(sr, 80))
        parts.append(chirp(sr, rng))
    out = np.concatenate(parts).astype(np.float32)
    top = float(np.max(np.abs(out))) if len(out) else 0.0
    if top > 0.95:
        out *= 0.95 / top
    return out, sr
