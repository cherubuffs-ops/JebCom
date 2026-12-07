"""Variety and realism on the AI side: the briefing in the prompt, memory of recent lines, a different angle
each call, names and facts the AI may not invent, and when chatter is spoken."""
import asyncio
import random

import pytest

from jebcom.callouts import (CalloutResult, CalloutRunner, Transcript, build_messages, pick_nudge, spoken_text,
                             unknown_names, validate_line)
from jebcom.context import mock_context
from jebcom.events import MissionMonitor
from jebcom.telemetry import interpolate, load_fixture
from test_callouts import EVENT, KEY, make_service  # noqa: E402  (shared fakes)

CTX = mock_context(5.0)
CHATTER = {"type": "chatter", "caption": "Crew: Jebediah Kerman (pilot, 3 stars, veteran, badass, fearless)",
           "numbers": {"angle": "crew", "crew": [{"name": "Jebediah Kerman", "role": "Pilot", "stars": 3}]}}


# ---------------------------------------------------------------- the prompt

def test_the_prompt_carries_the_briefing_recent_events_recent_lines_and_a_style_angle():
    msgs = build_messages("calm_flight_director", EVENT, CTX, recent=("Nice and steady, flight.",),
                          history=("Liftoff", "Staging: stage 2 to 1 at 13.5 km"), nudge="Add one dry joke. Use one short sentence.")
    system, user = msgs[0]["content"], msgs[1]["content"]
    assert "never reuse a recent line" in system and "Never invent a number, a crew member" in system
    assert "Mission briefing (real facts):" in user and "Jebediah Kerman (pilot, 3 stars" in user
    assert "Mock Rocket I, 38.2 t, 31.4 m long" in user
    assert "Earlier in this flight: Liftoff | Staging: stage 2 to 1 at 13.5 km" in user
    assert "Recent radio lines (do not repeat or closely paraphrase these):\n- Nice and steady, flight." in user
    assert "Style for this line: Add one dry joke. Use one short sentence." in user
    bare = build_messages("calm_flight_director", EVENT)[1]["content"]
    assert "briefing" not in bare and "Recent radio lines" not in bare and "Style for" not in bare   # nothing known: nothing added


def test_a_chatter_event_is_framed_as_a_casual_remark_not_news():
    user = build_messages("calm_flight_director", CHATTER, CTX)[1]["content"]
    assert "Event: chatter (a casual remark in a quiet moment, not an alert" in user and "Topic: crew" in user


def test_the_style_angle_varies_and_only_offers_what_the_data_supports():
    rng = random.Random(1)
    seen = {pick_nudge(rng, EVENT, CTX) for _ in range(60)}
    assert len(seen) > 8
    assert all(n.endswith(("one short sentence.", "two sentences.")) for n in seen)
    assert any("crew member" in n for n in seen) and any("size or weight" in n for n in seen)
    bare = {pick_nudge(random.Random(i), EVENT, None) for i in range(40)}
    assert not any(("crew member" in n or "size or weight" in n or "target" in n) for n in bare)
    assert "earlier flights" in " ".join(pick_nudge(random.Random(i), EVENT, CTX) for i in range(200))
    topical = pick_nudge(random.Random(2), CHATTER, CTX)
    assert "crew member" in topical                               # chatter about the crew gets the crew angle
    assert "briefing's crew history" in pick_nudge(random.Random(2), dict(CHATTER, numbers={"angle": "history"}), CTX)


# ---------------------------------------------------------------- the service remembers what it said

def test_each_new_call_sees_the_lines_already_spoken_and_failures_are_not_remembered():
    service, client, _, _ = make_service(["Max-Q at 24.5 kPa, steady.", "Max-Q at 31 kPa.", "Looking good at 24.5 kPa."])
    service.call(EVENT, "calm_flight_director", CTX)
    assert "Recent radio lines" not in client.calls[0]["messages"][1]["content"]
    service.call(EVENT, "calm_flight_director", CTX)               # an invented number: discarded
    assert "- Max-Q at 24.5 kPa, steady." in client.calls[1]["messages"][1]["content"]
    service.call(EVENT, "calm_flight_director", CTX)
    third = client.calls[2]["messages"][1]["content"]
    assert "- Max-Q at 24.5 kPa, steady." in third and "Max-Q at 31 kPa" not in third


