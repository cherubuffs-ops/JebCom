"""Voice: sentences and gaps, pronunciations, engine fallback, the speaker queue, and real engines."""
import os
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from jebcom import tts
from jebcom.callouts import CalloutResult, spoken_text
from jebcom.tts import (EngineError, Pronunciations, Speaker, SynthManager, VoiceRenderer, compose_callout,
                        gap_ms_after, is_countdown, join_with_gaps, split_sentences)

ROOT = Path(__file__).resolve().parent.parent
CFG = dict(tts.TTS_DEFAULTS)


def cfg(**over):
    return dict(CFG, **over)


# ---------------------------------------------------------------- sentences, countdown, gaps

def test_sentence_split_keeps_decimals_whole():
    assert split_sentences("Max-Q at 24.5 kPa. Looking good! Over?") == ["Max-Q at 24.5 kPa.", "Looking good!", "Over?"]
    assert split_sentences("  One sentence only  ") == ["One sentence only"]
    assert split_sentences("") == []


def test_countdown_detection():
    for s in ("10", "Three.", "two", "T minus 10", "T-minus 9.", "Zero!"):
        assert is_countdown(s), s
    for s in ("Liftoff.", "We have 10 seconds.", "Stage two separation.", "Ten seconds to go."):
        assert not is_countdown(s), s


def test_gap_rules():
    c = cfg()
    assert gap_ms_after("A.", "B.", c) == 350
    assert gap_ms_after("A?", "B.", c) == 350
    assert gap_ms_after("A!", "B.", c) == 500
    assert gap_ms_after("A.", "Three.", c) == 500          # 500 ms before a countdown number
    assert gap_ms_after("Three.", "Two.", c) == 500
    assert gap_ms_after("A.", None, c) == 0                 # no pause after the last sentence
    assert gap_ms_after("A.", "B.", cfg(gap_period_ms=100)) == 100


def test_join_inserts_exact_silences_and_none_after_the_last():
    sr = 1000
    sentences = ["A.", "B!", "Three.", "Two."]
    parts = [np.ones(100, dtype=np.float32) for _ in sentences]
    out = join_with_gaps(sentences, parts, sr, cfg())
    # 4 x 100 speech + 350 (after A.) + 500 (B! then a countdown) + 500 (Three. then Two.)
    assert len(out) == 400 + 350 + 500 + 500
    assert out[-1] == 1.0                                    # speech to the very end: the beep follows directly
    assert out[100:450].max() == 0 and out[450] == 1.0
    out2 = join_with_gaps(["A!", "B."], parts[:2], sr, cfg())
    assert len(out2) == 200 + 500                            # a bang pause
    assert join_with_gaps([], [], sr, cfg()).size == 0


def test_silence_is_zeros_at_the_sample_rate():
    out = join_with_gaps(["A.", "B."], [np.ones(10, dtype=np.float32)] * 2, 24000, cfg())
    assert len(out) == 20 + int(24000 * 0.35) and out.dtype == np.float32


# ---------------------------------------------------------------- pronunciations

def write(path, text):
    path.write_text(text, encoding="utf-8")
    os.utime(path, (time.time() + write.bump, time.time() + write.bump))
    write.bump += 5


write.bump = 0


def test_pronunciation_entries_apply_to_whole_words_only(tmp_path):
    p = tmp_path / "p.yaml"
    write(p, 'Kerbin: "Kur-bin"\nm: "meters"\n"%": " percent"\n')
    pr = Pronunciations(p)
    assert pr.apply("Launching from Kerbin, kerbin.") == "Launching from Kur-bin, Kur-bin."
    assert pr.apply("Kerbinesque and unKerbin") == "Kerbinesque and unKerbin"      # parts of words: untouched
    assert pr.apply("at 476 m up, I'm fine, ma'am") == "at 476 meters up, I'm fine, ma'am"   # I'm is not "I'meters"
    assert pr.apply("fuel at 9.8% now") == "fuel at 9.8 percent now"
    assert pr.apply("Nothing to change here.") == "Nothing to change here."


def test_pronunciations_longest_match_wins_and_one_pass_only(tmp_path):
    p = tmp_path / "p.yaml"
    write(p, 'Max Q: "Max Kyoo"\nMax: "Mack"\nKerbin: "Mun base"\nMun: "Muhn"\n')
    pr = Pronunciations(p)
    assert pr.apply("Max Q and Max") == "Max Kyoo and Mack"
    assert pr.apply("Kerbin, Mun") == "Mun base, Muhn"          # a respelling is never respelled again


