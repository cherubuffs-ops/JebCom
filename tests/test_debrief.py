"""Phase 5: the mission debrief. Flight stats, when a flight ends, the verdict, the AI path with its fact
check, the plain fallback, the saved files, and a mock launch that ends with a debrief."""
import json

import pytest

from jebcom.callouts import validate_line
from jebcom.context import mock_context
from jebcom.debrief import (MAX_WORDS, MIN_WORDS, DebriefManager, DebriefRunner, FlightStats, MissionStore,
                            build_packet, check_reply, generate, known_names_text, packet_caption, parse_reply,
                            speech_seconds, spoken_debrief, template_debrief, template_verdict, time_text)
from jebcom.events import MissionMonitor
from jebcom.telemetry import Telemetry, interpolate, load_fixture
from test_callouts import APITimeoutError, make_service  # noqa: E402  (shared fakes)

CREW2 = [{"name": "Jebediah Kerman", "role": "Pilot"}, {"name": "Bill Kerman", "role": "Engineer"}]
ENTRIES = [
    {"type": "liftoff", "met": 0, "caption": "Liftoff"},
    {"type": "max_q", "met": 45, "caption": "Max-Q: 24.5 kPa at 5.2 km"},
    {"type": "staging", "met": 70, "caption": "Staging: stage 2 to 1 at 13.5 km"},
    {"type": "orbit_achieved", "met": 320, "caption": "Orbit achieved: 86.4 km x 84.1 km"},
]


def make_stats(crew=None, **over):
    s = FlightStats()
    s.started, s.t_start, s.t_last = True, 0.0, 400.0
    s.vessel, s.body, s.situation = "Mock Rocket I", "Kerbin", "orbiting"
    s.max_alt, s.max_speed, s.max_g, s.max_q, s.max_q_alt = 85200.0, 2310.0, 3.4, 24500.0, 5200.0
    s.max_apo, s.last_apo, s.last_peri, s.fuel_pct, s.delta_v = 86400.0, 86400.0, 84100.0, 12.0, 450.0
    s.crew = CREW2 if crew is None else crew
    s.crew_now = len(s.crew)
    for k, v in over.items():
        setattr(s, k, v)
    return s


def make_packet(outcome="orbit", entries=ENTRIES, end=None, **over):
    return build_packet(make_stats(**over), outcome, end or {}, entries, "automatic")


def good_text(p):
    n = p["numbers"]
    return (f"{p['vessel']} reached a stable orbit of {n['orbit_apoapsis_km']} by {n['orbit_periapsis_km']} "
            f"kilometers around {p['body']} with Jebediah Kerman and Bill Kerman aboard. Flight time was "
            f"{time_text(n['flight_time_s'])}. Peak altitude was {n['max_altitude_km']} kilometers, and the peak "
            f"load was {n['max_g']} g. {n['fuel_pct']:g} percent fuel "
            f"remained, which is a thin margin, so plan a little more fuel next time.")


def reply(p, text=None, verdict="Orbit with no spare fuel"):
    return json.dumps({"verdict": verdict, "text": text or good_text(p)})


# ---------------------------------------------------------------- flight stats

def test_stats_are_tracked_in_code_from_the_mock_launch():
    samples = load_fixture("launch")
    s = FlightStats()
    for smp in samples:
        s.feed(smp, mock_context(smp.t))
    assert s.started
    assert s.max_alt == pytest.approx(max(x.mean_altitude for x in samples))
    assert s.max_speed == pytest.approx(max(x.speed for x in samples))
    assert s.max_g == pytest.approx(max(x.g_force for x in samples))
    assert s.max_q == pytest.approx(max(x.dynamic_pressure for x in samples if x.atmosphere_density > 0))
    assert 24000 < s.max_q < 25000 and 5000 < s.max_q_alt < 5500          # the fixture's max-Q
    assert s.flight_time() == pytest.approx(samples[-1].t - 6.0, abs=1.0)   # from leaving the pad
    assert [c["name"] for c in s.crew] == ["Jebediah Kerman", "Bill Kerman"] and s.crew_now == 2


def test_nothing_counts_before_liftoff_and_a_none_is_ignored():
    s = FlightStats()
    s.feed(Telemetry(t=1.0, vessel_name="X", situation="pre_launch", mean_altitude=80.0, g_force=1.0))
    assert not s.started and s.max_alt == 0
    s.feed(None)
    assert not s.started


