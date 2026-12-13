"""Ambient events (pad intro, targets, new worlds, milestones, power, g-load, crew, docking) and idle chatter."""
import random

import pytest

from jebcom.ambient import AmbientDetector
from jebcom.context import mock_context
from jebcom.events import EventConfig, MissionMonitor
from jebcom.telemetry import Telemetry, interpolate, load_fixture


def snap(**kw):
    base = dict(t=100.0, vessel_name="Test", situation="flying", body="Kerbin", mean_altitude=5000.0,
                speed=300.0, vertical_speed=200.0, g_force=2.0, dynamic_pressure=10000.0,
                atmosphere_density=0.5, apoapsis_altitude=20000.0, periapsis_altitude=-500000.0,
                atmosphere_depth=70000.0, throttle=1.0, current_stage=2, available_thrust=100000.0,
                liquid_fuel_pct=80.0, stage_fuels=[[2, 80.0]], angular_speed=0.02)
    base.update(kw)
    return Telemetry(**base)


def pad(t=0.0, **kw):
    return snap(t=t, situation="pre_launch", throttle=0.0, vertical_speed=0.0, mean_altitude=75.0, speed=0.0, **kw)


def det(**cfg):
    return AmbientDetector(EventConfig(**cfg), random.Random(7))


def feed(d, tel, ctx=None, in_flight=True, over=False, other=(), allow=True):
    return d.feed(tel, ctx, in_flight, over, list(other), allow)


def kinds(events):
    return [e.type for e in events]


CTX = mock_context(5.0)


# ---------------------------------------------------------------- pad introduction

def test_pad_intro_once_with_size_mass_and_crew():
    d = det(chatter=False)
    out = []
    for t in range(4):
        out += feed(d, pad(t), CTX, in_flight=False)
    assert kinds(out) == ["pad_intro"]
    assert out[0].caption == "On the pad: Mock Rocket I, 38.2 t, 31 m tall, 2 crew"
    assert [c["name"] for c in out[0].numbers["crew"]] == ["Jebediah Kerman", "Bill Kerman"]
    assert out[0].numbers["mass_t"] == 38.2 and out[0].numbers["twr"] == 1.5


def test_pad_intro_for_an_unmanned_craft_and_none_when_joining_mid_flight():
    d = det(chatter=False)
    probe = dict(mock_context(5.0), crew=[], crew_count=0)
    out = feed(d, pad(0), probe, in_flight=False) + feed(d, pad(1), probe, in_flight=False)
    assert out[0].caption.endswith("unmanned") and "crew" not in out[0].numbers
    d = det(chatter=False)
    assert feed(d, snap(t=1), CTX) + feed(d, snap(t=2), CTX) == []


def test_pad_intro_waits_for_the_briefing_and_fires_again_after_a_reset():
    d = det(chatter=False)
    assert feed(d, pad(0), None, in_flight=False) + feed(d, pad(1), None, in_flight=False) == []
    assert kinds(feed(d, pad(2), CTX, in_flight=False)) == ["pad_intro"]
    d.reset()
    feed(d, pad(0), CTX, in_flight=False)
    assert kinds(feed(d, pad(1), CTX, in_flight=False)) == ["pad_intro"]


# ---------------------------------------------------------------- targets (read only)

def test_targets_set_changed_and_cleared_but_the_starting_target_is_not_news():
    d = det(chatter=False)
    mun = dict(CTX, target_kind="body", target_name="Mun")
    assert feed(d, snap(t=1), mun) + feed(d, snap(t=2), mun) == []              # already targeted at start
    out = feed(d, snap(t=3), dict(CTX, target_kind="body", target_name="Minmus"))
    assert kinds(out) == ["target_changed"] and out[0].caption == "Target changed: Mun to Minmus"
    out = feed(d, snap(t=4), dict(CTX, target_kind="", target_name=""))
    assert kinds(out) == ["target_cleared"] and "Minmus" in out[0].caption
    out = feed(d, snap(t=5), dict(CTX, target_kind="vessel", target_name="Station Alpha"))
    assert kinds(out) == ["target_set"] and out[0].caption == "Target set: Station Alpha" and out[0].numbers["kind"] == "vessel"
    assert feed(d, snap(t=6), dict(CTX, target_kind="vessel", target_name="Station Alpha")) == []


def test_target_set_from_nothing():
    d = det(chatter=False)
    feed(d, snap(t=1), CTX)
    feed(d, snap(t=2), CTX)
    out = feed(d, snap(t=3), dict(CTX, target_kind="body", target_name="Mun"))
    assert kinds(out) == ["target_set"] and out[0].numbers == {"target": "Mun", "kind": "body"}


