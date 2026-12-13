"""Context awareness: stale numbers on fast moments, silence after a flight ends, crash awareness, calm-only
chatter with no repeats, part and world lore, science and docking events, and the mission notes."""
import random
import time
from types import SimpleNamespace

import pytest

from jebcom import stale
from jebcom.callouts import FAST_NOTE, CalloutResult, CalloutRunner, Transcript, build_messages, validate_line
from jebcom.context import briefing_lines, mock_context, read_context
from jebcom.debrief import check_reply, packet_for_prompt, parse_reply
from jebcom.events import MissionMonitor
from jebcom.lore import LORE_PATH, Lore
from jebcom.stale import is_fast, stale_proof
from jebcom.telemetry import Telemetry, interpolate, load_fixture
from test_ambient import CTX, det, feed, kinds, run_quiet, snap
from test_callouts import EVENT, make_service
from test_debrief import good_text, make_packet, reply
from test_tts import cfg, make_speaker, wait_for
from test_variety import run_for

LEAVING = {"id": 1, "type": "leaving_atmosphere", "ts": 150.0, "met": 150.0, "fast": True,
           "caption": "Leaving atmosphere: 70.0 km at 1532 m/s", "numbers": {"altitude_km": 70.0, "speed_ms": 1532}}


def tel(**kw):
    base = dict(t=1.0, vessel_name="T", situation="flying", vertical_speed=0.0, throttle=0.0, angular_speed=0.0,
                g_force=1.0)
    base.update(kw)
    return Telemetry(**base)


# ---------------------------------------------------------------- stale numbers

def test_what_counts_as_fast():
    assert is_fast(tel(vertical_speed=250.0)) and is_fast(tel(vertical_speed=-120.0))      # climbing or falling
    assert is_fast(tel(throttle=0.6)) and is_fast(tel(angular_speed=2.0)) and is_fast(tel(g_force=4.0))
    assert not is_fast(tel(situation="orbiting", vertical_speed=3.0))                      # coasting in orbit
    assert not is_fast(tel(situation="sub_orbital", vertical_speed=-40.0))                 # drifting down slowly
    assert not is_fast(tel(situation="pre_launch")) and not is_fast(tel(situation="landed")) and not is_fast(None)


def test_a_fast_moment_is_told_without_the_ships_current_numbers():
    ev = stale_proof(LEAVING)
    assert ev["caption"] == "Crossed the edge of the atmosphere, which is 70 km up"
    assert ev["numbers"] == {"atmosphere_edge_km": 70.0} and ev["fast"]
    assert "1532" not in str(ev)
    slow = stale_proof(dict(LEAVING, fast=False))
    assert slow["caption"] == LEAVING["caption"] and slow["numbers"] == LEAVING["numbers"]
    other = stale_proof({"type": "crash", "caption": "Crash: hard impact at 305 m/s", "numbers": {}, "fast": True})
    assert other["caption"] == "Crash: hard impact at 305 m/s"                              # no rule: unchanged


def test_every_rule_copes_with_missing_numbers():
    for t in stale._rules({}):
        ev = stale_proof({"type": t, "caption": "x", "numbers": {}, "fast": True})
        assert isinstance(ev["caption"], str) and ev["caption"]


def test_a_fast_event_prompt_warns_about_the_delay_and_the_check_rejects_the_ships_position():
    ev = stale_proof(LEAVING)
    user = build_messages("calm_flight_director", ev)[1]["content"]
    assert FAST_NOTE in user and "Crossed the edge of the atmosphere" in user and "1532" not in user
    ok, _, why = validate_line("We are at 90 kilometers now, looking good.", ev["caption"], ev["numbers"])
    assert not ok and "number" in why
    assert validate_line("We just crossed the edge of the atmosphere, 70 kilometers up.", ev["caption"], ev["numbers"])[0]
    assert FAST_NOTE not in build_messages("calm_flight_director", EVENT)[1]["content"]


def test_the_monitor_marks_moments_of_a_powered_climb_as_fast():
    mon = MissionMonitor()
    samples = load_fixture("launch")
    for t in (0.0, 1.0, 6.5):
        mon.process(interpolate(samples, t), mock_context(t))
    entries = mon.read(None, 0)[2]
    assert [e["fast"] for e in entries if e["type"] == "liftoff"] == [True]
    assert [e["fast"] for e in entries if e["type"] == "pad_intro"] == [False]


# ---------------------------------------------------------------- the runner

def entry(i=1, **kw):
    return dict(LEAVING, id=i, **kw)