# ---------------------------------------------------------------- the facts packet and the plain debrief

def test_the_packet_holds_real_rounded_numbers():
    p = make_packet()
    n = p["numbers"]
    assert (p["vessel"], p["body"], p["outcome"], p["crew_status"]) == ("Mock Rocket I", "Kerbin", "orbit", "survived")
    assert n["max_altitude_km"] == 85.2 and n["max_speed_ms"] == 2310 and n["max_g"] == 3.4
    assert n["max_q_kpa"] == 24.5 and n["orbit_apoapsis_km"] == 86.4 and n["orbit_periapsis_km"] == 84.1
    assert n["fuel_pct"] == 12.0 and n["delta_v_ms"] == 450
    assert (n["flight_minutes"], n["flight_seconds"], n["stagings"], n["tumbles"]) == (6, 40, 1, 0)
    assert p["orbit_achieved"] and len(p["moments"]) == 4 and p["moments"][1]["t_s"] == 45


def test_unknown_quantities_are_left_out_not_made_up():
    p = make_packet(fuel_pct=None, delta_v=None, max_q=0.0, crew=[], crew_now=None)
    n = p["numbers"]
    assert not {"fuel_pct", "delta_v_ms", "max_q_kpa", "crew_count"} & set(n)
    assert p["crew_status"] == "unmanned"
    text = template_debrief(p)["text"]
    assert "fuel" not in text and "delta-v" not in text and "Max Q" not in text and "unmanned" in text


def test_the_plain_debrief_is_20_to_40_seconds_and_passes_the_same_fact_check_as_the_ai():
    for outcome, end in (("orbit", {}), ("crashed", {"impact_speed_ms": 21, "peak_g": 21.5}),
                         ("landed", {"impact_speed_ms": 4.2}), ("splashed", {"impact_speed_ms": 6.1}),
                         ("vessel_lost", {"altitude_km": 31.2, "speed_ms": 800}), ("crew_lost", {}), ("ended", {})):
        p = make_packet(outcome, end=end)
        d = template_debrief(p)
        words = len(d["text"].split())
        assert MIN_WORDS <= words <= MAX_WORDS, (outcome, words)
        assert 20 <= speech_seconds(spoken_debrief(d)) <= 40, (outcome, speech_seconds(spoken_debrief(d)))
        ok, _, why = validate_line(d["text"], packet_caption(p), p["numbers"], None, known_names_text(p), max_words=MAX_WORDS)
        assert ok, (outcome, why)


NO_ORBIT = [e for e in ENTRIES if e["type"] != "orbit_achieved"]


@pytest.mark.parametrize("outcome,entries,over,verdict", [
    ("orbit", ENTRIES, {}, "Textbook ascent"),                       # g under 4, no tumble, fuel left over
    ("orbit", ENTRIES, {"max_g": 5.5}, "Orbit achieved"),
    ("orbit", ENTRIES, {"fuel_pct": 5.0}, "Orbit achieved"),
    ("orbit", ENTRIES, {"fuel_pct": None}, "Orbit achieved"),
    ("orbit", ENTRIES + [{"type": "tumble", "met": 9, "caption": "Tumble"}], {}, "Orbit achieved"),
    ("crew_lost", ENTRIES, {}, "Crew lost"),
    ("vessel_lost", ENTRIES, {}, "Vessel lost"),
    ("landed", NO_ORBIT, {}, "Safe return"),
    ("landed", NO_ORBIT, {"crew": [], "crew_now": None}, "Soft landing"),
    ("landed", ENTRIES, {}, "Orbit and back"),
    ("ended", NO_ORBIT, {}, "Flight ended early"),
])
def test_verdict_rules(outcome, entries, over, verdict):
    assert template_verdict(make_packet(outcome, entries=entries, **over)) == verdict


def test_a_crash_where_the_crew_lived_names_who_survived():
    one = make_packet("crashed", crew=[CREW2[0]])
    assert template_verdict(one) == "Jeb survived, the rocket did not"
    bill = make_packet("crashed", crew=[CREW2[1]])
    assert template_verdict(bill) == "Bill survived, the rocket did not"            # never says Jeb for someone else
    both = make_packet("crashed")
    assert template_verdict(both) == "The crew survived, the rocket did not"
    assert "Jebediah Kerman and Bill Kerman survived the impact" in template_debrief(both)["text"]
    assert template_verdict(make_packet("crashed", crew=[], crew_now=None)) == "Rocket destroyed"


