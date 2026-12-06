"""Tests for the event detector: the two mock fixtures plus small hand-built snapshots."""
import pytest

from jebcom.events import EventConfig, EventDetector, MissionMonitor
from jebcom.telemetry import Telemetry, interpolate, load_fixture


# ---------------------------------------------------------------- helpers

def run_fixture(name, step=0.1, detector=None):
    """Feed a fixture at 10 Hz, like the app does. Returns every event in order."""
    samples = load_fixture(name)
    det = detector or EventDetector()
    events = []
    t = samples[0].t
    while t <= samples[-1].t:
        events.extend(det.feed(interpolate(samples, t)))
        t += step
    return events


def snap(**kw):
    """A flying vessel at 5 km unless told otherwise."""
    base = dict(t=100.0, vessel_name="Test", situation="flying", body="Kerbin", mean_altitude=5000.0,
                speed=300.0, vertical_speed=200.0, g_force=2.0, dynamic_pressure=10000.0,
                atmosphere_density=0.5, apoapsis_altitude=20000.0, periapsis_altitude=-500000.0,
                atmosphere_depth=70000.0, throttle=1.0, current_stage=2, available_thrust=100000.0,
                liquid_fuel_pct=80.0, stage_fuels=[[2, 80.0]], angular_speed=0.02)
    base.update(kw)
    return Telemetry(**base)


def fed(det, *snaps):
    out = []
    for s in snaps:
        out.extend(det.feed(s))
    return out


def types(events):
    return [e.type for e in events]


def joined(**kw):
    """A detector that has already seen one in-flight snapshot (so liftoff is not announced)."""
    det = EventDetector()
    det.feed(snap(t=99.0, **kw))
    return det


# ---------------------------------------------------------------- mock launch fixture

def test_launch_fixture_fires_each_event_once_and_in_order():
    ev = run_fixture("launch")
    counts = {t: types(ev).count(t) for t in set(types(ev))}
    assert counts == {"liftoff": 1, "max_q": 1, "staging": 2, "meco": 1, "seco": 1,
                      "orbit_achieved": 1, "leaving_atmosphere": 1, "low_fuel": 2}
    assert "tumble" not in counts and "crash" not in counts and "reentry" not in counts


def test_launch_fixture_times_match_the_story():
    ev = run_fixture("launch")
    when = {}
    for e in ev:
        when.setdefault(e.type, []).append(e.ts)
    assert 5.0 <= when["liftoff"][0] <= 7.5                    # situation leaves pre_launch at t=6
    assert 45.0 <= when["max_q"][0] <= 56.0                    # peak t~45.5, 10% off a bit later
    assert when["staging"][0] == pytest.approx(70.0, abs=0.5)  # 2 -> 1
    assert when["staging"][1] == pytest.approx(266.0, abs=0.5) # 1 -> 0
    assert 150.0 <= when["meco"][0] <= 152.0                   # throttle to 0 at t=150
    assert 190.0 <= when["leaving_atmosphere"][0] <= 215.0     # crosses 70 km between 180 and 210 s
    assert 325.0 <= when["seco"][0] <= 327.0                   # burn ends at t=325
    assert 320.0 <= when["orbit_achieved"][0] <= 323.0         # periapsis passes 70 km at ~318 s, held 3 s
    # Orbit is announced before the second cutoff only if periapsis got there first; check the order.
    assert [t for t in types(ev) if t in ("liftoff", "meco", "seco", "orbit_achieved")] == [
        "liftoff", "meco", "orbit_achieved", "seco"]


def test_launch_fixture_events_have_captions_numbers_and_mission_time():
    ev = run_fixture("launch")
    for e in ev:
        assert e.caption and isinstance(e.numbers, dict) and e.numbers
        assert e.met is not None and e.met >= 0
    maxq = next(e for e in ev if e.type == "max_q")
    assert maxq.caption.startswith("Max-Q: 24.5 kPa at 5.2 km")
    assert next(e for e in ev if e.type == "liftoff").met == 0.0


def test_launch_fixture_is_quiet_after_orbit():
    ev = run_fixture("launch")
    assert ev[-1].type in ("seco", "orbit_achieved")
    assert max(e.ts for e in ev) < 330.0           # nothing in the last 70 s of coasting