def test_only_the_last_few_lines_are_remembered():
    service, client, _, _ = make_service([f"Max-Q at 24.5 kPa, number {i}." for i in range(10)])
    service.rng = random.Random(1)
    # "number N" would be an invented number, so use captions that allow them
    event = dict(EVENT, numbers=dict(EVENT["numbers"], **{f"n{i}": i for i in range(10)}))
    for _ in range(9):
        service.call(event, "calm_flight_director", CTX)
    last = client.calls[-1]["messages"][1]["content"]
    assert last.count("\n- Max-Q at 24.5 kPa, number") == 6        # six remembered, not nine
    assert "number 0." not in last and "number 7." in last


def test_the_briefing_and_the_style_angle_actually_reach_the_provider():
    service, client, _, _ = make_service(["Max-Q at 24.5 kPa, Jeb. Steady."])
    service.call(EVENT, "calm_flight_director", CTX, history=("Liftoff",))
    user = client.calls[0]["messages"][1]["content"]
    assert "Jebediah Kerman" in user and "Earlier in this flight: Liftoff" in user and "Style for this line:" in user


# ---------------------------------------------------------------- facts the AI may and may not use

def test_numbers_from_the_briefing_are_allowed_in_the_reply():
    assert validate_line("Thirty eight tons on the pad, flight.", "Liftoff", {"vessel": "x"}, [(38.2, True)], "")[0]
    facts = [(38.2, True), (31.4, True), (3.0, False)]
    assert validate_line("A 38.2 ton stack, 31 meters tall.", "Liftoff", {}, facts, "")[0]
    assert validate_line("That is 38,200 kilograms of rocket.", "Liftoff", {}, facts, "")[0]    # tons <-> kilograms
    ok, _, why = validate_line("A 52 ton stack.", "Liftoff", {}, facts, "")
    assert not ok and "52" in why


def test_a_number_must_match_data_of_the_same_kind_so_a_bigger_briefing_does_not_loosen_the_check():
    # The briefing says the ship is 31.4 m long. That must not excuse "31 kPa".
    brief_facts = mock_context(5.0)
    from jebcom.callouts import _flatten
    facts = _flatten(brief_facts)
    ok, _, why = validate_line("Max-Q at 31 kPa, flight.", EVENT["caption"], EVENT["numbers"], facts, "")
    assert not ok and "31" in why
    assert validate_line("A 31 meter stack, flight.", EVENT["caption"], EVENT["numbers"], facts, "")[0]    # a real length
    assert validate_line("Max-Q at 24.5 kPa, flight.", EVENT["caption"], EVENT["numbers"], facts, "")[0]
    # the same for spelled-out numbers, percent, and speed
    assert not validate_line("Max-Q at thirty one kilopascals.", EVENT["caption"], EVENT["numbers"], facts, "")[0]
    assert not validate_line("Eighty percent of the fuel is left.", "Low fuel: 9.8%", {"fuel_pct": 9.8}, facts, "")[0]
    assert validate_line("About ten percent of the fuel is left.", "Low fuel: 9.8%", {"fuel_pct": 9.8}, facts, "")[0]
    assert not validate_line("Doing 38 meters per second.", EVENT["caption"], EVENT["numbers"], facts, "")[0]
    assert validate_line("Doing 312 meters per second.", EVENT["caption"], EVENT["numbers"], facts, "")[0]
    assert validate_line("Doing 312 m/s.", EVENT["caption"], EVENT["numbers"], facts, "")[0]
    assert validate_line("Thirty eight tons.", "Liftoff", {}, facts, "")[0]
    assert not validate_line("Thirty eight kilopascals.", "Liftoff", {}, facts, "")[0]


def test_unit_kinds():
    from jebcom.callouts import unit_kind
    assert unit_kind(" kPa at") == "pressure" and unit_kind(" kilopascals.") == "pressure"
    assert unit_kind(" km,") == "distance" and unit_kind(" meters tall") == "distance"
    assert unit_kind(" m/s") == "speed" and unit_kind(" meters per second") == "speed"
    assert unit_kind(" kilometers per second") == "speed"
    assert unit_kind("%") == "percent" and unit_kind(" percent") == "percent"
    assert unit_kind(" tons") == "mass" and unit_kind(" t of rocket") == "mass"
    assert unit_kind(" stages") is None and unit_kind("") is None and unit_kind(", flight") is None


KNOWN = "Crew (2 of 3 seats): Jebediah Kerman (pilot, 3 stars, veteran, badass, fearless); Bill Kerman (engineer)"