def test_crew_that_died_or_vanished_is_never_called_survivors():
    gone = make_packet("crashed", crew_now=0)
    assert gone["crew_status"] == "lost" and template_verdict(gone) == "Crew lost"
    part = make_packet("orbit", crew_now=1)
    assert part["crew_status"] == "partial" and template_verdict(part) == "Orbit reached, with losses"
    vanished = make_packet("vessel_lost")
    assert vanished["crew_status"] == "unknown"
    assert "crew status is unknown" in template_debrief(vanished)["text"]
    assert "survived" not in template_debrief(vanished)["text"]


def test_highlights_come_from_the_data():
    p = make_packet("orbit", entries=ENTRIES + [{"type": "tumble", "met": 100, "caption": "Tumble: spinning at 90 deg/s"}],
                    max_g=5.2)
    text = template_debrief(p)["text"]
    assert "tumble" in text and "5.2 g" in text
    assert "staged" not in text                                          # at most two highlights


# ---------------------------------------------------------------- the AI reply and its checks

def test_parse_reply_accepts_json_even_in_a_code_fence():
    assert parse_reply('```json\n{"verdict": "A", "text": "B"}\n```') == {"verdict": "A", "text": "B"}
    assert parse_reply("no json here") is None and parse_reply('{"verdict": 1, "text": "x"}') is None


def test_a_good_reply_passes_and_bad_ones_are_named():
    p = make_packet()
    ok, verdict, text, _ = check_reply(parse_reply(reply(p)), p)
    assert ok and verdict == "Orbit with no spare fuel" and text.startswith("Mock Rocket I")
    bad_number = good_text(p).replace("85.2", "91.7")
    assert "number that is not in the data" in check_reply(parse_reply(reply(p, bad_number)), p)[3]
    bad_name = good_text(p) + " Well done, Gus."
    assert "name that is not in the data" in check_reply(parse_reply(reply(p, bad_name)), p)[3]
    assert "too short" in check_reply(parse_reply(reply(p, "Nice flight, flight.")), p)[3]
    listy = good_text(p) + " Max Q was 24.5 kilopascals at 5.2 kilometers, top speed 2,310 meters per second."
    assert "too many numbers" in check_reply(parse_reply(reply(p, listy)), p)[3]
    assert "too long" in check_reply(parse_reply(reply(p, good_text(p) + " word" * 80)), p)[3]
    assert "verdict" in check_reply(parse_reply(reply(p, verdict="Reached 99 kilometers")), p)[3]
    assert "verdict" in check_reply(parse_reply(reply(p, verdict="one two three four five six seven eight nine")), p)[3]
    assert not check_reply(None, p)[0]


def test_the_ai_gets_only_the_packet_and_its_debrief_is_used(tmp_path):
    p = make_packet()
    service, client, ledger, _ = make_service([reply(p)], tmp_path)
    d = generate(service, "calm_flight_director", p)
    assert d["source"] == "ai" and d["verdict"] == "Orbit with no spare fuel" and d["model"] == "deepseek-flash"
    assert d["cost_usd"] > 0 and ledger.spent > 0 and len(client.calls) == 1
    system, user = (m["content"] for m in client.calls[0]["messages"])
    assert "Never invent a number" in system and "JSON" in system
    for fact in ("Mock Rocket I", "Jebediah Kerman", "Peak altitude: 85.2 km", "Max Q: 24.5 kPa at 5.2 km",
                 "Final orbit: 86.4 km by 84.1 km", "Fuel left: 12.0%", "Delta-v left: 450 m/s", "T+00:45 Max-Q"):
        assert fact in user
    assert client.calls[0]["max_completion_tokens" if "max_completion_tokens" in client.calls[0] else "max_tokens"] >= 400