def test_pronunciations_are_reloaded_when_the_file_is_edited_and_survive_a_bad_file(tmp_path):
    p = tmp_path / "p.yaml"
    write(p, 'Mun: "Muhn"\n')
    pr = Pronunciations(p)
    assert pr.apply("Mun") == "Muhn"
    write(p, 'Mun: "Moon"\n')
    assert pr.apply("Mun") == "Moon"
    write(p, "- not\n- a mapping\n")
    assert pr.apply("Mun") == "Mun"
    write(p, "key: [unclosed\n")
    assert pr.apply("Mun") == "Mun"
    assert Pronunciations(tmp_path / "missing.yaml").apply("Mun") == "Mun"


def test_the_shipped_pronunciations_file_fixes_kerbal_words_and_caption_units():
    pr = Pronunciations(ROOT / "pronunciations.yaml")
    assert pr.apply("Max-Q: 24.5 kPa at 5.2 km") == "Max Kyoo: 24.5 kilopascals at 5.2 kilometers"
    assert pr.apply("MECO: main engine cutoff at 49.2 km, 87 m/s") == (
        "MEH-koh: main engine cutoff at 49.2 kilometers, 87 meters per second")
    assert pr.apply("Orbit achieved: 86.0 km x 80.0 km") == "Orbit achieved: 86.0 kilometers by 80.0 kilometers"
    assert pr.apply("Kerbin, Mun, Minmus, apoapsis and periapsis, delta-v") == (
        "Kur-bin, Muhn, Min-muss, uh-POP-suh-sis and pair-ee-AP-suh-sis, delta vee")
    assert pr.apply("Tumble: spinning at 90 deg/s, I'm sure. Low fuel: 9.8%") == (
        "Tumble: spinning at 90 degrees per second, I'm sure. Low fuel: 9.8 percent")


def test_compose_callout_applies_respellings_before_splitting_and_speaks_each_sentence(tmp_path):
    p = tmp_path / "p.yaml"
    write(p, 'Kerbin: "Kur-bin"\n')
    spoken = []

    def synth(s):
        spoken.append(s)
        return np.ones(100, dtype=np.float32), 1000

    audio, sr = compose_callout("Welcome to Kerbin. Looking good! Three. Two.", synth, Pronunciations(p), cfg())
    assert spoken == ["Welcome to Kur-bin.", "Looking good!", "Three.", "Two."]
    assert sr == 1000 and len(audio) == 400 + 350 + 500 + 500
    with pytest.raises(ValueError):
        compose_callout("   ", synth, Pronunciations(p), cfg())


# ---------------------------------------------------------------- what gets spoken

def test_voice_speaks_the_ai_line_if_it_passed_else_the_caption():
    cap = "Max-Q: 24.5 kPa at 5.2 km"
    assert spoken_text(cap, CalloutResult("ok", text="Max-Q, looking good.")) == "Max-Q, looking good."
    for status in ("discarded", "error", "no_key", "offline", "cap", "unpriced"):
        assert spoken_text(cap, CalloutResult(status)) == cap
    assert spoken_text(cap, CalloutResult("skipped")) is None        # out of date: not spoken
    assert spoken_text(cap, CalloutResult("pending")) is None


# ---------------------------------------------------------------- engines and fallback

def test_kokoro_files_missing_gives_a_plain_message(tmp_path):
    ok, why = tts.KokoroEngine.check(tmp_path)
    assert not ok and "setup.bat" in why
    ok, why = tts.PiperEngine.check_for(tmp_path, cfg())
    assert not ok and "setup.bat" in why


def test_kokoro_without_files_cannot_load(tmp_path):
    with pytest.raises(EngineError):
        tts.KokoroEngine(cfg(), tmp_path).load(cfg())


class FakeEngine:
    loads = {}

    def __init__(self, name, label, fail=None):
        self.name, self.label, self.fail = name, label, fail
        self.providers = []

    def load(self, c):
        FakeEngine.loads[self.name] = FakeEngine.loads.get(self.name, 0) + 1
        if self.fail:
            raise EngineError(self.fail)

    def synth(self, text, c):
        return np.ones(10, dtype=np.float32), 1000