def test_low_fuel_fires_once_per_stage_in_the_launch():
    lows = [e for e in run_fixture("launch") if e.type == "low_fuel"]
    assert [e.numbers["stage"] for e in lows] == [2, 1]
    assert all(e.numbers["fuel_pct"] < 10 for e in lows)


# ---------------------------------------------------------------- mock crash fixture

def test_crash_fixture_ends_in_a_crash_with_tumble_first():
    ev = run_fixture("crash")
    kinds = types(ev)
    assert kinds[-1] == "crash"
    assert kinds.count("crash") == 1
    assert kinds.count("tumble") == 1
    assert kinds.index("tumble") < kinds.index("crash")
    assert "meco" in kinds and "liftoff" in kinds
    crash = ev[-1]
    assert crash.ts == pytest.approx(112.5, abs=0.3)
    assert crash.numbers["peak_g"] >= 10 and crash.numbers["impact_speed_ms"] > 100


def test_mock_fixtures_never_flood_duplicates():
    for name in ("launch", "crash"):
        ev = run_fixture(name)
        once = [e.type for e in ev if e.type not in ("staging", "low_fuel")]
        assert len(once) == len(set(once)), name


# ---------------------------------------------------------------- liftoff

def test_liftoff_when_situation_leaves_pre_launch():
    det = EventDetector()
    out = fed(det, snap(t=1, situation="pre_launch", throttle=0, vertical_speed=0, mean_altitude=75),
              snap(t=1.1, situation="pre_launch", throttle=0, vertical_speed=0, mean_altitude=75),
              snap(t=1.2, situation="flying", throttle=1, vertical_speed=2, mean_altitude=76))
    assert types(out) == ["liftoff"]


def test_liftoff_when_rising_under_power_even_if_still_pre_launch():
    det = EventDetector()
    out = fed(det, snap(t=1, situation="pre_launch", throttle=1, vertical_speed=0, mean_altitude=75),
              snap(t=1.1, situation="pre_launch", throttle=1, vertical_speed=3, mean_altitude=76))
    assert types(out) == ["liftoff"]


def test_no_liftoff_on_the_pad_with_engines_off():
    det = EventDetector()
    out = fed(det, *[snap(t=i, situation="pre_launch", throttle=0, vertical_speed=0) for i in range(5)])
    assert out == []


def test_joining_a_flight_in_progress_does_not_announce_liftoff():
    det = EventDetector()
    assert fed(det, snap(t=1), snap(t=1.1)) == []


def test_liftoff_fires_once():
    det = EventDetector()
    out = fed(det, snap(t=1, situation="pre_launch", throttle=0, vertical_speed=0),
              snap(t=1.1), snap(t=1.2), snap(t=1.3))
    assert types(out) == ["liftoff"]


# ---------------------------------------------------------------- max-Q

def test_max_q_fires_ten_percent_below_the_peak_and_only_once():
    det = joined()
    qs = [8000, 12000, 12300, 12000, 11500, 11000, 10000, 9000, 12000, 6000]
    out = fed(det, *[snap(t=100 + i, dynamic_pressure=q, mean_altitude=8000 + i * 100) for i, q in enumerate(qs)])
    assert types(out) == ["max_q"]
    assert out[0].caption == "Max-Q: 12.3 kPa at 8.2 km"
    assert out[0].numbers["q_kpa"] == 12.3


def test_max_q_not_when_q_is_tiny_or_outside_atmosphere():
    det = joined()
    out = fed(det, snap(t=100, dynamic_pressure=500), snap(t=101, dynamic_pressure=100))
    assert out == []                                              # peak below the minimum
    det = joined()
    out = fed(det, snap(t=100, dynamic_pressure=9000, mean_altitude=80000, atmosphere_density=0.0),
              snap(t=101, dynamic_pressure=100, mean_altitude=81000, atmosphere_density=0.0))
    assert "max_q" not in types(out)


# ---------------------------------------------------------------- staging

def test_staging_when_stage_number_drops():
    det = joined()
    out = fed(det, snap(t=100, current_stage=2), snap(t=101, current_stage=1))
    assert types(out) == ["staging"]
    assert out[0].numbers["from_stage"] == 2 and out[0].numbers["to_stage"] == 1
    assert out[0].caption == "Staging: stage 2 to 1 at 5.0 km"