def test_an_invented_number_gets_one_retry_then_the_plain_debrief(tmp_path):
    p = make_packet()
    wrong = reply(p, good_text(p).replace("85.2", "91.7"))
    service, client, _, _ = make_service([wrong, reply(p)], tmp_path)
    assert generate(service, "calm_flight_director", p)["source"] == "ai"
    assert len(client.calls) == 2 and "rejected" in client.calls[1]["messages"][-1]["content"]
    service, client, ledger, _ = make_service([wrong, wrong], tmp_path)
    d = generate(service, "calm_flight_director", p)
    assert d["source"] == "template" and "fact check" in d["note"] and len(client.calls) == 2
    assert d["cost_usd"] > 0                                              # both calls are billed and shown
    assert d["verdict"] == template_verdict(p) and d["text"] == template_debrief(p)["text"]


@pytest.mark.parametrize("llm,replies,expect", [
    ({"api_keys": {}}, [], "No AI key"),
    ({"spend_cap_usd": 0.0}, [], "spend cap"),
    ({}, [APITimeoutError()], "AI call failed"),
])
def test_no_ai_means_the_plain_debrief_built_from_the_numbers(tmp_path, llm, replies, expect):
    p = make_packet()
    service, client, _, _ = make_service(replies, tmp_path, **llm)
    d = generate(service, "calm_flight_director", p)
    assert d["source"] == "template" and expect in d["note"]
    assert d["text"] == template_debrief(p)["text"] and not client.replies
    assert generate(None, "calm_flight_director", p)["source"] == "template"


# ---------------------------------------------------------------- when a flight ends

def snap(t, **kw):
    base = dict(t=t, vessel_name="Test", situation="flying", body="Kerbin", mean_altitude=5000.0, speed=300.0,
                vertical_speed=200.0, g_force=2.0, dynamic_pressure=10000.0, atmosphere_density=0.5,
                apoapsis_altitude=20000.0, periapsis_altitude=-500000.0, atmosphere_depth=70000.0, throttle=1.0,
                current_stage=2, available_thrust=100000.0, liquid_fuel_pct=80.0, stage_fuels=[[2, 80.0]],
                angular_speed=0.02)
    base.update(kw)
    return Telemetry(**base)


class Rig:
    """A monitor and a manager fed like the app's 10 Hz loop."""

    def __init__(self, hold=60.0):
        self.mon = MissionMonitor()
        self.mgr = DebriefManager(hold)
        self.requests = []

    def feed(self, tel, ctx=None):
        added = self.mon.process(tel, ctx, allow_chatter=False)
        req = self.mgr.observe(tel, ctx, added, self.mon.epoch, lambda: self.mon.read(None, 0)[2])
        if req:
            self.requests.append(req)
        return req

    def touch_down(self, t, situation="landed", speed=3.0):
        """A gentle approach (so it does not read as a crash), then the ground."""
        for i in range(6):
            self.feed(snap(t + i * 0.1, speed=speed, vertical_speed=-speed, g_force=1.0, throttle=0.0))
        return self.feed(snap(t + 1, situation=situation, speed=0.0, vertical_speed=0.0, g_force=1.0, throttle=0.0))

    def launch(self, t=0.0, ctx=None):
        self.feed(snap(t, situation="pre_launch", mean_altitude=80.0, vertical_speed=0.0, speed=0.0, throttle=0.0), ctx)
        self.feed(snap(t + 1), ctx)
        for i in range(2, 8):
            self.feed(snap(t + i, mean_altitude=5000.0 + i * 500), ctx)
        return t + 8


def test_a_soft_landing_ends_the_flight_once():
    r = Rig()
    t = r.launch()
    r.touch_down(t)
    assert len(r.requests) == 1 and r.requests[0]["packet"]["outcome"] == "landed"
    assert r.requests[0]["packet"]["numbers"]["impact_speed_ms"] == 3
    assert r.mgr.view()[1]["status"] == "pending"
    for i in range(50):
        r.feed(snap(t + 1 + i * 0.1, situation="landed", speed=0.0, throttle=0.0))
    assert len(r.requests) == 1                                           # never twice for one flight