def fake_classes(**fails):
    FakeEngine.loads = {}
    labels = {"kokoro": "Kokoro (CPU)", "piper": "Piper (CPU)", "sapi": "Windows voice (SAPI)",
              "alltalk": "AllTalk (if running)"}
    return {n: (lambda c, d, n=n: FakeEngine(n, labels[n], fails.get(n))) for n in labels}


def test_engine_falls_back_kokoro_then_piper_then_windows_and_says_why():
    c = cfg()
    mgr = SynthManager(lambda: c, classes=fake_classes(kokoro="The Kokoro voice files are missing.",
                                                       piper="The Piper voice is not downloaded."))
    assert mgr.ensure().name == "sapi"
    assert mgr.active == "sapi"
    assert "Kokoro" in mgr.message and "files are missing" in mgr.message and "Using Windows voice (SAPI)" in mgr.message
    mgr.ensure()
    mgr.ensure()
    assert FakeEngine.loads == {"kokoro": 1, "piper": 1, "sapi": 1}      # failures are remembered, not retried each time


def test_the_chosen_engine_is_used_without_a_message_and_reset_tries_again():
    c = cfg(engine="piper")
    mgr = SynthManager(lambda: c, classes=fake_classes())
    assert mgr.ensure().name == "piper" and mgr.message == ""
    c["engine"] = "kokoro"
    assert mgr.ensure().name == "kokoro"
    mgr2 = SynthManager(lambda: cfg(), classes=fake_classes(kokoro="boom"))
    assert mgr2.ensure().name == "piper" and "boom" in mgr2.message