def test_igniting_on_the_pad_is_not_staging():
    det = EventDetector()
    out = fed(det, snap(t=1, situation="pre_launch", throttle=0, vertical_speed=0, current_stage=5),
              snap(t=2, situation="pre_launch", throttle=0, vertical_speed=0, current_stage=4))
    assert out == []


def test_staging_is_rate_limited():
    det = joined()
    out = fed(det, snap(t=100, current_stage=3), snap(t=101, current_stage=2), snap(t=101.5, current_stage=1),
              snap(t=106, current_stage=0))
    assert types(out) == ["staging", "staging"]                   # the one 0.5 s later is dropped


# ---------------------------------------------------------------- MECO / SECO

def burn(det, start, end, **kw):
    out = []
    t = start
    while t <= end:
        out += det.feed(snap(t=t, **kw))
        t += 0.5
    return out


def test_first_cutoff_is_meco_and_second_is_seco_and_third_is_ignored():
    det = joined()
    out = burn(det, 100, 130)
    out += burn(det, 130.5, 140, throttle=0.0)
    assert types(out) == ["meco"]
    out = burn(det, 140.5, 170)
    out += burn(det, 170.5, 175, throttle=0.0)
    assert types(out) == ["seco"]
    out = burn(det, 175.5, 200)
    out += burn(det, 200.5, 205, throttle=0.0)
    assert out == []


def test_cutoff_when_available_thrust_drops_to_zero():
    det = joined()
    out = burn(det, 100, 120) + burn(det, 120.5, 125, available_thrust=0.0)
    assert types(out) == ["meco"]


def test_no_meco_for_a_short_pad_burn_or_when_landed():
    det = joined()
    out = burn(det, 100, 101) + burn(det, 101.5, 110, throttle=0.0)
    assert out == []
    det = joined()
    out = burn(det, 100, 120) + burn(det, 120.5, 125, throttle=0.0, situation="landed", speed=0.0)
    assert "meco" not in types(out)


def test_thrust_gap_right_after_staging_is_not_meco():
    det = joined()
    out = burn(det, 100, 120)
    out += det.feed(snap(t=120.5, current_stage=1, available_thrust=0.0))
    out += burn(det, 121, 122, current_stage=1, available_thrust=0.0)      # within the 3 s grace
    out += burn(det, 122.5, 140, current_stage=1)                          # next stage lights up
    assert types(out) == ["staging"]


# ---------------------------------------------------------------- low fuel

def test_low_fuel_uses_the_current_stage_and_fires_once():
    det = joined()
    out = fed(det, snap(t=100, stage_fuels=[[2, 9.5], [1, 100.0]]), snap(t=101, stage_fuels=[[2, 8.0], [1, 100.0]]),
              snap(t=140, stage_fuels=[[2, 4.0], [1, 100.0]]))
    assert types(out) == ["low_fuel"]
    assert out[0].caption == "Low fuel: stage 2 at 9.5%"


def test_low_fuel_ignores_other_stages_that_are_low():
    det = joined()
    out = fed(det, snap(t=100, stage_fuels=[[2, 80.0], [1, 3.0]]))
    assert out == []


def test_low_fuel_falls_back_to_the_vessel_total():
    det = joined()
    out = fed(det, snap(t=100, stage_fuels=[[7, 50.0]], liquid_fuel_pct=6.0))
    assert types(out) == ["low_fuel"] and out[0].caption == "Low fuel: 6.0% remaining"


def test_no_low_fuel_for_a_vessel_with_no_fuel_at_all():
    det = joined()
    assert fed(det, snap(t=100, stage_fuels=[], liquid_fuel_pct=0.0)) == []


def test_low_fuel_per_stage_and_rate_limited():
    det = joined()
    out = fed(det, snap(t=100, current_stage=2, stage_fuels=[[2, 5.0], [1, 5.0]]),
              snap(t=105, current_stage=1, stage_fuels=[[1, 5.0]]),       # only 5 s later: limited
              snap(t=125, current_stage=1, stage_fuels=[[1, 5.0]]))       # 25 s later: now allowed
    assert [e.ts for e in out if e.type == "low_fuel"] == [100, 125]


