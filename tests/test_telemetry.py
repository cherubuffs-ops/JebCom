import math

import pytest

from jebcom.telemetry import (
    MOCK_SCENARIOS,
    MockAdapter,
    Telemetry,
    VALID_SITUATIONS,
    interpolate,
    load_fixture,
    telemetry_from_dict,
)


@pytest.mark.parametrize("scenario", list(MOCK_SCENARIOS))
def test_fixture_loads_as_valid_telemetry(scenario):
    samples = load_fixture(scenario)
    assert len(samples) > 100
    assert all(isinstance(s, Telemetry) for s in samples)
    times = [s.t for s in samples]
    assert times == sorted(times) and len(set(times)) == len(times)
    for s in samples:
        assert s.situation in VALID_SITUATIONS
        assert 0.0 <= s.throttle <= 1.0
        assert 0.0 <= s.liquid_fuel_pct <= 100.0
        assert all(math.isfinite(v) for v in (s.mean_altitude, s.speed, s.dynamic_pressure, s.g_force))
        assert 0.0 <= s.heading < 360.0
        assert -180.0 <= s.roll <= 180.0
        assert s.apoapsis_altitude >= s.mean_altitude - 1.0 or s.situation == "landed"


def test_launch_fixture_has_expected_story():
    s = load_fixture("launch")
    assert s[0].situation == "pre_launch"
    assert s[-1].situation == "orbiting"
    assert s[-1].periapsis_altitude > s[-1].atmosphere_depth
    # staging happens (stage number only goes down)
    stages = [x.current_stage for x in s]
    assert stages == sorted(stages, reverse=True) and stages[0] > stages[-1]
    # Q rises to a peak in atmosphere and then falls by more than 10%
    q = [x.dynamic_pressure for x in s]
    peak = max(q)
    after = q[q.index(peak):]
    assert min(after) < 0.9 * peak
    # engines cut off at some point after liftoff, before orbit
    assert any(x.throttle == 0.0 and x.situation == "flying" and x.t > 20 for x in s)


def test_crash_fixture_ends_landed_after_hard_fall():
    s = load_fixture("crash")
    assert s[-1].situation == "landed"
    assert min(x.vertical_speed for x in s) < -50


def test_unknown_or_missing_fields_rejected():
    good = load_fixture("launch")[0].to_dict()
    bad = dict(good, bogus=1)
    with pytest.raises(ValueError):
        telemetry_from_dict(bad)
    missing = dict(good)
    missing.pop("pitch")
    with pytest.raises(ValueError):
        telemetry_from_dict(missing)
    with pytest.raises(ValueError):
        telemetry_from_dict(dict(good, situation="exploding"))


def test_interpolate_midpoint_and_clamping():
    s = load_fixture("launch")
    a, b = s[100], s[101]
    mid = interpolate(s, (a.t + b.t) / 2)
    assert min(a.mean_altitude, b.mean_altitude) <= mid.mean_altitude <= max(a.mean_altitude, b.mean_altitude)
    assert interpolate(s, -5).t == s[0].t
    assert interpolate(s, 1e9).t == s[-1].t


def test_mock_adapter_replays():
    m = MockAdapter("launch", speed=2.0)
    first = m.snapshot()
    assert first.situation == "pre_launch"
    m._offset = m.duration + 1  # jump to the end
    assert m.finished()
    assert m.snapshot().situation == "orbiting"
    m.restart()
    assert not m.finished()