def runner_for(tmp_path, replies, **llm):
    mon = MissionMonitor()
    service, client, _, _ = make_service(replies, tmp_path / "s", **llm)
    said, fast = [], []
    r = CalloutRunner(mon, service, Transcript(tmp_path), lambda: "calm_flight_director", on_final=said.append,
                      on_final_fast=fast.append)
    return r, mon, client, said, fast


def test_a_fast_moment_reaches_the_ai_without_stale_numbers_and_is_spoken_with_a_deadline(tmp_path):
    r, mon, client, said, fast = runner_for(tmp_path, ["We just crossed the edge of the atmosphere."])
    r.submit(entry(), mon.epoch)
    run_for(r)
    user = client.calls[0]["messages"][1]["content"]
    assert "Crossed the edge of the atmosphere" in user and "1532" not in user and FAST_NOTE in user
    assert fast == ["We just crossed the edge of the atmosphere."] and said == []


def test_with_no_ai_the_voice_says_the_stale_proof_caption(tmp_path):
    r, mon, client, said, fast = runner_for(tmp_path, [], api_keys={})
    r.submit(entry(), mon.epoch)
    assert fast == ["Crossed the edge of the atmosphere, which is 70 km up"] and said == []
    r.submit(entry(2, fast=False), mon.epoch)                                 # a slow moment keeps its numbers
    assert said == ["Leaving atmosphere: 70.0 km at 1532 m/s"]


def test_a_fast_line_that_waited_too_long_is_not_spoken(tmp_path):
    r, mon, client, said, fast = runner_for(tmp_path, ["We just crossed the edge of the atmosphere."])
    r.submit(entry(), mon.epoch)
    r._meta[1] = (time.monotonic() - 60.0, True)
    run_for(r)
    assert fast == [] and said == []


def test_nothing_older_than_the_end_of_the_flight_is_spoken_afterwards(tmp_path):
    r, mon, client, said, fast = runner_for(tmp_path, ["a", "b"])
    for i in (1, 2, 3):
        r.submit(entry(i, fast=False), mon.epoch)
    r.drop_waiting(3)                                                         # the crash is entry 3
    assert [item[0] for item in r._queue] == [3]
    r._finish(2, mon.epoch, CalloutResult("ok", text="Solar panel lost to heat."), "x", "low_power")
    assert said == []                                                         # a late answer is silenced too
    r._finish(3, mon.epoch, CalloutResult("ok", text="Vessel lost."), "x", "crash")
    assert said == ["Vessel lost."]


# ---------------------------------------------------------------- the voice

def test_a_line_that_waits_too_long_is_dropped_and_clear_cuts_everything(monkeypatch):
    sp, out, rend, c = make_speaker(monkeypatch, c=cfg(kerbal_mode=False), callout_s=0.4)
    try:
        sp.say("first line")
        assert wait_for(lambda: "callout" in out.kinds(), 1.0)
        sp.say("stale line", max_wait_s=0.05)
        sp.say("patient line")
        assert wait_for(lambda: "patient line" in rend.said, 3.0)
        assert "stale line" not in rend.said
        sp.say("one"), sp.say("two")
        sp.clear()
        time.sleep(0.8)
        assert "one" not in rend.said and "two" not in rend.said and ("stop",) in out.events
    finally:
        sp.stop()


# ---------------------------------------------------------------- crash awareness

def falling(t, vs=-200.0, alt=1500.0, peri=-300000.0, **kw):
    return snap(t=t, vertical_speed=vs, surface_altitude=alt, mean_altitude=alt + 100, periapsis_altitude=peri,
                throttle=0.0, g_force=1.0, **kw)


def test_a_fast_fall_toward_the_ground_on_an_impact_path_is_called_early_and_silences_the_rest():
    d = det()
    assert kinds(feed(d, falling(0, vs=-80.0, alt=9000.0), CTX)) == []
    out = feed(d, falling(1), CTX)
    assert kinds(out) == ["impact_imminent"]
    assert out[0].numbers == {"descent_ms": 200, "height_m": 1500}
    assert feed(d, falling(2), CTX) == []                                      # said once
    low_power = dict(CTX, electric_pct=5.0)
    assert feed(d, falling(3), low_power) == []                                # trivia is dropped while it falls
    still = []
    for t in range(10, 410):                                                   # still falling for minutes: no chatter
        still += feed(d, falling(float(t)), CTX)
    assert still == []
    assert "impact_imminent" not in kinds(feed(d, falling(500, vs=-8.0), CTX))   # a parachute caught it
    assert not d.doomed