# ---------------------------------------------------------------- orbit

def test_orbit_needs_periapsis_above_the_atmosphere_held_briefly():
    det = joined(mean_altitude=80000.0)
    low = dict(apoapsis_altitude=86000.0, periapsis_altitude=20000.0, situation="sub_orbital", mean_altitude=80000.0)
    assert fed(det, *[snap(t=100 + i, **low) for i in range(10)]) == []     # apoapsis alone never counts
    high = dict(low, periapsis_altitude=71000.0, situation="orbiting")
    out = fed(det, snap(t=110, **high), snap(t=111, **high), snap(t=114, **high), snap(t=115, **high))
    assert types(out) == ["orbit_achieved"] and out[0].ts == 114
    assert out[0].caption == "Orbit achieved: 86.0 km x 71.0 km"


def test_orbit_resets_its_timer_if_periapsis_dips_again():
    det = joined(mean_altitude=80000.0)
    hi = dict(apoapsis_altitude=86000.0, periapsis_altitude=71000.0, mean_altitude=80000.0)
    lo = dict(hi, periapsis_altitude=60000.0)
    assert fed(det, snap(t=100, **hi), snap(t=102, **hi), snap(t=102.5, **lo), snap(t=104, **hi),
               snap(t=106, **hi)) == []
    assert types(fed(det, snap(t=107.5, **hi))) == ["orbit_achieved"]


def test_orbit_uses_70km_when_the_body_reports_no_atmosphere_depth():
    det = joined(mean_altitude=80000.0, atmosphere_depth=0.0)
    hi = dict(atmosphere_depth=0.0, apoapsis_altitude=90000.0, periapsis_altitude=69000.0, mean_altitude=80000.0)
    assert fed(det, snap(t=100, **hi), snap(t=110, **hi)) == []
    hi["periapsis_altitude"] = 71000.0
    assert types(fed(det, snap(t=111, **hi), snap(t=115, **hi))) == ["orbit_achieved"]


def test_joining_while_already_in_orbit_does_not_celebrate():
    det = EventDetector()
    s = dict(situation="orbiting", apoapsis_altitude=86000.0, periapsis_altitude=80000.0, mean_altitude=83000.0)
    assert fed(det, *[snap(t=100 + i, **s) for i in range(10)]) == []


# ---------------------------------------------------------------- leaving atmosphere / reentry

def test_leaving_atmosphere_then_reentry():
    det = joined()
    out = fed(det, snap(t=100, mean_altitude=69000.0), snap(t=101, mean_altitude=70100.0),
              snap(t=110, mean_altitude=95000.0), snap(t=200, mean_altitude=71000.0),
              snap(t=210, mean_altitude=69500.0, vertical_speed=-900.0))
    assert types(out) == ["leaving_atmosphere", "reentry"]
    assert out[0].caption.startswith("Leaving atmosphere: 70.0 km")
    assert out[1].caption.startswith("Reentry: descending through 70.0 km")


def test_no_flip_flop_when_hovering_at_the_edge_of_the_atmosphere():
    det = joined()
    alts = [69900, 70050, 69900, 70050, 69950, 70010]
    out = fed(det, *[snap(t=100 + i * 5, mean_altitude=a) for i, a in enumerate(alts)])
    assert types(out) == ["leaving_atmosphere"]          # dips under 70 km by less than the margin


def test_no_reentry_when_joining_high_up_and_staying_there():
    det = EventDetector()
    assert fed(det, snap(t=100, mean_altitude=90000.0), snap(t=110, mean_altitude=91000.0)) == []


def test_airless_body_has_no_atmosphere_events():
    det = EventDetector()
    out = fed(det, *[snap(t=100 + i, body="Mun", atmosphere_depth=0.0, mean_altitude=a)
                     for i, a in enumerate([100, 5000, 20000, 100000, 5000])])
    assert out == []


# ---------------------------------------------------------------- tumble

