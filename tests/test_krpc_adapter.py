"""Tests for the kRPC adapter helpers using fake kRPC objects (no KSP needed).

The fakes follow the documented kRPC 0.8.0 behaviour that caused live-test bugs:
  * vessel.flight() with no frame uses the vessel's own surface frame, so speeds read 0.
  * SolidFuel is a separate resource from LiquidFuel.
  * Vessel.decouple_stages items have .number and .resources(cumulative=False).
"""
from types import SimpleNamespace

import pytest

from jebcom.telemetry import (
    FuelStreams,
    build_core_streams,
    build_fuel_streams,
    ksp_stage_number,
    percent,
    read_telemetry,
)

SURFACE_FRAME = "vessel-surface-frame"   # moves with the vessel
BODY_FRAME = "kerbin-body-frame"         # fixed to the planet
KERBIN_RADIUS = 600000.0


class FakeStream:
    def __init__(self, fn, args):
        self.fn, self.args, self.rate, self.removed = fn, args, None, False

    def __call__(self):
        return self.fn(*self.args)

    def remove(self):
        self.removed = True


class FakeConn:
    def __init__(self):
        self.space_center = SimpleNamespace(ut=1234.5)

    def add_stream(self, fn, *args):
        return FakeStream(fn, args)


class FakeFlight:
    def __init__(self, frame):
        self.frame = frame
        self.mean_altitude = 8800.0
        self.surface_altitude = 8700.0
        self.g_force = 3.0
        self.dynamic_pressure = 49500.0
        self.atmosphere_density = 0.25
        self.pitch, self.heading, self.roll = 60.0, 90.0, 0.0

    # Documented: in the vessel's own surface frame these are all zero.
    @property
    def speed(self):
        return 0.0 if self.frame == SURFACE_FRAME else 412.0

    @property
    def horizontal_speed(self):
        return 0.0 if self.frame == SURFACE_FRAME else 250.0

    @property
    def vertical_speed(self):
        return 0.0 if self.frame == SURFACE_FRAME else 327.0


class FakeResources:
    def __init__(self, amounts, maxes):
        self._a, self._m = amounts, maxes
        self.names = list(maxes)

    def amount(self, name):
        return self._a.get(name, 0.0)

    def max(self, name):
        return self._m.get(name, 0.0)


class FakeStage:
    def __init__(self, number, resources):
        self.number = number
        self._res = resources

    def resources(self, cumulative=True):
        assert cumulative is False, "per-stage fuel must use cumulative=False"
        return self._res


class FakeVessel:
    def __init__(self, raw_stage=5):
        self.flights = []
        self.name = "Test Rocket"
        self.situation = SimpleNamespace(name="FLYING")
        self.available_thrust = 100000.0
        body = SimpleNamespace(reference_frame=BODY_FRAME, name="Kerbin", atmosphere_depth=70000.0,
                               equatorial_radius=KERBIN_RADIUS)
        self.body = body
        # The root part (command pod) sits 11.4 m above the center of mass: 8800 m -> 8811.4 m.
        self.parts = SimpleNamespace(root=SimpleNamespace(
            position=lambda frame: (0.0, 0.0, KERBIN_RADIUS + 8811.4)))
        self.angular_velocity = lambda frame: (0.3, 0.4, 0.0)   # documented: vector in rad/s
        self.orbit = SimpleNamespace(apoapsis_altitude=25000.0, periapsis_altitude=-560000.0, body=body)
        self.control = SimpleNamespace(throttle=1.0, current_stage=raw_stage)
        # Stage 5: solid boosters (80% left). Stage 4: a decoupler with no fuel.
        # Stage 2: liquid fuel, full. Stage -1: the payload, no fuel.
        self.decouple_stages = [
            FakeStage(-1, FakeResources({}, {})),
            FakeStage(2, FakeResources({"LiquidFuel": 360.0, "Oxidizer": 440.0},
                                       {"LiquidFuel": 360.0, "Oxidizer": 440.0})),
            FakeStage(4, FakeResources({}, {})),
            FakeStage(5, FakeResources({"SolidFuel": 80.0}, {"SolidFuel": 100.0})),
        ]
        self.resources = FakeResources(
            {"LiquidFuel": 360.0, "SolidFuel": 80.0, "Oxidizer": 440.0, "ElectricCharge": 50.0},
            {"LiquidFuel": 360.0, "SolidFuel": 100.0, "Oxidizer": 440.0, "ElectricCharge": 100.0},
        )

    def flight(self, reference_frame=None):
        f = FakeFlight(reference_frame if reference_frame is not None else SURFACE_FRAME)
        self.flights.append(f)
        return f


def _telemetry(raw_stage=5):
    conn, vessel = FakeConn(), FakeVessel(raw_stage)
    core = build_core_streams(conn, vessel, vessel.orbit.body, 10)
    fuel = build_fuel_streams(conn, vessel, vessel.body, raw_stage, 10)
    return vessel, core, fuel, read_telemetry(core, fuel, "Kerbin", 70000.0)