def test_a_crew_member_who_is_not_aboard_is_rejected_and_nicknames_are_fine():
    assert validate_line("Good luck up there, Jeb.", "Liftoff", {}, [], KNOWN)[0]
    assert validate_line("Bill, keep an eye on the engines.", "Liftoff", {}, [], KNOWN)[0]
    assert validate_line("Nice work, Jebediah Kerman.", "Liftoff", {}, [], KNOWN)[0]
    assert validate_line("Jeb's flying this one. Looking good.", "Liftoff", {}, [], KNOWN)[0]       # possessive
    ok, _, why = validate_line("Nice flying, Gus.", "Liftoff", {}, [], KNOWN)
    assert not ok and "Gus" in why
    # The first word of a sentence is always capitalised, so it is not checked; a name in the middle is.
    assert validate_line("Valentina says hello.", "Liftoff", {}, [], KNOWN)[0]
    ok, _, why = validate_line("Tell Valentina we said hello.", "Liftoff", {}, [], KNOWN)
    assert not ok and "Valentina" in why


def test_places_and_other_mission_facts_must_be_in_the_data_too():
    assert validate_line("Welcome to Kerbin orbit, flight.", "Orbit achieved: 86.0 km x 80.0 km", {}, [], "")[0]
    ok, _, why = validate_line("Next stop, the Mun.", "Orbit achieved: 86.0 km x 80.0 km", {}, [], "")
    assert not ok and "Mun" in why
    assert validate_line("Next stop, the Mun.", "Target set: Mun", {"target": "Mun"}, [], "")[0]
    assert validate_line("Roger that, Houston. Godspeed, Flight.", "Liftoff", {}, [], "")[0]       # ordinary radio talk
    assert validate_line("Max-Q passed, MECO soon.", "Liftoff", {}, [], "")[0]


def test_unknown_names_skips_sentence_starts_short_words_and_the_first_word():
    assert unknown_names("Houston, Flight. Roger. Copy that.", "") == []
    assert unknown_names("We see Kerbin below.", "") == []
    assert unknown_names("Good job, Gus and Walt.", "") == ["Gus", "Walt"]
    assert unknown_names("OK, I think we are fine.", "") == []


# ---------------------------------------------------------------- when chatter is spoken

def test_chatter_is_spoken_only_when_the_ai_wrote_a_good_line():
    cap = "Crew: Jebediah Kerman (pilot, 3 stars)"
    assert spoken_text(cap, CalloutResult("ok", text="Jeb is calm as ever."), "chatter") == "Jeb is calm as ever."
    for status in ("discarded", "error", "no_key", "offline", "cap", "unpriced"):
        assert spoken_text(cap, CalloutResult(status), "chatter") is None              # never read the dry caption
        assert spoken_text(cap, CalloutResult(status), "liftoff") == cap               # real events still fall back


# ---------------------------------------------------------------- the runner hands the briefing to the AI

def entry_for(mon):
    return mon.read(None, 0)[2][0]


def run_for(runner, seconds=0.3):
    async def go():
        task = asyncio.create_task(runner.run())
        await asyncio.sleep(seconds)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    asyncio.run(go())


def test_runner_gives_the_ai_the_briefing_and_what_just_happened(tmp_path):
    mon = MissionMonitor()
    samples = load_fixture("launch")
    for t in (0.0, 6.5):
        mon.process(interpolate(samples, t), mock_context(t))
    service, client, _, _ = make_service(["Liftoff, Jeb. Looking good."])
    spoken = []
    runner = CalloutRunner(mon, service, Transcript(tmp_path), lambda: "calm_flight_director", on_final=spoken.append)
    entry = entry_for(mon)
    runner.submit(entry, mon.epoch, mock_context(6.5), ("On the pad: Mock Rocket I, 38.2 t, 31 m tall, 2 crew",))
    run_for(runner)
    user = client.calls[0]["messages"][1]["content"]
    assert "Jebediah Kerman" in user and "Earlier in this flight: On the pad: Mock Rocket I" in user
    assert spoken == ["Liftoff, Jeb. Looking good."]


def test_a_failed_chatter_line_is_silent_but_a_failed_real_event_is_read_out(tmp_path):
    for etype, expected in (("chatter", []), ("staging", ["Staging: stage 2 to 1 at 13.5 km"])):
        mon = MissionMonitor()
        service, client, _, _ = make_service(["Staging at 99 percent, flight."])           # an invented number
        spoken = []
        runner = CalloutRunner(mon, service, Transcript(tmp_path), lambda: "calm_flight_director", on_final=spoken.append)
        mon.entries.append({"id": 1, "type": etype, "ts": 1.0, "met": 1.0, "caption": "Staging: stage 2 to 1 at 13.5 km",
                            "numbers": {"from_stage": 2, "to_stage": 1}, "rev": 1, "callout": None})
        runner.submit(dict(mon.entries[0]), mon.epoch, CTX)
        run_for(runner)
        assert spoken == expected, etype
        assert mon.entries[0]["callout"]["status"] == "discarded"