def test_a_splashdown_and_a_crash_have_their_own_outcome():
    r = Rig()
    t = r.launch()
    r.touch_down(t, "splashed", 5.0)
    assert r.requests[0]["packet"]["outcome"] == "splashed"
    r2 = Rig()
    t = r2.launch()
    for i in range(5):
        r2.feed(snap(t + i * 0.1, speed=80.0, g_force=3.0, vertical_speed=-80.0))
    r2.feed(snap(t + 1, situation="landed", speed=0.0, vertical_speed=0.0, g_force=1.0, throttle=0.0))
    assert not r2.requests                                                 # a moment's pause to see if the ship survives
    for i in range(60):
        r2.feed(snap(t + 2 + i * 0.1, situation="landed", speed=0.0, vertical_speed=0.0, g_force=1.0, throttle=0.0),
                mock_context(10.0))
    assert len(r2.requests) == 1
    p = r2.requests[0]["packet"]
    assert p["outcome"] == "crashed" and p["crew_status"] == "survived"     # still there, crew still counted


def crash_rig(ctx):
    r = Rig()
    t = r.launch(ctx=ctx)
    for i in range(5):
        r.feed(snap(t + i * 0.1, speed=80.0, g_force=3.0, vertical_speed=-80.0), ctx)
    r.feed(snap(t + 1, situation="landed", speed=0.0, vertical_speed=0.0, g_force=1.0, throttle=0.0), ctx)
    return r, t


def test_a_ship_that_vanishes_after_a_crash_never_gets_survivors():
    ctx = mock_context(10.0)
    r, t = crash_rig(ctx)
    for _ in range(60):
        r.feed(None, ctx)                                                  # the wreck is gone
    p = r.requests[0]["packet"]
    assert p["outcome"] == "crashed" and p["crew_status"] == "unknown"
    assert template_verdict(p) == "Rocket destroyed" and "survived" not in template_debrief(p)["text"]
    assert "crew status is unknown" in template_debrief(p)["text"]


def test_a_crew_count_that_drops_in_the_pause_after_a_crash_is_a_loss():
    ctx = mock_context(10.0)
    r, t = crash_rig(ctx)
    for i in range(60):
        r.feed(snap(t + 2 + i * 0.1, situation="landed", speed=0.0, g_force=1.0, throttle=0.0), dict(ctx, crew_count=0))
    p = r.requests[0]["packet"]
    assert p["crew_status"] == "lost" and template_verdict(p) == "Crew lost"


def test_end_flight_during_the_pause_after_a_crash_uses_the_crash():
    ctx = mock_context(10.0)
    r, t = crash_rig(ctx)
    req = r.mgr.end_now(lambda: r.mon.read(None, 0)[2])
    assert req["packet"]["outcome"] == "crashed" and req["packet"]["reason"] == "manual"


def test_losing_the_vessel_is_a_lost_vessel_and_the_crew_fate_is_unknown():
    r = Rig()
    ctx = mock_context(10.0)
    t = r.launch(ctx=ctx)
    for _ in range(25):
        r.feed(None, ctx)
    assert len(r.requests) == 1
    p = r.requests[0]["packet"]
    assert p["outcome"] == "vessel_lost" and p["crew_status"] == "unknown"


def test_everyone_lost_ends_the_flight_but_one_lost_does_not():
    ctx = mock_context(10.0)
    r = Rig()
    t = r.launch(ctx=ctx)
    r.feed(snap(t + 1), dict(ctx, crew_count=1))
    assert not r.requests                                                  # partial loss: the flight goes on
    r.feed(snap(t + 2), dict(ctx, crew_count=0))
    assert r.requests and r.requests[0]["packet"]["outcome"] == "crew_lost"
    assert r.requests[0]["packet"]["crew_status"] == "lost"
    eva = Rig()                                                            # a kerbal stepping out is not a loss
    t = eva.launch(ctx=ctx)
    eva.feed(snap(t + 1), dict(ctx, crew_count=1))
    eva.feed(snap(t + 2), dict(ctx, crew_count=0, vessel_type="eva"))
    assert not eva.requests


def orbit_snap(t, peri=100000.0, **kw):
    return snap(t, situation="orbiting", mean_altitude=100000.0, speed=2200.0, vertical_speed=0.0, throttle=0.0,
                apoapsis_altitude=105000.0, periapsis_altitude=peri, atmosphere_density=0.0, g_force=0.0, **kw)