def test_tumble_needs_a_sustained_high_rotation_rate():
    det = joined()
    assert fed(det, snap(t=100, angular_speed=3.0), snap(t=100.1, angular_speed=0.1)) == []   # a blip
    out = fed(det, snap(t=101, angular_speed=1.5), snap(t=101.3, angular_speed=1.6), snap(t=101.6, angular_speed=1.6))
    assert types(out) == ["tumble"] and out[0].numbers["rate_deg_s"] == 92


def test_tumble_does_not_repeat_until_the_vessel_calms_down():
    det = joined()
    spin = [snap(t=100 + i * 0.5, angular_speed=2.0) for i in range(80)]            # 40 s of spinning
    assert types(fed(det, *spin)) == ["tumble"]
    calm = snap(t=141, angular_speed=0.1)
    out = fed(det, calm, snap(t=152, angular_speed=2.0), snap(t=153, angular_speed=2.0))
    assert types(out) == ["tumble"]


def test_no_tumble_on_the_ground():
    det = EventDetector()
    assert fed(det, snap(t=1, situation="pre_launch", throttle=0, angular_speed=5.0, vertical_speed=0),
               snap(t=3, situation="pre_launch", throttle=0, angular_speed=5.0, vertical_speed=0)) == []


# ---------------------------------------------------------------- crash / flight over

def test_hard_impact_is_a_crash():
    det = joined(speed=80.0, g_force=1.0)
    out = fed(det, snap(t=100, speed=80.0, g_force=1.0), snap(t=100.1, situation="landed", speed=0.0, g_force=1.0))
    assert types(out) == ["crash"] and out[0].caption == "Crash: hard impact at 80 m/s, 1.0 g"


def test_high_g_at_touchdown_is_a_crash_even_if_speed_reads_low():
    det = joined(speed=5.0, g_force=1.0)
    out = fed(det, snap(t=100, speed=5.0, g_force=25.0), snap(t=100.1, situation="splashed", speed=0.0))
    assert types(out) == ["crash"]


def test_gentle_landing_is_flight_over_not_a_crash():
    det = joined(speed=4.0, g_force=1.0)
    out = fed(det, snap(t=100, speed=4.0, g_force=1.2), snap(t=100.1, situation="landed", speed=0.0, g_force=1.0))
    assert types(out) == ["flight_over"] and out[0].caption == "Touchdown on Kerbin at 4.0 m/s"
    out = fed(joined(speed=4.0, g_force=1.0), snap(t=100, speed=4.0, g_force=1.2), snap(t=100.1, situation="splashed", speed=0.0))
    assert out[0].caption == "Splashdown on Kerbin at 4.0 m/s"


def test_nothing_is_announced_after_the_flight_is_over():
    det = joined()
    fed(det, snap(t=100, speed=80.0), snap(t=100.1, situation="landed", speed=0.0))
    assert fed(det, snap(t=101, situation="landed", angular_speed=9.0, speed=0.0),
               snap(t=105, situation="landed", angular_speed=9.0, speed=0.0)) == []


# ---------------------------------------------------------------- vessel gone (None)

def test_none_is_safe_before_any_flight():
    det = EventDetector()
    assert [det.feed(None) for _ in range(50)] == [[]] * 50


def test_vessel_vanishing_mid_ascent_is_a_crash_after_a_couple_of_seconds():
    det = joined()
    det.feed(snap(t=100, mean_altitude=12300.0, speed=450.0))
    out = []
    for _ in range(19):
        out += det.feed(None)
    assert out == []                                 # a short blip is ignored
    out = det.feed(None)
    assert types(out) == ["crash"] and out[0].caption == "Vessel lost at 12.3 km, last speed 450 m/s"
    assert det.feed(None) == []                       # only once


def test_short_none_blip_does_not_cause_anything():
    det = joined()
    det.feed(snap(t=100))
    for _ in range(5):
        det.feed(None)
    assert det.feed(snap(t=101)) == []
    for _ in range(19):
        assert det.feed(None) == []                  # counter restarted


def test_vessel_vanishing_in_orbit_is_flight_over():
    det = joined()
    det.feed(snap(t=100, situation="orbiting", periapsis_altitude=80000.0, apoapsis_altitude=86000.0,
                  mean_altitude=83000.0))
    out = []
    for _ in range(20):
        out += det.feed(None)
    assert types(out) == ["flight_over"]


# ---------------------------------------------------------------- new launch resets