def test_speeds_use_the_body_frame_not_the_vessel_frame():
    vessel, core, fuel, tel = _telemetry()
    # The bug: speeds read 0.0 because they came from the vessel's own frame.
    assert tel.speed == pytest.approx(412.0)
    assert tel.horizontal_speed == pytest.approx(250.0)
    assert tel.vertical_speed == pytest.approx(327.0)
    # A flight object was made for the body frame, and the default one is still used for the rest.
    frames = [f.frame for f in vessel.flights]
    assert BODY_FRAME in frames and SURFACE_FRAME in frames
    assert tel.g_force == pytest.approx(3.0)


def test_angular_speed_is_the_magnitude_of_angular_velocity():
    _, _, _, tel = _telemetry()
    assert tel.angular_speed == pytest.approx(0.5)   # sqrt(0.3^2 + 0.4^2)


def test_a_failing_angular_velocity_stream_does_not_break_the_rest_of_telemetry():
    # Seen live: the server threw NullReferenceException for Vessel.AngularVelocity.
    conn, vessel = FakeConn(), FakeVessel()

    def boom(frame):
        raise RuntimeError("NullReferenceException")

    vessel.angular_velocity = boom
    core = build_core_streams(conn, vessel, vessel.orbit.body, 10)
    fuel = build_fuel_streams(conn, vessel, vessel.body, 5, 10)
    tel = read_telemetry(core, fuel, "Kerbin", 70000.0)
    assert tel.angular_speed == 0.0
    assert tel.speed == pytest.approx(412.0) and tel.mean_altitude == pytest.approx(8811.4, abs=0.01)


def test_stage_number_matches_what_ksp_displays():
    assert ksp_stage_number(6) == 5     # pad: kRPC said 6, KSP showed 5
    assert ksp_stage_number(5) == 4
    assert ksp_stage_number(1) == 0
    assert ksp_stage_number(0) == 0     # never negative
    _, _, _, tel = _telemetry(raw_stage=6)
    assert tel.current_stage == 5


def test_stage_fuel_includes_solid_fuel_and_skips_fuelless_stages():
    _, _, fuel, tel = _telemetry()
    # Stage 5 (solid boosters) is 80%; stage 2 (liquid) is 100%. The decoupler and payload
    # stages have no fuel so they are not listed. Before the fix only stage 2 showed any fuel.
    assert tel.stage_fuels == [[5, 80.0], [2, 100.0]]
    assert [n for n, _, _ in fuel.stages] == [5, 2]


def test_vessel_total_fuel_counts_liquid_and_solid():
    _, _, _, tel = _telemetry()
    # (360 liquid + 80 solid) / (360 + 100) = 95.65 %. Oxidizer and ElectricCharge are not counted.
    assert tel.liquid_fuel_pct == pytest.approx(95.7, abs=0.1)


def test_fuel_streams_update_as_fuel_burns_and_can_be_closed():
    conn, vessel = FakeConn(), FakeVessel()
    fuel = build_fuel_streams(conn, vessel, vessel.body, 5, 10)
    assert fuel.stage_pcts() == [[5, 80.0], [2, 100.0]]
    vessel.decouple_stages[3]._res._a["SolidFuel"] = 20.0  # boosters burn down
    assert fuel.stage_pcts() == [[5, 20.0], [2, 100.0]]
    streams = list(fuel._all)
    assert streams and all(s.rate == 10 for s in streams)
    fuel.close()
    assert all(s.removed for s in streams)


def test_percent_helper_clamps_and_handles_zero_capacity():
    assert percent(50, 100) == 50.0
    assert percent(5, 0) == 0.0
    assert percent(150, 100) == 100.0
    assert percent(-1, 100) == 0.0


def test_fuelstreams_empty_is_safe():
    fs = FuelStreams()
    assert fs.total_pct() == 0.0 and fs.stage_pcts() == []


def test_altitude_matches_ksp_altimeter_root_part_not_center_of_mass():
    # Live test: kRPC mean_altitude (center of mass) said 83 m on the pad, KSP's altimeter said 95 m.
    # The root part is ~11.4 m above the center of mass, and KSP's number follows the root part.
    _, _, _, tel = _telemetry()
    assert tel.mean_altitude == pytest.approx(8811.4, abs=0.01)   # not the 8800.0 center-of-mass value


def test_altitude_falls_back_to_center_of_mass_if_root_part_unreadable():
    conn, vessel = FakeConn(), FakeVessel()

    def boom(frame):
        raise RuntimeError("no root part")

    vessel.parts = SimpleNamespace(root=SimpleNamespace(position=boom))
    core = build_core_streams(conn, vessel, vessel.body, 10)
    fuel = build_fuel_streams(conn, vessel, vessel.body, 5, 10)
    tel = read_telemetry(core, fuel, "Kerbin", 70000.0)
    assert tel.mean_altitude == pytest.approx(8800.0)