# ---------------------------------------------------------------- new worlds

def test_entering_another_worlds_sphere_of_influence():
    d = det(chatter=False)
    feed(d, snap(t=1, body="Kerbin"), None)
    out = feed(d, snap(t=2, body="Mun", mean_altitude=2_200_000.0), dict(CTX, body="Mun", gravity=1.63))
    assert kinds(out) == ["soi_change"] and out[0].caption == "Entering Mun's sphere of influence"
    assert out[0].numbers == {"body": "Mun", "from_body": "Kerbin", "gravity_ms2": 1.63}
    assert feed(d, snap(t=3, body="Mun", mean_altitude=2_000_000.0), CTX) == []


# ---------------------------------------------------------------- milestones, apoapsis, g, power, crew, docking

def test_altitude_milestones_going_up_once_each_and_never_on_the_way_down():
    d = det(chatter=False)
    feed(d, snap(t=0, mean_altitude=5000.0), None)
    out = []
    for t, alt, vs in [(1, 9000, 200), (2, 10500, 200), (3, 24000, 200), (4, 26000, 200), (5, 9000, -200),
                       (6, 11000, 200), (7, 60000, 400), (8, 120000, 400)]:
        out += feed(d, snap(t=t, mean_altitude=float(alt), vertical_speed=float(vs)), None)
    assert [e.caption for e in out] == ["Altitude milestone: 10 km", "Altitude milestone: 25 km",
                                        "Altitude milestone: 50 km", "Altitude milestone: 100 km"]


def test_a_big_jump_announces_the_highest_milestone_only_and_joining_high_up_announces_none():
    d = det(chatter=False)
    feed(d, snap(t=0, mean_altitude=5000.0), None)
    out = feed(d, snap(t=1, mean_altitude=60000.0, vertical_speed=900.0), None)
    assert [e.caption for e in out] == ["Altitude milestone: 50 km"]
    d = det(chatter=False)
    feed(d, snap(t=0, mean_altitude=90000.0), None)
    assert feed(d, snap(t=1, mean_altitude=95000.0), None) == []


def test_no_milestones_while_still_on_the_ground_and_thresholds_are_configurable():
    d = det(chatter=False)
    feed(d, pad(0), None, in_flight=False)
    assert feed(d, snap(t=1, mean_altitude=15000.0), None, in_flight=False) == []
    d = AmbientDetector(EventConfig.from_dict({"milestones_m": [3000, 1000], "chatter": False}), random.Random(1))
    feed(d, snap(t=0, mean_altitude=500.0), None)
    assert feed(d, snap(t=1, mean_altitude=1500.0), None)[0].caption == "Altitude milestone: 1 km"


def test_apoapsis_clearing_the_atmosphere_once():
    d = det(chatter=False)
    feed(d, snap(t=0, apoapsis_altitude=60000.0), None)
    out = feed(d, snap(t=1, apoapsis_altitude=72000.0), None)
    assert kinds(out) == ["apoapsis_clear"] and out[0].caption == "Apoapsis above the atmosphere: 72.0 km"
    assert feed(d, snap(t=2, apoapsis_altitude=90000.0), None) == []
    d = det(chatter=False)
    feed(d, snap(t=0, apoapsis_altitude=90000.0), None)
    assert feed(d, snap(t=1, apoapsis_altitude=95000.0), None) == []


def test_low_power_once_until_it_recovers():
    d = det(chatter=False)
    feed(d, snap(t=0), dict(CTX, electric_pct=80.0))
    out = []
    for t, pct in [(1, 25.0), (2, 19.0), (3, 12.0), (4, 30.0), (5, 18.0), (6, 60.0), (7, 15.0)]:
        out += feed(d, snap(t=float(t)), dict(CTX, electric_pct=pct))
    assert [e.numbers["electric_pct"] for e in out] == [19, 15]
    assert out[0].caption == "Low electric charge: 19%"


def test_high_g_with_a_re_arm_and_a_rate_limit():
    d = det(chatter=False)
    feed(d, snap(t=0, g_force=1.0), None)
    out = []
    for t, g in [(1, 3.0), (2, 5.2), (3, 6.0), (4, 3.0), (5, 2.0), (6, 4.5)]:
        out += feed(d, snap(t=float(t), g_force=g), None)
    assert [e.caption for e in out] == ["High g-load: 5.2 g"]                  # the second is inside the 10 s limit
    assert [e.caption for e in feed(d, snap(t=30.0, g_force=1.0), None) + feed(d, snap(t=31.0, g_force=7.0), None)] == ["High g-load: 7.0 g"]