@pytest.mark.parametrize("kw", [dict(vs=-8.0), dict(peri=50000.0), dict(alt=9000.0), dict(vs=-60.0)])
def test_a_normal_descent_is_not_called_an_impact(kw):
    d = det()
    feed(d, falling(0, vs=-5.0, alt=9000.0, peri=-300000.0), CTX)
    assert kinds(feed(d, falling(1, **kw), CTX)) == []


# ---------------------------------------------------------------- science and docking

def test_new_science_data_is_reported_once_and_clearing_it_is_noted():
    d = det(chatter=False)
    base = snap(t=0.0, throttle=0.0, vertical_speed=0.0)
    assert feed(d, base, dict(CTX, science_ready=1, science_titles=["Thermometer"])) == []   # already there: not news
    out = feed(d, snap(t=5.0, throttle=0.0), dict(CTX, science_ready=2, science_titles=["Thermometer", "Barometer"]))
    assert kinds(out) == ["science_data"] and "Thermometer, Barometer" in out[0].caption
    assert feed(d, snap(t=9.0, throttle=0.0), dict(CTX, science_ready=2, science_titles=["Thermometer", "Barometer"])) == []
    out = feed(d, snap(t=15.0, throttle=0.0), dict(CTX, science_ready=0, science_titles=[]))
    assert kinds(out) == ["science_cleared"]


def test_closing_on_a_target_vessel_is_announced_once_and_rearms_when_far():
    d = det(chatter=False)
    ctx = dict(CTX, target_kind="vessel", target_name="Station Alpha")
    feed(d, snap(t=0.0, throttle=0.0), dict(ctx, target_distance_m=9000.0))
    out = feed(d, snap(t=5.0, throttle=0.0), dict(ctx, target_distance_m=1500.0))
    assert kinds(out) == ["close_approach"] and out[0].caption == "Closing on Station Alpha: 1500 m"
    assert feed(d, snap(t=9.0, throttle=0.0), dict(ctx, target_distance_m=300.0)) == []
    feed(d, snap(t=20.0, throttle=0.0), dict(ctx, target_distance_m=9000.0))
    assert kinds(feed(d, snap(t=30.0, throttle=0.0), dict(ctx, target_distance_m=1000.0))) == ["close_approach"]


def test_the_briefing_reads_parts_science_and_distance_read_only():
    v = SimpleNamespace(
        name="Probe", parts=SimpleNamespace(
            all=[SimpleNamespace(title="Rockomax X200-8 Fuel Tank"), SimpleNamespace(title="Rockomax X200-8 Fuel Tank"),
                 SimpleNamespace(title="Probodobodyne OKTO")],
            engines=[], experiments=[SimpleNamespace(title="Thermometer", has_data=True),
                                     SimpleNamespace(title="Barometer", has_data=False)]),
        reference_frame="vf")
    tv = SimpleNamespace(name="Station", position=lambda frame: (3.0, 4.0, 0.0) if frame == "vf" else (0, 0, 0))
    conn = SimpleNamespace(space_center=SimpleNamespace(game_mode=SimpleNamespace(name="career"),
                                                        target_body=None, target_vessel=tv))
    cache = {}
    ctx = read_context(conn, v, None, cache)
    assert ctx.part_titles == ["Rockomax X200-8 Fuel Tank", "Probodobodyne OKTO"]
    assert (ctx.science_ready, ctx.science_titles) == (1, ["Thermometer"]) and ctx.target_distance_m == 5.0
    v.parts.all = [SimpleNamespace(title=SimpleNamespace())] * 3              # same count: titles are not read again
    assert read_context(conn, v, None, cache).part_titles == ["Rockomax X200-8 Fuel Tank", "Probodobodyne OKTO"]


# ---------------------------------------------------------------- calm chatter, no repeats, lore

def test_no_chatter_during_a_burn_a_spin_a_fast_climb_or_a_docking_approach():
    for kw, ctx in ((dict(throttle=1.0), CTX), (dict(angular_speed=2.0), CTX), (dict(g_force=3.0), CTX),
                    (dict(vertical_speed=300.0), CTX),
                    (dict(), dict(CTX, target_kind="vessel", target_name="S", target_distance_m=800.0))):
        d = det()
        out, t = [], 100.0
        while t < 700.0:
            base = dict(t=t, vertical_speed=0.0, g_force=1.0, throttle=0.0)
            base.update(kw)
            out += feed(d, snap(**base), ctx)
            t += 1.0
        assert [e for e in out if e.type == "chatter"] == [], kw