def test_second_launch_after_returning_to_the_pad_fires_again():
    det = EventDetector()
    pad = snap(t=1, situation="pre_launch", throttle=0, vertical_speed=0)
    out = fed(det, pad, snap(t=2), snap(t=3, situation="landed", speed=50.0))   # first flight ends in a crash
    assert types(out) == ["liftoff", "crash"]
    out = fed(det, snap(t=1, situation="pre_launch", throttle=0, vertical_speed=0),
              snap(t=1.1, situation="pre_launch", throttle=0, vertical_speed=0), snap(t=2))
    assert types(out) == ["liftoff"]
    assert det.resets == 1


def test_time_going_backwards_starts_a_new_flight():
    det = EventDetector()
    fed(det, snap(t=500, situation="pre_launch", throttle=0, vertical_speed=0), snap(t=501))
    out = fed(det, snap(t=10, situation="pre_launch", throttle=0, vertical_speed=0), snap(t=11))
    assert types(out) == ["liftoff"] and det.resets == 1


# ---------------------------------------------------------------- config

def test_config_overrides_and_unknown_keys():
    cfg = EventConfig.from_dict({"low_fuel_pct": 25, "nonsense": 1})
    assert cfg.low_fuel_pct == 25 and cfg.tumble_rad_s == 1.0
    det = EventDetector(cfg)
    det.feed(snap(t=99))
    assert types(det.feed(snap(t=100, stage_fuels=[[2, 20.0]]))) == ["low_fuel"]
    assert EventConfig.from_dict(None) == EventConfig()


# ---------------------------------------------------------------- mission log

def test_mission_log_assigns_ids_and_never_duplicates_on_reconnect():
    mon = MissionMonitor()
    samples = load_fixture("launch")
    for t in (0.0, 5.0, 6.5, 7.0):
        mon.process(interpolate(samples, t))
    epoch, rev, entries = mon.read(None, 0)
    assert [e["type"] for e in entries] == ["liftoff"] and entries[0]["id"] == 1
    assert entries[0]["callout"] is None
    epoch2, rev2, entries2 = mon.read(epoch, rev)
    assert epoch2 == epoch and entries2 == []


def test_attaching_a_radio_line_sends_the_entry_again_but_only_once():
    mon = MissionMonitor()
    samples = load_fixture("launch")
    for t in (0.0, 6.5):
        mon.process(interpolate(samples, t))
    epoch, rev, entries = mon.read(None, 0)
    assert mon.update_callout(entries[0]["id"], epoch, {"status": "ok", "text": "Liftoff, flight."})
    epoch, rev2, changed = mon.read(epoch, rev)
    assert [e["id"] for e in changed] == [entries[0]["id"]] and changed[0]["callout"]["text"] == "Liftoff, flight."
    assert mon.read(epoch, rev2)[2] == []


def test_a_late_radio_line_for_a_cleared_flight_is_ignored():
    mon = MissionMonitor()
    samples = load_fixture("launch")
    for t in (0.0, 6.5):
        mon.process(interpolate(samples, t))
    epoch, _, entries = mon.read(None, 0)
    mon.reset()
    assert mon.update_callout(entries[0]["id"], epoch, {"status": "ok", "text": "x"}) is None
    assert mon.read(None, 0)[2] == []


def test_mission_log_clears_on_reset_and_on_a_new_launch():
    mon = MissionMonitor()
    samples = load_fixture("launch")
    for t in (0.0, 6.5):
        mon.process(interpolate(samples, t))
    epoch, rev, entries = mon.read(None, 0)
    assert len(entries) == 1
    mon.reset()                                            # mock restart / scenario change / mode change
    epoch2, rev2, entries2 = mon.read(epoch, rev)
    assert epoch2 != epoch and entries2 == []
    for t in (0.0, 6.5, 0.0, 6.5):                         # fly, restart the fixture, fly again
        mon.process(interpolate(samples, t))
    epoch3, rev3, entries3 = mon.read(epoch2, rev2)
    assert epoch3 != epoch2 and [e["type"] for e in entries3] == ["liftoff"]


def test_mission_log_accepts_none():
    mon = MissionMonitor()
    for _ in range(30):
        assert mon.process(None) == []
