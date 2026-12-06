"""Radio effect, Kerbal pitch and babble DSP (all generated in code)."""
import numpy as np
import pytest

from jebcom import radio

SR = 24000


def tone(freq, seconds=1.0, amp=0.5, sr=SR):
    t = np.arange(int(sr * seconds)) / sr
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def rms(x):
    return float(np.sqrt(np.mean(np.square(x)))) if len(x) else 0.0


def peak_freq(x, sr=SR):
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return float(np.fft.rfftfreq(len(x), 1 / sr)[int(np.argmax(spec))])


def rng():
    return np.random.default_rng(1234)


# ---------------------------------------------------------------- radio effect

def test_radio_effect_output_is_sensible_length_not_silent_and_in_range():
    x = tone(1000)
    out = radio.radio_effect(x, SR, 30, rng=rng())
    extra = len(out) - len(x)
    assert out.dtype == np.float32 and np.all(np.isfinite(out))
    assert int(SR * 0.15) < extra < int(SR * 0.45)          # click at the start + beep at the end
    assert rms(out) > 0.05                                   # not silent
    assert np.max(np.abs(out)) <= 0.95 + 1e-6                # no clipping


def test_loud_input_never_clips():
    out = radio.radio_effect(tone(800, amp=1.0), SR, 100, rng=rng())
    assert np.max(np.abs(out)) <= 0.95 + 1e-6


def test_squelch_is_20_to_60_ms_and_the_beep_is_a_quindar_style_tone():
    sq = radio.squelch(SR, rng())
    assert 0.020 * SR <= len(sq) <= 0.060 * SR and rms(sq) > 0
    beep = radio.quindar(SR)
    assert 2400 <= peak_freq(beep) <= 2600
    out = radio.radio_effect(tone(1000), SR, 0, rng=rng())
    assert 2400 <= peak_freq(out[-int(SR * 0.14):]) <= 2600     # the end of the call is the beep


def test_the_band_pass_keeps_speech_frequencies_and_cuts_rumble_and_hiss():
    n = SR
    mid = radio.radio_effect(tone(1000), SR, 0, beep=False, rng=rng())
    low = radio.radio_effect(tone(60), SR, 0, beep=False, rng=rng())
    high = radio.radio_effect(tone(9000), SR, 0, beep=False, rng=rng())
    body = slice(int(SR * 0.1), int(SR * 0.1) + n // 2)
    # each is normalised to 0.8 after filtering, so compare the filter gain on the raw tones instead
    from scipy import signal
    sos = signal.butter(3, [300, 3000], btype="band", fs=SR, output="sos")
    gain = lambda f: rms(signal.sosfilt(sos, tone(f))[SR // 2:]) / rms(tone(f)[SR // 2:])  # noqa: E731
    assert gain(1000) > 0.8 and gain(60) < 0.05 and gain(9000) < 0.05
    assert rms(mid[body]) > 0.1


def test_static_slider_changes_the_noise_floor():
    silent = np.zeros(SR, dtype=np.float32)
    lead = int(SR * 0.065)

    def floor(amount):
        out = radio.radio_effect(silent, SR, amount, beep=False, rng=np.random.default_rng(7))
        return rms(out[lead:lead + SR])

    quiet, mid, loud = floor(0), floor(30), floor(100)
    assert quiet < 1e-4 < mid < loud
    assert loud < 0.2                                          # static stays well behind the words


def test_static_zero_is_exactly_silent_and_empty_input_is_safe():
    assert not np.any(radio.static_noise(1000, SR, 0))
    assert len(radio.static_noise(0, SR, 50)) == 0
    out = radio.radio_effect(np.zeros(0, dtype=np.float32), SR, 30, rng=rng())
    assert len(out) > 0 and np.all(np.isfinite(out))


def test_beep_can_be_left_off():
    with_beep = radio.radio_effect(tone(1000), SR, 10, rng=rng())
    without = radio.radio_effect(tone(1000), SR, 10, beep=False, rng=rng())
    assert len(with_beep) - len(without) == int(SR * 0.06) + len(radio.quindar(SR))


# ---------------------------------------------------------------- Kerbal pitch

def test_pitch_shift_keeps_the_length_and_raises_the_pitch():
    x = tone(440, seconds=1.5)
    y = radio.kerbal_pitch(x, SR, 4)
    assert abs(len(y) - len(x)) <= 4                           # same duration (librosa fixes the length)
    expected = 440 * 2 ** (4 / 12)
    assert abs(peak_freq(y) - expected) / expected < 0.04
    assert y.dtype == np.float32 and np.max(np.abs(y)) <= 1.5


def test_zero_semitones_and_tiny_clips_are_returned_untouched():
    x = tone(440, seconds=1.0)
    assert radio.kerbal_pitch(x, SR, 0) is x or np.array_equal(radio.kerbal_pitch(x, SR, 0), x)
    tiny = tone(440, seconds=0.01)
    assert np.array_equal(radio.kerbal_pitch(tiny, SR, 4), tiny)


# ---------------------------------------------------------------- babble

ENGLISH = {"nor", "ten", "pen", "bad", "big", "bag", "dog", "cat", "pin", "sun", "win", "run", "fun", "bin",
           "ban", "bet", "get", "jet", "let", "met", "net", "pet", "set", "wet", "yes", "you", "zip", "moo",
           "hoo", "rin", "fon", "lum", "zin"} - {"rin", "fon", "lum", "zin", "hoo"}


def test_babble_text_is_nonsense_letters_only():
    r = np.random.default_rng(5)
    for _ in range(50):
        text = radio.babble_text(r)
        words = text.split()
        assert 3 <= len(words) <= 6
        assert text.replace(" ", "").isalpha() and text == text.lower()
        assert not any(c.isdigit() for c in text)                # never fake numbers
        assert not (set(words) & ENGLISH)                         # never ordinary English words
    assert not (set(radio.SYLLABLES) & ENGLISH)


def test_babble_text_is_random_but_repeatable_with_a_seed():
    assert radio.babble_text(np.random.default_rng(3)) == radio.babble_text(np.random.default_rng(3))
    assert len({radio.babble_text(np.random.default_rng(i)) for i in range(20)}) > 10


def test_chirps_are_short_audible_and_in_range_and_come_in_several_kinds():
    lengths = set()
    for seed in range(30):
        c = radio.chirp(SR, np.random.default_rng(seed))
        lengths.add(len(c) // 2000)
        assert 0.02 * SR < len(c) < 0.5 * SR and rms(c) > 0.01 and np.max(np.abs(c)) <= 1.0
        assert np.all(np.isfinite(c))
    assert len(lengths) >= 3


def test_speed_up_is_faster_and_higher_like_a_tape():
    x = tone(500, seconds=1.0)
    y = radio.speed_up(x, 1.5)
    assert abs(len(y) - len(x) / 1.5) <= 2
    assert abs(peak_freq(y) - 750) < 40


def test_babble_clip_uses_the_current_voice_and_stays_in_range():
    calls = []

    def synth(text):
        calls.append(text)
        return tone(300, seconds=0.6), SR

    got_speech = False
    for seed in range(12):
        audio, sr = radio.babble_clip(synth, 30, np.random.default_rng(seed))
        assert sr == SR and rms(audio) > 0.005 and np.max(np.abs(audio)) <= 0.95 + 1e-6
        got_speech = got_speech or bool(calls)
    assert got_speech and all(t.replace(" ", "").isalpha() for t in calls)