def test_switching_engine_clears_the_old_message_and_two_threads_load_an_engine_only_once():
    c = cfg(engine="alltalk")
    mgr = SynthManager(lambda: c, classes=fake_classes(alltalk="AllTalk is not running."))
    mgr.ensure()
    assert "AllTalk" in mgr.message and mgr.active == "kokoro"
    c["engine"] = "kokoro"
    mgr.reset()
    assert mgr.message == "" and mgr.active is None                   # no stale message after a switch
    mgr.ensure()
    assert mgr.active == "kokoro" and mgr.message == ""

    class Slow(FakeEngine):
        def load(self, cfg_):
            time.sleep(0.2)
            super().load(cfg_)

    FakeEngine.loads = {}
    mgr2 = SynthManager(lambda: cfg(), classes={"kokoro": lambda c_, d: Slow("kokoro", "Kokoro (CPU)")})
    threads = [threading.Thread(target=mgr2.ensure) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert FakeEngine.loads == {"kokoro": 1}


def test_error_if_every_engine_fails():
    mgr = SynthManager(lambda: cfg(), classes=fake_classes(kokoro="a", piper="b", sapi="c"))
    with pytest.raises(EngineError) as e:
        mgr.ensure()
    assert "No voice engine could start" in str(e.value)


def test_kokoro_runs_on_the_cpu_only_and_speaks():
    voices = ROOT / "voices"
    if not (voices / "kokoro-v1.0.onnx").exists():
        pytest.skip("Kokoro model files are not downloaded")
    eng = tts.KokoroEngine(cfg(), voices)
    eng.load(cfg())
    assert eng.providers == ["CPUExecutionProvider"]
    audio, sr = eng.synth("Max Kyoo, twenty four point five kilopascals.", cfg())
    assert sr == 24000 and audio.dtype == np.float32
    assert 1.0 < len(audio) / sr < 8.0 and float(np.sqrt(np.mean(audio ** 2))) > 0.01
    with pytest.raises(EngineError):                                # a voice that is not in the file
        tts.KokoroEngine(cfg(voice="xx_nobody"), voices).load(cfg(voice="xx_nobody"))


def test_piper_speaks_on_the_cpu():
    voices = ROOT / "voices"
    if not (voices / "en_US-lessac-medium.onnx").exists():
        pytest.skip("The Piper voice is not downloaded")
    eng = tts.PiperEngine(cfg(), voices)
    eng.load(cfg())
    audio, sr = eng.synth("Radio check.", cfg())
    assert sr == 22050 and 0.3 < len(audio) / sr < 6 and float(np.sqrt(np.mean(audio ** 2))) > 0.01


def test_windows_voice_speaks():
    eng = tts.SapiEngine(cfg(), ROOT / "voices")
    eng.load(cfg())
    audio, sr = eng.synth("Radio check.", cfg())
    assert sr > 8000 and len(audio) / sr > 0.3 and float(np.sqrt(np.mean(audio ** 2))) > 0.005


def test_the_example_config_babble_is_text_not_a_yaml_boolean():
    import yaml
    ex = yaml.safe_load((ROOT / "config.example.yaml").read_text(encoding="utf-8"))
    assert ex["tts"]["babble"] == "off" and ex["tts"]["voice"] == "bm_george" and ex["tts"]["speed"] == 0.9
    assert set(ex["tts"]) <= set(tts.TTS_DEFAULTS)                # every example key is a real setting


def test_alltalk_reports_not_running_in_plain_words():
    ok, why = tts.AllTalkEngine.check(cfg(alltalk_url="http://127.0.0.1:1"))
    assert not ok and "not running" in why


def test_kerbal_pitch_and_radio_effect_run_in_the_voice_pipeline_for_any_engine(tmp_path):
    c = cfg(kerbal_mode=True, pitch_semitones=4, radio_effect=False)
    mgr = SynthManager(lambda: c, classes=fake_classes())
    tone = lambda text: ((0.3 * np.sin(2 * np.pi * 300 * np.arange(12000) / 24000)).astype(np.float32), 24000)  # noqa: E731
    mgr.synth = tone
    r = VoiceRenderer(mgr, lambda: c, Pronunciations(tmp_path / "none.yaml"), np.random.default_rng(1))
    base, sr = compose_callout("Hello flight.", tone, Pronunciations(tmp_path / "none.yaml"), c)
    pitched, _ = r.callout("Hello flight.")
    assert abs(len(pitched) - len(base)) <= 4                      # Kerbal pitch does not change the length
    c["radio_effect"] = True
    with_radio, _ = r.callout("Hello flight.")
    assert len(with_radio) > len(pitched)                          # click at the start and beep at the end
    c.update(kerbal_mode=False, radio_effect=False)
    dry, _ = r.callout("Hello flight.")
    assert np.array_equal(dry, base)                               # both effects off: the plain voice


# ---------------------------------------------------------------- the speaker queue

class FakeOutput:
    def __init__(self):
        self.events = []
        self.lock = threading.Lock()
        self.active = 0
        self.max_active = 0
        self._dur = 0.0

    def play(self, audio, sr):
        with self.lock:
            self.events.append(("play", "callout" if audio[0] == 1.0 else "babble"))
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        self._dur = len(audio) / sr

    def stop(self):
        with self.lock:
            self.events.append(("stop",))

    def wait(self, cancel):
        end = time.monotonic() + self._dur
        while time.monotonic() < end and not cancel.is_set():
            cancel.wait(0.005)
        with self.lock:
            self.active -= 1
            self.events.append(("end", "cut" if cancel.is_set() else "full"))
        return not cancel.is_set()

    def kinds(self):
        return [e[1] for e in self.events if e[0] == "play"]


class FakeRenderer:
    def __init__(self, callout_s=0.15, babble_s=5.0):
        self.said = []
        self.callout_s, self.babble_s = callout_s, babble_s
        self.fail_next = None

    def callout(self, text):
        self.said.append(text)
        if self.fail_next:
            err, self.fail_next = self.fail_next, None
            raise err
        return np.ones(int(self.callout_s * 1000), dtype=np.float32), 1000

    def babble(self):
        return 2 * np.ones(int(self.babble_s * 1000), dtype=np.float32), 1000


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def make_speaker(monkeypatch, c=None, **rk):
    monkeypatch.setitem(tts.BABBLE_INTERVALS, "chatty", (0.01, 0.03))
    c = c if c is not None else cfg(kerbal_mode=True, babble="chatty")
    out, rend = FakeOutput(), FakeRenderer(**rk)
    sp = Speaker(rend, out, lambda: c, np.random.default_rng(3))
    sp.start()
    return sp, out, rend, c


def test_a_callout_that_arrives_while_babble_plays_cuts_the_babble_immediately(monkeypatch):
    sp, out, rend, c = make_speaker(monkeypatch)
    try:
        assert wait_for(lambda: "babble" in out.kinds())            # babble is playing (it is 5 s long)
        t0 = time.monotonic()
        assert sp.say("Staging confirmed.")
        assert wait_for(lambda: "callout" in out.kinds(), 1.0)
        assert time.monotonic() - t0 < 1.0                          # nowhere near the babble's 5 s
        events = out.events
        i_stop = events.index(("stop",))
        i_callout = events.index(("play", "callout"))
        assert i_stop < i_callout                                    # babble stopped before the callout started
        assert ("end", "cut") in events
        assert wait_for(lambda: ("end", "full") in out.events)       # the callout itself played to the end
        assert out.max_active == 1                                   # nothing ever played on top of anything
    finally:
        sp.stop()


def test_callouts_never_overlap_play_in_order_and_old_ones_are_dropped(monkeypatch):
    c = cfg(kerbal_mode=False)
    sp, out, rend, _ = make_speaker(monkeypatch, c, callout_s=0.2)
    try:
        for i in range(6):
            sp.say(f"line {i}")
        assert wait_for(lambda: rend.said[-1:] == ["line 5"] and sp.status()["pending"] == 0
                        and sp.status()["speaking"] == "", 5)
        time.sleep(0.3)
        assert len(rend.said) <= 4                                    # six were said, at most four survived
        assert out.max_active == 1
        assert rend.said[-3:] == ["line 3", "line 4", "line 5"]      # only the newest few wait their turn
        assert rend.said == sorted(rend.said, key=lambda s: int(s.split()[1]))     # always in order
        assert not any(k == "babble" for k in out.kinds())            # Kerbal mode is off: no babble
    finally:
        sp.stop()


def test_babble_only_plays_in_kerbal_mode_when_the_babble_setting_is_on(monkeypatch):
    for c in (cfg(kerbal_mode=False, babble="chatty"), cfg(kerbal_mode=True, babble="off")):
        sp, out, rend, _ = make_speaker(monkeypatch, c)
        try:
            time.sleep(0.4)
            assert out.kinds() == []
        finally:
            sp.stop()


def test_babble_never_starts_while_a_callout_is_queued(monkeypatch):
    sp, out, rend, c = make_speaker(monkeypatch, callout_s=0.3)
    try:
        assert wait_for(lambda: "babble" in out.kinds())
        for i in range(3):
            sp.say(f"line {i}")
        assert wait_for(lambda: len(rend.said) == 3 and sp.status()["pending"] == 0, 4)
        kinds = out.kinds()
        first_callout = kinds.index("callout")
        last_callout = len(kinds) - 1 - kinds[::-1].index("callout")
        assert "babble" not in kinds[first_callout:last_callout + 1]   # no babble squeezed between callouts
    finally:
        sp.stop()


def test_mute_silences_everything_including_babble_and_unmute_brings_it_back(monkeypatch):
    sp, out, rend, c = make_speaker(monkeypatch)
    try:
        assert wait_for(lambda: "babble" in out.kinds())
        sp.set_muted(True)
        assert wait_for(lambda: ("end", "cut") in out.events, 1.0)          # the babble was cut at once
        n = len(out.kinds())
        assert sp.say("Anything?") is False                                  # nothing is queued while muted
        time.sleep(0.4)
        assert len(out.kinds()) == n and sp.status()["muted"]               # and babble stays quiet
        sp.set_muted(False)
        assert sp.say("Back again.")
        assert wait_for(lambda: "Back again." in rend.said and "callout" in out.kinds(), 2.0)
    finally:
        sp.stop()


def test_mute_cuts_a_callout_that_is_playing_and_clears_the_queue(monkeypatch):
    sp, out, rend, c = make_speaker(monkeypatch, cfg(kerbal_mode=False), callout_s=2.0)
    try:
        sp.say("a long one")
        sp.say("queued behind it")
        assert wait_for(lambda: "callout" in out.kinds())
        sp.set_muted(True)
        assert wait_for(lambda: ("end", "cut") in out.events, 1.0)
        time.sleep(0.2)
        assert out.kinds().count("callout") == 1                              # the queued line never played
    finally:
        sp.stop()


def test_a_voice_failure_does_not_kill_the_speaker_and_is_reported(monkeypatch):
    sp, out, rend, c = make_speaker(monkeypatch, cfg(kerbal_mode=False))
    try:
        rend.fail_next = EngineError("The Kokoro voice files are missing.")
        sp.say("first")
        assert wait_for(lambda: "missing" in sp.status()["error"])
        sp.say("second")
        assert wait_for(lambda: "callout" in out.kinds() and sp.status()["error"] == "")
    finally:
        sp.stop()


def test_empty_text_is_ignored(monkeypatch):
    sp, out, rend, c = make_speaker(monkeypatch, cfg(kerbal_mode=False))
    try:
        assert sp.say("   ") is False and sp.say("") is False
    finally:
        sp.stop()