def test_a_stable_orbit_ends_the_flight_after_the_hold_time_and_only_once():
    r = Rig(hold=60.0)
    t = r.launch()
    for i in range(10):                                                    # reach orbit; the detector announces it
        r.feed(orbit_snap(t + i))
    assert "orbit_achieved" in [e["type"] for e in r.mon.entries] and not r.requests
    for i in range(10, 58):
        r.feed(orbit_snap(t + i))
    assert not r.requests                                                  # not yet: 60 s have not passed
    for i in range(58, 200):
        r.feed(orbit_snap(t + i))
    assert len(r.requests) == 1
    p = r.requests[0]["packet"]
    assert p["outcome"] == "orbit" and p["numbers"]["orbit_periapsis_km"] == 100.0


def test_an_orbit_that_decays_does_not_end_the_flight():
    r = Rig(hold=60.0)
    t = r.launch()
    for i in range(10):
        r.feed(orbit_snap(t + i))
    for i in range(10, 400):                                               # periapsis dips into the air every 40 s
        r.feed(orbit_snap(t + i, peri=(100000.0 if i % 40 < 30 else 40000.0)))
    assert not r.requests


def test_joining_a_flight_already_in_orbit_does_not_trigger_a_debrief():
    r = Rig(hold=5.0)
    for i in range(100):
        r.feed(orbit_snap(float(i)))
    assert not r.requests


def test_the_end_flight_button():
    r = Rig()
    with pytest.raises(ValueError, match="no flight to debrief"):
        r.mgr.end_now(lambda: [])
    t = r.launch()
    req = r.mgr.end_now(lambda: r.mon.read(None, 0)[2])
    assert req["packet"]["outcome"] == "ended"
    with pytest.raises(ValueError, match="already has a debrief"):
        r.mgr.end_now(lambda: [])
    r.feed(snap(t + 1, situation="landed", speed=1.0, throttle=0.0))
    assert len(r.requests) == 0                                            # the landing does not make a second one


def test_pressing_end_in_orbit_keeps_the_orbit_in_the_debrief():
    r = Rig()
    t = r.launch()
    for i in range(10):
        r.feed(orbit_snap(t + i))
    req = r.mgr.end_now(lambda: r.mon.read(None, 0)[2])
    assert req["packet"]["outcome"] == "orbit" and "orbit_apoapsis_km" in req["packet"]["numbers"]


def test_a_new_launch_clears_the_card_and_allows_another_debrief():
    r = Rig()
    t = r.launch()
    r.touch_down(t)
    assert len(r.requests) == 1
    rev = r.mgr.view()[0]
    t2 = r.launch(t=0.0)                                                   # time goes back: a new flight
    assert r.mgr.view()[1] is None and r.mgr.view()[0] > rev
    r.touch_down(t2, speed=2.0)
    assert len(r.requests) == 2 and r.requests[1]["packet"]["numbers"]["impact_speed_ms"] == 2


# ---------------------------------------------------------------- saved flights

def record_for(p, debrief=None):
    return {"packet": p, "debrief": debrief or {**template_debrief(p), "source": "template", "model": "",
                                                "cost_usd": 0.0, "note": ""},
            "log": [{"id": 1, "type": "liftoff", "met": 0.0, "caption": "Liftoff", "callout": None},
                    {"id": 2, "type": "max_q", "met": 45.2, "caption": "Max-Q: 24.5 kPa at 5.2 km",
                     "callout": {"status": "ok", "text": "Max-Q, looking good | steady."}}]}


def test_each_flight_is_saved_as_a_dated_json_and_markdown_pair(tmp_path):
    store = MissionStore(tmp_path / "missions")
    assert store.list() == []                                              # no folder yet is fine
    p = make_packet()
    fid = store.save(record_for(p))
    assert fid.count("_") >= 2 and fid[:4].isdigit() and fid.endswith("Mock-Rocket-I")
    assert (tmp_path / "missions" / f"{fid}.json").exists() and (tmp_path / "missions" / f"{fid}.md").exists()
    rec = store.get(fid)
    assert rec["id"] == fid and rec["packet"]["numbers"]["max_altitude_km"] == 85.2 and len(rec["log"]) == 2
    md = (tmp_path / "missions" / f"{fid}.md").read_text(encoding="utf-8")
    assert "# Mock Rocket I: Textbook ascent" in md and "| Peak altitude | 85.2 km |" in md
    assert "T+00:45" in md and "Max-Q, looking good / steady." in md      # the timeline, with the pipe made safe
    second = store.save(record_for(p))
    assert second != fid                                                   # two flights in one second never collide
    listing = store.list()
    assert [f["id"] for f in listing] == sorted([fid, second], reverse=True)
    assert listing[0]["verdict"] == "Textbook ascent" and listing[0]["vessel"] == "Mock Rocket I"


