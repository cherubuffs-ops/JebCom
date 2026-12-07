"""The mission briefing: read-only kRPC reads (with fake objects shaped like the 0.8.0 API), the mock's
scripted briefing, and the text handed to the AI."""
from types import SimpleNamespace

import pytest

from jebcom.context import (CrewInfo, MissionContext, box_size, briefing_lines, crew_line, log_summary,
                            mock_context, read_context)


# ---------------------------------------------------------------- fakes (names follow the documented API)

def crew_member(name="Jebediah Kerman", trait="Pilot", stars=3, courage=0.9, stupidity=0.4, badass=True,
                veteran=True, log=(("Orbit", "Kerbin"), ("Land", "Mun"))):
    return SimpleNamespace(
        name=name, trait=trait, gender=SimpleNamespace(name="male"), experience_level=stars, courage=courage,
        stupidity=stupidity, badass=badass, veteran=veteran,
        career_log=[SimpleNamespace(flight=i, type=k, target=t) for i, (k, t) in enumerate(log)])


class FakeResources:
    names = ["LiquidFuel", "ElectricCharge"]

    def amount(self, n):
        return 30.0

    def max(self, n):
        return 120.0


def fake_vessel(**over):
    body = SimpleNamespace(name="Kerbin", surface_gravity=9.81, has_atmosphere=True, atmosphere_depth=70000.0,
                           equatorial_radius=600000.0, satellites=[1, 2])
    v = SimpleNamespace(
        name="Test Rocket", type=SimpleNamespace(name="ship"), mass=38200.0, dry_mass=9600.0,
        bounding_box=lambda frame: ((-1.2, -15.0, -1.3), (1.3, 16.4, 1.1)), reference_frame="vessel-frame",
        parts=SimpleNamespace(all=list(range(14)), engines=[1, 2, 3]), stages=[1, 2, 3],
        crew_capacity=3, crew_count=2, crew=[crew_member(), crew_member("Bill Kerman", "Engineer", 1, 0.25, 0.8, False, False, ())],
        launch_site=SimpleNamespace(name="LaunchPad"), biome="Shores", met=12.5, max_thrust=570000.0,
        resources=FakeResources(), delta_v_ready=True, delta_v=3300.0)
    for k, val in over.items():
        setattr(v, k, val)
    return v, body


def fake_conn(target_body=None, target_vessel=None):
    return SimpleNamespace(space_center=SimpleNamespace(
        game_mode=SimpleNamespace(name="career"), target_body=target_body, target_vessel=target_vessel))


# ---------------------------------------------------------------- reading

def test_a_full_briefing_is_read_from_the_documented_fields():
    v, body = fake_vessel()
    ctx = read_context(fake_conn(), v, body)
    assert ctx.vessel_name == "Test Rocket" and ctx.vessel_type == "ship"
    assert ctx.mass_t == 38.2 and ctx.dry_mass_t == 9.6
    assert (ctx.length_m, ctx.width_m) == (31.4, 2.5)               # longest side, then the wider of the others
    assert (ctx.parts, ctx.engines, ctx.stages) == (14, 3, 3)
    assert ctx.crew_count == 2 and ctx.crew_capacity == 3 and len(ctx.crew) == 2
    jeb = ctx.crew[0]
    assert (jeb.name, jeb.role, jeb.stars, jeb.badass, jeb.veteran, jeb.gender) == ("Jebediah Kerman", "Pilot", 3, True, True, "male")
    assert jeb.log == [["Orbit", "Kerbin"], ["Land", "Mun"]] and jeb.first_name == "Jebediah"
    assert ctx.launch_site == "LaunchPad" and ctx.biome == "Shores" and ctx.game_mode == "career"
    assert (ctx.body, ctx.gravity, ctx.has_atmosphere, ctx.atmosphere_km, ctx.radius_km, ctx.moons) == ("Kerbin", 9.81, True, 70.0, 600.0, 2)
    assert ctx.electric_pct == 25.0 and ctx.delta_v == 3300 and ctx.met_s == 12.5
    assert ctx.twr == pytest.approx(570000 / (38200 * 9.81), abs=0.01)
    assert ctx.target_kind == "" and ctx.target_name == ""


def test_targets_are_read_not_set():
    v, body = fake_vessel()
    mun = SimpleNamespace(name="Mun")
    ctx = read_context(fake_conn(target_body=mun), v, body)
    assert (ctx.target_kind, ctx.target_name) == ("body", "Mun")
    ctx = read_context(fake_conn(target_vessel=SimpleNamespace(name="Station Alpha")), v, body)
    assert (ctx.target_kind, ctx.target_name) == ("vessel", "Station Alpha")
    conn = fake_conn()
    read_context(conn, v, body)
    # only plain reads happened: the fake service has no way to receive a write, and nothing was added to it
    assert set(vars(conn.space_center)) == {"game_mode", "target_body", "target_vessel"}