def test_the_size_and_weight_of_the_ship_is_mentioned_once_and_nothing_repeats_back_to_back():
    d = det()
    out = [e for e in run_quiet(d, mock_context(300.0), 6000) if e.type == "chatter"]
    angles = [e.numbers["angle"] for e in out]
    assert angles.count("vehicle") <= 1 and angles.count("crew") <= 3 and angles.count("world") <= 2
    by_angle = {}
    for e in out:
        by_angle.setdefault(e.numbers["angle"], []).append(e.ts)
    for a, times in by_angle.items():                                         # a subject comes back only after a while
        assert all(b - c >= d._COOLDOWN_S.get(a, 0) for c, b in zip(times, times[1:])), a


def test_part_and_world_lore_is_told_once_each():
    d = det()
    out = [e for e in run_quiet(d, mock_context(300.0), 8000) if e.type == "chatter"]
    lore = [e for e in out if e.numbers["angle"] in ("parts", "lore")]
    assert lore
    lines = [e.numbers["lore"] for e in lore]
    assert len(lines) == len(set(lines))                                       # never the same lore line twice
    parts = [e for e in lore if e.numbers["angle"] == "parts"]
    assert parts and all("Background: " in e.caption and e.numbers["part"] in e.caption for e in parts)
    mun = [e for e in lore if e.numbers["angle"] == "lore"]
    assert all(e.numbers["world"] in ("Kerbin", "Mun") for e in mun)


def test_the_lore_file_matches_parts_and_worlds_and_survives_bad_input(tmp_path):
    real = Lore(LORE_PATH)
    notes = real.part_notes(["Rockomax X200-8 Fuel Tank", "FL-T400 Fuel Tank", "Z-200 Rechargeable Battery Pack"], set())
    assert [t for t, _ in notes] == ["Rockomax X200-8 Fuel Tank", "Z-200 Rechargeable Battery Pack"]
    assert real.part_notes(["Rockomax X200-8 Fuel Tank"], {notes[0][1]}) == []   # used lines are skipped
    assert real.world_note("Duna") and real.world_note("Nowhere") is None
    path = tmp_path / "lore.yaml"
    path.write_text("parts:\n  - match: [Foo]\n    line: a foo\nworlds:\n  Bar: a bar\n", encoding="utf-8")
    mine = Lore(path)
    assert mine.part_notes(["A FOO thing"], set()) == [("A FOO thing", "a foo")] and mine.world_note("Bar") == "a bar"
    path.write_text("parts: [this is: not valid", encoding="utf-8")
    broken = Lore(path)
    assert broken.part_notes(["x"], set()) == [] and broken.world_note("Bar") is None
    assert Lore(tmp_path / "missing.yaml").part_notes(["x"], set()) == []


# ---------------------------------------------------------------- mission notes

NOTES = "A big satellite. We are trying to go to Duna and land a rover."


def test_the_notes_are_in_the_briefing_with_a_do_not_overuse_warning():
    text = "\n".join(briefing_lines(dict(mock_context(5.0), notes=NOTES)))
    assert NOTES in text and "never recite" in text and "most lines should not refer to them" in text
    assert "Mission notes" not in "\n".join(briefing_lines(mock_context(5.0)))


def test_the_ai_sees_the_notes_in_only_a_few_calls_and_never_on_a_fast_moment():
    service, client, _, _ = make_service(["Max-Q at 24.5 kPa, steady."] * 60)
    service.rng = random.Random(5)
    ctx = dict(mock_context(5.0), notes=NOTES)
    for _ in range(50):
        service.call(EVENT, "calm_flight_director", ctx)
    seen = sum(NOTES in c["messages"][1]["content"] for c in client.calls)
    assert 3 <= seen <= 20                                                     # about one call in five
    before = len(client.calls)
    for _ in range(10):
        service.call(dict(EVENT, fast=True), "calm_flight_director", ctx)
    assert not any(NOTES in c["messages"][1]["content"] for c in client.calls[before:])


def test_the_debrief_knows_the_mission_goal_but_is_told_not_to_claim_it():
    p = dict(make_packet(), notes=NOTES)
    prompt = packet_for_prompt(p)
    assert NOTES in prompt and "do not say the goal was reached unless the numbers show it" in prompt
    plain = make_packet()
    text = good_text(plain) + " The next stop is Duna."
    assert "name that is not in the data" in check_reply(parse_reply(reply(plain, text)), plain)[3]
    assert check_reply(parse_reply(reply(p, text)), p)[0]                      # a name from the notes is allowed