def test_bad_ids_and_damaged_files_are_handled(tmp_path):
    store = MissionStore(tmp_path)
    fid = store.save(record_for(make_packet()))
    (tmp_path / "2020-01-01_000000_broken.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "2020-01-01_000001_empty.json").write_text("{}", encoding="utf-8")
    assert [f["id"] for f in store.list()] == [fid]
    for bad in ("../secrets", "..\\x", "a/b", "", "nope", "2020-01-01_000000_broken"):
        assert store.get(bad) is None


# ---------------------------------------------------------------- the runner, and a mock launch that ends with a debrief

def test_the_runner_saves_shows_and_speaks_the_debrief(tmp_path):
    rig = Rig()
    t = rig.launch()
    rig.touch_down(t)
    spoken = []
    store = MissionStore(tmp_path)
    p = rig.requests[0]["packet"]
    service, _, _, _ = make_service([reply(p, good_text(make_packet()))], tmp_path / "x")
    runner = DebriefRunner(rig.mgr, None, store, lambda: "calm_flight_director",
                           lambda: rig.mon.read(None, 0), spoken.append)
    view = runner.run(rig.requests[0])
    assert view["status"] == "ready" and rig.mgr.view()[1] == view and view["id"]
    assert spoken == [spoken_debrief(view["debrief"])] and spoken[0].startswith(view["debrief"]["verdict"] + ". ")
    saved = store.get(view["id"])
    assert saved["debrief"] == view["debrief"] and [e["type"] for e in saved["log"]][0] == "liftoff"
    assert 20 <= view["seconds"] <= 40


def test_a_debrief_that_finishes_after_a_new_launch_is_not_shown_or_spoken(tmp_path):
    rig = Rig()
    t = rig.launch()
    rig.touch_down(t)
    req = rig.requests[0]
    rig.launch(t=0.0)                                                      # new flight before the debrief is ready
    spoken = []
    runner = DebriefRunner(rig.mgr, None, MissionStore(tmp_path), lambda: "calm_flight_director",
                           lambda: rig.mon.read(None, 0), spoken.append)
    runner.run(req)
    assert spoken == [] and rig.mgr.view()[1] is None
    assert len(MissionStore(tmp_path).list()) == 1                         # it is still saved for later


@pytest.mark.parametrize("scenario,outcome,words", [("launch", "orbit", "orbit"), ("crash", "crashed", "crashed")])
def test_a_mock_flight_runs_to_the_end_and_gives_one_debrief(tmp_path, scenario, outcome, words):
    samples = load_fixture(scenario)
    rig = Rig(hold=60.0)
    t = samples[0].t
    end = samples[-1].t + (90.0 if scenario == "launch" else 8.0)            # the app keeps feeding the last snapshot
    while t <= end:
        rig.feed(interpolate(samples, t), mock_context(t, scenario))
        t += 0.1
    assert len(rig.requests) == 1
    req = rig.requests[0]
    p = req["packet"]
    assert p["outcome"] == outcome and p["vessel"] == "Mock Rocket I" and p["crew_status"] == "survived"
    runner = DebriefRunner(rig.mgr, None, MissionStore(tmp_path), lambda: "calm_flight_director",
                           lambda: rig.mon.read(None, 0))
    view = runner.run(req)
    deb = view["debrief"]
    assert deb["source"] == "template" and words in deb["text"]
    assert "Jebediah Kerman and Bill Kerman" in deb["text"]
    if scenario == "launch":
        assert deb["verdict"] in ("Textbook ascent", "Orbit achieved") and "stable orbit" in deb["text"]
        assert "24.5 kilopascals" in deb["text"]
    else:
        assert deb["verdict"] == "The crew survived, the rocket did not"
        assert "meters per second" in deb["text"]
    assert len(MissionStore(tmp_path).list()) == 1
    ok, _, why = validate_line(deb["text"], packet_caption(p), p["numbers"], None, known_names_text(p), max_words=MAX_WORDS)
    assert ok, why