def test_one_failing_field_costs_only_that_field():
    def boom(*a, **k):
        raise RuntimeError("not available")

    v, body = fake_vessel(bounding_box=boom, biome=None)
    v.parts = SimpleNamespace(all=boom, engines=[1])       # len(boom) raises, so the part count is lost
    ctx = read_context(fake_conn(), v, body)
    assert ctx.length_m is None and ctx.parts is None and ctx.engines == 1
    assert ctx.vessel_name == "Test Rocket" and ctx.mass_t == 38.2
    assert len(ctx.crew) == 2 and ctx.body == "Kerbin"


def test_a_crew_member_with_a_failing_field_still_appears():
    class Odd:
        name = "Val Kerman"
        trait = "Scientist"
        experience_level = 2

        @property
        def courage(self):
            raise RuntimeError("no")
    v, body = fake_vessel(crew=[Odd()], crew_count=1)
    ctx = read_context(fake_conn(), v, body)
    assert [c.name for c in ctx.crew] == ["Val Kerman"] and ctx.crew[0].stars == 2 and ctx.crew[0].courage == 0.5


def test_unmanned_craft_and_missing_things_are_fine():
    v, body = fake_vessel(crew=[], crew_count=0, crew_capacity=0, launch_site=None, resources=SimpleNamespace(names=["LiquidFuel"]))
    ctx = read_context(fake_conn(), v, body)
    assert ctx.crew == [] and ctx.crew_count == 0 and ctx.launch_site == "" and ctx.electric_pct is None
    assert read_context(fake_conn(), v, None).body == ""                # no body known: still no crash


def test_delta_v_is_only_read_when_the_game_says_it_is_current():
    v, body = fake_vessel(delta_v_ready=False)
    ctx = read_context(fake_conn(), v, body)
    assert ctx.delta_v is None                                           # not ready: not read (the call could block)
    v3, _ = fake_vessel(delta_v_ready=True, delta_v=812.4)
    assert read_context(fake_conn(), v3, body).delta_v == 812


def test_box_size_handles_tuples_and_objects():
    assert box_size(((0, 0, 0), (2, 30, 3))) == (30.0, 3.0)
    assert box_size(SimpleNamespace(min=(0, 0, 0), max=(5, 1, 2))) == (5.0, 2.0)


def test_crew_quirks_come_from_courage_and_stupidity():
    assert CrewInfo("A", courage=0.9, stupidity=0.1).quirks == ["fearless", "sharp"]
    assert CrewInfo("A", courage=0.1, stupidity=0.9).quirks == ["cautious", "scatterbrained"]
    assert CrewInfo("A", courage=0.5, stupidity=0.5).quirks == []


# ---------------------------------------------------------------- mock briefing and the text for the AI

def test_mock_briefing_scripts_a_target_and_draining_power():
    early, late = mock_context(10.0), mock_context(300.0)
    assert early["vessel_name"] == "Mock Rocket I" and len(early["crew"]) == 2 and early["target_name"] == ""
    assert late["target_name"] == "Mun" and late["target_kind"] == "body"
    assert early["electric_pct"] == 100.0 and 15 < mock_context(390.0)["electric_pct"] < 20
    assert mock_context(50.0, "crash")["electric_pct"] == 100.0 and mock_context(300.0, "crash")["target_name"] == ""


def test_briefing_lines_only_mention_what_is_known():
    lines = briefing_lines(mock_context(5.0), ("Liftoff", "Staging: stage 2 to 1 at 13.5 km"))
    text = "\n".join(lines)
    assert "Vehicle: Mock Rocket I, 38.2 t, 31.4 m long, 2.5 m wide, 3 stages, 14 parts, launched from LaunchPad" in text
    assert "Crew (2 of 3 seats): Jebediah Kerman (pilot, 3 stars, veteran, badass, fearless)" in text
    assert "Bill Kerman (engineer, 1 star, cautious, scatterbrained)" in text
    assert "Crew history: Jebediah Kerman: Orbit Kerbin, Land Mun" in text
    assert "Location: Kerbin, surface gravity 9.81 m/s2, atmosphere 70 km deep, biome Shores" in text
    assert "Earlier in this flight: Liftoff | Staging: stage 2 to 1 at 13.5 km" in text
    assert "Target" not in text
    assert "Target: Mun (body)" in "\n".join(briefing_lines(mock_context(300.0)))
    assert briefing_lines(None) == [] and briefing_lines({}) == []
    unmanned = briefing_lines({"vessel_name": "Probe", "crew": []})
    assert "Crew: none aboard (unmanned)" in unmanned


def test_the_telemetry_source_serves_the_briefing_in_mock_mode():
    from jebcom.telemetry import TelemetrySource
    src = TelemetrySource(mock_mode=True, address="127.0.0.1", port=50000, scenario="launch", speed=1.0)
    ctx = src.context()
    assert ctx["vessel_name"] == "Mock Rocket I" and [c["name"] for c in ctx["crew"]] == ["Jebediah Kerman", "Bill Kerman"]
    src.set_scenario("crash")
    assert src.context()["electric_pct"] == 100.0


def test_log_summary_counts_repeats():
    assert log_summary({"log": [["Orbit", "Kerbin"], ["Orbit", "Kerbin"], ["Land", "Mun"]]}) == "Orbit Kerbin x2, Land Mun"
    assert crew_line({"name": "X", "role": "Pilot", "stars": 1, "quirks": []}) == "X (pilot, 1 star)"