def test_fewer_crew_aboard_is_noticed():
    d = det(chatter=False)
    feed(d, snap(t=0), dict(CTX, crew_count=2))
    assert feed(d, snap(t=1), dict(CTX, crew_count=2)) == []
    out = feed(d, snap(t=2), dict(CTX, crew_count=1))
    assert kinds(out) == ["crew_change"] and out[0].caption == "Crew aboard changed: 2 to 1"


def test_docking_and_escape():
    d = det(chatter=False)
    feed(d, snap(t=0, situation="orbiting"), None)
    out = feed(d, snap(t=1, situation="docked", vessel_name="Combo"), None)
    assert kinds(out) == ["docked"] and out[0].caption == "Docked: Combo"
    out = feed(d, snap(t=2, situation="escaping", body="Kerbin", speed=3400.0), None)
    assert kinds(out) == ["escape"] and out[0].caption == "On an escape trajectory from Kerbin"


# ---------------------------------------------------------------- idle chatter

def run_quiet(d, ctx, seconds, start=100.0, step=1.0, **kw):
    out, t = [], start
    while t < start + seconds:
        out += feed(d, snap(t=t, vertical_speed=0.0, g_force=1.0, throttle=0.0), ctx, **kw)
        t += step
    return out


def test_chatter_waits_for_a_quiet_stretch_then_speaks_with_a_real_topic():
    d = det()
    out = run_quiet(d, CTX, 40)
    assert out == []                                            # not before the minimum quiet time (45 s)
    out = run_quiet(d, CTX, 130, start=140.0)
    assert len(out) >= 1 and all(e.type == "chatter" for e in out)
    first = out[0]
    assert first.numbers["angle"] in {"crew", "history", "vehicle", "target", "world", "status", "propulsion",
                                      "time", "power", "parts", "lore"}
    assert first.caption and first.ts >= 140.0


def test_chatter_is_spaced_out_and_never_repeats_a_topic_back_to_back():
    d = det()
    out = run_quiet(d, CTX, 1500)
    assert 8 <= len(out) <= 35                                  # roughly one every 45 to 110 s of quiet
    gaps = [b.ts - a.ts for a, b in zip(out, out[1:])]
    assert min(gaps) >= 44 and max(gaps) <= 112
    angles = [e.numbers["angle"] for e in out]
    assert all(a != b for a, b in zip(angles, angles[1:]))
    assert len(set(angles)) >= 5                                # a decent spread of subjects


def test_chatter_captions_are_grounded_in_the_briefing_and_the_flight():
    d = det()
    out = run_quiet(d, mock_context(300.0), 4000)
    caps = {e.numbers["angle"]: e for e in out}
    assert caps["crew"].caption.startswith("Crew: Jebediah Kerman (pilot, 3 stars, veteran, badass, fearless)")
    assert caps["vehicle"].caption == "Vehicle: Mock Rocket I, 38.2 t, 31 m long, 2.5 m wide, 3 stages, 14 parts, 3 engines"
    assert caps["target"].caption == "Target: Mun"
    assert caps["history"].caption.startswith("Crew history: ") and "Orbit Kerbin" in caps["history"].caption
    assert caps["status"].caption.startswith("Status: ")
    assert caps["world"].caption == "Location: Kerbin, surface gravity 9.81 m/s2"


def test_activity_resets_the_quiet_timer_and_nothing_is_said_when_off_or_over_or_ai_down():
    d = det()
    t = 100.0
    out = []
    for i in range(300):                                        # an event every 30 s: never quiet for long enough
        out += feed(d, snap(t=t, vertical_speed=0.0), CTX, other=[object()] if i % 30 == 0 else [])
        t += 1.0
    assert [e for e in out if e.type == "chatter"] == []
    assert run_quiet(det(chatter=False), CTX, 600) == []
    assert run_quiet(det(), CTX, 600, allow=False) == []        # the AI is not working: no chatter
    d = det()
    run_quiet(d, CTX, 20)
    assert feed(d, snap(t=900.0), CTX, over=True) == []         # the flight is over


def test_turning_chatter_back_on_waits_a_full_quiet_period():
    d = det()
    run_quiet(d, CTX, 300, allow=False)
    assert run_quiet(d, CTX, 30, start=400.0) == []             # just re-enabled: the 45 s timer starts now


def test_on_the_pad_only_a_couple_of_remarks_and_never_a_flight_status():
    d = det(chatter_pad_max=2)
    out = []
    for t in range(0, 900):
        out += feed(d, pad(float(t)), dict(CTX), in_flight=False)
    chat = [e for e in out if e.type == "chatter"]
    assert len(chat) == 2
    assert all(e.numbers["angle"] not in ("status", "propulsion", "time") for e in chat)


def test_chatter_without_a_briefing_can_still_talk_about_the_flight():
    d = det()
    out = [e for e in run_quiet(d, None, 3000) if e.type == "chatter"]
    assert out and {e.numbers["angle"] for e in out} <= {"status", "propulsion"}


# ---------------------------------------------------------------- inside the mission monitor, on the fixtures

def play(name, ctx_scenario, seed=3, chatter=True, **cfg):
    mon = MissionMonitor(EventConfig(chatter=chatter, **cfg), random.Random(seed))
    samples = load_fixture(name)
    t, events = samples[0].t, []
    while t <= samples[-1].t:
        events += mon.process(interpolate(samples, t), mock_context(t, ctx_scenario))
        t += 0.1
    return mon, events


def test_the_orbital_launch_gets_the_new_moments_in_a_sensible_order():
    mon, ev = play("launch", "launch")
    kinds_ = [e["type"] for e in ev]
    once = ["pad_intro", "liftoff", "altitude_milestone", "apoapsis_clear", "target_set", "low_power", "orbit_achieved"]
    assert kinds_.index("pad_intro") < kinds_.index("liftoff")
    assert [e["caption"] for e in ev if e["type"] == "altitude_milestone"] == [
        "Altitude milestone: 10 km", "Altitude milestone: 25 km", "Altitude milestone: 50 km"]
    by_type = {t: [e for e in ev if e["type"] == t] for t in once}
    assert len(by_type["pad_intro"]) == 1 and len(by_type["apoapsis_clear"]) == 1
    assert len(by_type["target_set"]) == 1 and by_type["target_set"][0]["caption"] == "Target set: Mun"
    assert 199 <= by_type["target_set"][0]["ts"] <= 203
    assert len(by_type["low_power"]) == 1 and 375 <= by_type["low_power"][0]["ts"] <= 385
    assert by_type["apoapsis_clear"][0]["ts"] < by_type["orbit_achieved"][0]["ts"]
    chat = [e for e in ev if e["type"] == "chatter"]
    assert len(chat) < 8                  # a busy ascent leaves little quiet time, so remarks are rare here
    ids = [e["id"] for e in ev]
    assert ids == sorted(set(ids))                                  # no duplicate ids, in order


def test_chatter_can_be_turned_off_and_the_crash_fixture_ends_quietly():
    mon, ev = play("launch", "launch", chatter=False)
    assert not [e for e in ev if e["type"] == "chatter"]
    mon, ev = play("crash", "crash")
    kinds_ = [e["type"] for e in ev]
    assert "crash" in kinds_ and kinds_.index("pad_intro") == 0
    after = kinds_[kinds_.index("crash") + 1:]
    assert after == []                                              # nothing at all after the flight is over


def test_a_new_launch_starts_the_ambient_events_fresh():
    mon = MissionMonitor(EventConfig(chatter=False), random.Random(1))
    samples = load_fixture("launch")
    got = []
    for t in (0.0, 0.1, 0.2, 6.5, 0.0, 0.1, 0.2):                   # fly a moment, restart the fixture, fly again
        got += mon.process(interpolate(samples, t), mock_context(t))
    assert [e["type"] for e in got].count("pad_intro") == 2


def test_recent_captions_give_the_ai_context_without_chatter():
    mon, ev = play("launch", "launch", chatter_min_s=3.0, chatter_max_s=4.0)     # lots of chatter on purpose
    staging = [e for e in ev if e["type"] == "chatter"] and [e for e in ev if e["type"] == "staging"][-1]
    prior = mon.recent_captions(staging["id"], 5)
    all_prior = [e["caption"] for e in ev if e["id"] < staging["id"] and e["type"] != "chatter"]
    assert list(prior) == all_prior[-5:] and len(prior) == 5
    chat_before = [e for e in ev if e["id"] < staging["id"] and e["type"] == "chatter"]
    assert chat_before                                              # there was chatter before it...
    assert not any(e["caption"] in prior for e in chat_before)      # ...and none of it is in the AI's history
