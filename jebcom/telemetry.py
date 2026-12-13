"""Telemetry snapshot + two adapters (kRPC and Mock) behind one TelemetrySource.

Both adapters emit the exact same `Telemetry` object, so the rest of the app
does not care which one is running.

kRPC 0.8.0 notes (do NOT "fix" these back to the 0.7 API):
  * Protocol version 2, ONE TCP connection per client.
  * Connect with krpc.connect(name=..., address=..., port=50000).
  * Do NOT pass rpc_port / stream_port. Port 50001 is WebSockets, not streams.
  * Streams start when added; Stream.start no longer exists.
"""
from __future__ import annotations

import json
import logging
import math
import threading
import time
import traceback
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Optional

log = logging.getLogger("jebcom.telemetry")

ROOT = Path(__file__).resolve().parent.parent
FIXTURE_DIR = ROOT / "fixtures"

MOCK_SCENARIOS = {
    "launch": "mock_launch.json",
    "crash": "mock_crash.json",
}


@dataclass
class Telemetry:
    """One snapshot of the vessel. Units are meters, seconds, Pascals, 0-1 / percent as noted."""

    t: float = 0.0                      # mission/local time in seconds (mock) or universal time (kRPC)
    vessel_name: str = ""
    situation: str = "pre_launch"       # pre_launch, flying, sub_orbital, orbiting, escaping, landed, splashed, docked
    body: str = "Kerbin"
    mean_altitude: float = 0.0
    surface_altitude: float = 0.0
    speed: float = 0.0
    horizontal_speed: float = 0.0
    vertical_speed: float = 0.0
    g_force: float = 1.0
    dynamic_pressure: float = 0.0       # Pascals (this is Q)
    atmosphere_density: float = 0.0
    apoapsis_altitude: float = 0.0      # above sea level, meters
    periapsis_altitude: float = 0.0     # above sea level, meters
    atmosphere_depth: float = 70000.0   # meters
    throttle: float = 0.0               # 0..1
    current_stage: int = 0
    available_thrust: float = 0.0       # Newtons
    liquid_fuel_pct: float = 100.0      # whole vessel, percent
    stage_fuels: list = field(default_factory=list)  # [[stage_number, percent], ...]
    pitch: float = 0.0                  # degrees
    heading: float = 0.0                # degrees
    roll: float = 0.0                   # degrees
    angular_speed: float = 0.0          # rotation rate in rad/s (magnitude of Vessel.angular_velocity)

    def to_dict(self) -> dict:
        return asdict(self)


TELEMETRY_FIELDS = {f.name for f in fields(Telemetry)}
VALID_SITUATIONS = {
    "pre_launch", "flying", "sub_orbital", "orbiting",
    "escaping", "landed", "splashed", "docked",
}


def telemetry_from_dict(d: dict) -> Telemetry:
    """Build a Telemetry from a fixture row, rejecting unknown or missing fields."""
    unknown = set(d) - TELEMETRY_FIELDS
    if unknown:
        raise ValueError(f"Unknown telemetry fields in fixture: {sorted(unknown)}")
    missing = TELEMETRY_FIELDS - set(d)
    if missing:
        raise ValueError(f"Missing telemetry fields in fixture: {sorted(missing)}")
    if d["situation"] not in VALID_SITUATIONS:
        raise ValueError(f"Bad situation: {d['situation']}")
    return Telemetry(**d)


# ---------------------------------------------------------------- Mock adapter

def load_fixture(name: str) -> list[Telemetry]:
    path = FIXTURE_DIR / MOCK_SCENARIOS[name]
    with open(path, "r", encoding="utf-8") as fh:
        rows = json.load(fh)
    samples = [telemetry_from_dict(r) for r in rows]
    if len(samples) < 2:
        raise ValueError(f"Fixture {path.name} needs at least 2 samples")
    return samples


_INTERP_SKIP = {"vessel_name", "situation", "body", "current_stage", "stage_fuels"}


class MockAdapter:
    """Replays a fixture in real time (or faster)."""

    def __init__(self, scenario: str = "launch", speed: float = 1.0):
        self.scenario = scenario
        self.speed = speed
        self.samples = load_fixture(scenario)
        self._t0 = time.monotonic()
        self._offset = 0.0  # fixture-time at the moment _t0 was set

    def restart(self):
        self._t0 = time.monotonic()
        self._offset = 0.0

    def set_speed(self, speed: float):
        self._offset = self._elapsed()
        self._t0 = time.monotonic()
        self.speed = speed

    def _elapsed(self) -> float:
        return self._offset + (time.monotonic() - self._t0) * self.speed

    @property
    def duration(self) -> float:
        return self.samples[-1].t - self.samples[0].t

    def finished(self) -> bool:
        return self._elapsed() >= self.duration

    def snapshot(self) -> Telemetry:
        el = min(self._elapsed(), self.duration)
        target = self.samples[0].t + el
        return interpolate(self.samples, target)


def interpolate(samples: list[Telemetry], t: float) -> Telemetry:
    if t <= samples[0].t:
        return samples[0]
    if t >= samples[-1].t:
        return samples[-1]
    lo, hi = 0, len(samples) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if samples[mid].t <= t:
            lo = mid
        else:
            hi = mid
    a, b = samples[lo], samples[hi]
    span = b.t - a.t
    frac = 0.0 if span <= 0 else (t - a.t) / span
    out: dict[str, Any] = {}
    for name in TELEMETRY_FIELDS:
        va, vb = getattr(a, name), getattr(b, name)
        if name in _INTERP_SKIP or isinstance(va, (str, list)):
            out[name] = va
        elif name == "heading":
            out[name] = _lerp_angle(va, vb, frac) % 360.0
        elif name == "roll":
            out[name] = (_lerp_angle(va, vb, frac) + 180.0) % 360.0 - 180.0
        else:
            out[name] = va + (vb - va) * frac
    out["t"] = t
    return Telemetry(**out)


def _lerp_angle(a: float, b: float, frac: float) -> float:
    diff = (b - a + 180.0) % 360.0 - 180.0
    return a + diff * frac


# ---------------------------------------------------------------- kRPC stream helpers
#
# These are plain functions (not methods) so tests can drive them with fake kRPC objects.
#
# Facts verified against the kRPC 0.8.0 docs (December 2026):
#   * vessel.flight() defaults to the vessel's *surface reference frame*, which moves with the
#     vessel, so speed / horizontal_speed / vertical_speed read 0 there. For speeds relative to the
#     ground, pass the body's reference frame: vessel.flight(vessel.orbit.body.reference_frame).
#   * SolidFuel is a separate resource from LiquidFuel. Boosters hold SolidFuel, so reading only
#     LiquidFuel shows 0% for a solid stage and a full tank for later liquid stages.
#   * Vessel.decouple_stages lists the decouple stages (each Stage has .number and
#     .resources(cumulative=False)).

FUEL_RESOURCES = ("LiquidFuel", "SolidFuel")


def ksp_stage_number(raw_current_stage) -> int:
    """The stage number KSP's stage counter displays.

    kRPC's `control.current_stage` read one higher than the number shown in KSP in a live test
    (6 on the pad while KSP showed 5), so we subtract one and never go below 0.
    """
    return max(int(raw_current_stage) - 1, 0)


def percent(amount: float, maximum: float) -> float:
    """Percent remaining, clamped to 0..100. 0 if there is no capacity."""
    if maximum <= 0:
        return 0.0
    return round(max(0.0, min(100.0, 100.0 * amount / maximum)), 1)


class FuelStreams:
    """Streams for vessel-wide and per-decouple-stage fuel (liquid + solid)."""

    def __init__(self):
        self.raw_stage = None
        self.total_amounts: list = []
        self.total_max = 0.0
        self.stages: list = []   # (stage_number, [amount streams], max_amount)
        self.altitude_fn = None  # returns the root part's altitude above sea level, or None
        self._all: list = []

    def track(self, stream):
        self._all.append(stream)
        return stream

    def close(self):
        for st in self._all:
            try:
                st.remove()
            except Exception:  # noqa: BLE001 - already gone is fine
                pass
        self._all = []

    def total_pct(self) -> float:
        return percent(sum(a() for a in self.total_amounts), self.total_max)

    def stage_pcts(self) -> list:
        out = []
        for number, amounts, mx in self.stages:
            out.append([number, percent(sum(a() for a in amounts), mx)])
        return out


def build_core_streams(conn, vessel, body, rate: float) -> dict:
    """Everything except fuel. Speeds use the body's frame so they are real surface speeds."""
    flight = vessel.flight()  # default frame is fine for altitude, g, Q, pitch/heading/roll
    surface_flight = vessel.flight(body.reference_frame)  # speeds relative to the ground
    orbit = vessel.orbit
    control = vessel.control

    def add(obj, attr):
        st = conn.add_stream(getattr, obj, attr)
        st.rate = rate
        return st

    # Vessel.angular_velocity(reference_frame) is documented in the 0.8.0 Vessel docs: a vector whose
    # magnitude is the rotation rate in rad/s. The body frame spins with the planet (Kerbin ~0.0003
    # rad/s), which is negligible next to a tumble threshold of about 1 rad/s.
    angular = conn.add_stream(vessel.angular_velocity, body.reference_frame)
    angular.rate = rate

    return {
        "angular_velocity": angular,
        "ut": add(conn.space_center, "ut"),
        "name": add(vessel, "name"),
        "situation": add(vessel, "situation"),
        "available_thrust": add(vessel, "available_thrust"),
        "mean_altitude": add(flight, "mean_altitude"),
        "surface_altitude": add(flight, "surface_altitude"),
        "g_force": add(flight, "g_force"),
        "dynamic_pressure": add(flight, "dynamic_pressure"),
        "atmosphere_density": add(flight, "atmosphere_density"),
        "pitch": add(flight, "pitch"),
        "heading": add(flight, "heading"),
        "roll": add(flight, "roll"),
        "speed": add(surface_flight, "speed"),
        "horizontal_speed": add(surface_flight, "horizontal_speed"),
        "vertical_speed": add(surface_flight, "vertical_speed"),
        "apoapsis_altitude": add(orbit, "apoapsis_altitude"),
        "periapsis_altitude": add(orbit, "periapsis_altitude"),
        "throttle": add(control, "throttle"),
        "current_stage": add(control, "current_stage"),
    }


def build_fuel_streams(conn, vessel, body, raw_stage: int, rate: float) -> FuelStreams:
    """Fuel + altimeter streams. Rebuilt whenever the stage changes, because staging removes parts
    (and can change which part is the vessel's root)."""
    fs = FuelStreams()
    fs.raw_stage = raw_stage

    # KSP's altimeter reads the altitude of the vessel's root part (the command pod / probe core),
    # while kRPC's Flight.mean_altitude is measured at the center of mass. A live test showed 83 m
    # (kRPC) vs 95 m (KSP) on the pad, and the root part measured ~11 m above the center of mass.
    # Altitude = distance from the body's center minus the body's radius, which does not depend on
    # which way the body-fixed frame is rotated.
    try:
        pos = fs.track(conn.add_stream(vessel.parts.root.position, body.reference_frame))
        pos.rate = rate
        radius = float(body.equatorial_radius)
        fs.altitude_fn = lambda: math.sqrt(sum(c * c for c in pos())) - radius
    except Exception:  # noqa: BLE001 - fall back to mean_altitude (center of mass)
        fs.altitude_fn = None

    def amount_stream(res, name):
        st = fs.track(conn.add_stream(res.amount, name))
        st.rate = rate
        return st

    res = vessel.resources
    names = [n for n in FUEL_RESOURCES if n in res.names]
    fs.total_amounts = [amount_stream(res, n) for n in names]
    fs.total_max = sum(res.max(n) for n in names)

    for stage in vessel.decouple_stages:
        try:
            r = stage.resources(cumulative=False)
            present = [n for n in FUEL_RESOURCES if n in r.names]
            mx = sum(r.max(n) for n in present)
            if mx <= 0:
                continue  # no fuel assigned to this stage (decouplers, fairings...)
            fs.stages.append((stage.number, [amount_stream(r, n) for n in present], mx))
        except Exception:  # noqa: BLE001 - skip a stage we cannot read
            continue
    fs.stages.sort(key=lambda s: -s[0])
    return fs


def read_telemetry(core: dict, fuel: FuelStreams, body_name: str, atm_depth: float) -> Telemetry:
    s = {k: v() for k, v in core.items() if k != "angular_velocity"}
    # Live KSP sometimes throws a NullReferenceException for angular velocity (seen once on a real
    # vessel). Tumble data is optional, so that must never cost us the rest of the telemetry tick.
    try:
        s["angular_velocity"] = core["angular_velocity"]()
    except Exception:  # noqa: BLE001
        s["angular_velocity"] = (0.0, 0.0, 0.0)
    sit = s["situation"]
    altitude = s["mean_altitude"]  # center-of-mass altitude, used only if the root part is unreadable
    if fuel.altitude_fn is not None:
        try:
            altitude = fuel.altitude_fn()
        except Exception:  # noqa: BLE001
            pass
    s["mean_altitude"] = altitude
    return Telemetry(
        t=s["ut"],
        vessel_name=s["name"],
        situation=getattr(sit, "name", str(sit)).lower(),
        body=body_name,
        mean_altitude=s["mean_altitude"],
        surface_altitude=s["surface_altitude"],
        speed=s["speed"],
        horizontal_speed=s["horizontal_speed"],
        vertical_speed=s["vertical_speed"],
        g_force=s["g_force"],
        dynamic_pressure=s["dynamic_pressure"],
        atmosphere_density=s["atmosphere_density"],
        apoapsis_altitude=s["apoapsis_altitude"],
        periapsis_altitude=s["periapsis_altitude"],
        atmosphere_depth=atm_depth,
        throttle=s["throttle"],
        current_stage=ksp_stage_number(s["current_stage"]),
        available_thrust=s["available_thrust"],
        liquid_fuel_pct=fuel.total_pct(),
        stage_fuels=fuel.stage_pcts(),
        pitch=s["pitch"],
        heading=s["heading"],
        roll=s["roll"],
        angular_speed=math.sqrt(sum(c * c for c in s["angular_velocity"])),
    )


# ---------------------------------------------------------------- kRPC adapter

class KrpcAdapter:
    """Reads kRPC streams at ~10 Hz on a background thread.

    Streams are rebuilt when the active vessel changes. If the connection drops
    the adapter reports Disconnected and keeps retrying; it never raises into the UI.
    """

    RATE_HZ = 10
    CONTEXT_EVERY_S = 2.0       # the mission briefing (crew, size, target...) is read this often, not at 10 Hz

    def __init__(self, address: str, port: int, on_status):
        self.address = address
        self.port = port
        self._on_status = on_status
        self._latest_ctx: Optional[dict] = None
        self._ctx_cache: dict = {}              # part titles, re-read only when the part count changes
        self._latest: Optional[Telemetry] = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # -- lifecycle
    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="krpc-collector", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def latest(self) -> Optional[Telemetry]:
        with self._lock:
            return self._latest

    def _set(self, tel: Optional[Telemetry]):
        with self._lock:
            self._latest = tel
            if tel is None:
                self._latest_ctx = None

    def latest_context(self) -> Optional[dict]:
        with self._lock:
            return self._latest_ctx

    def _read_context(self, conn, vessel, body) -> None:
        from .context import read_context      # read-only; every field is read on its own, so it never raises
        try:
            ctx = read_context(conn, vessel, body, self._ctx_cache).to_dict()
        except Exception:  # noqa: BLE001 - the briefing is a bonus; never let it disturb telemetry
            log.warning("Mission briefing read failed:\n%s", traceback.format_exc())
            return
        with self._lock:
            self._latest_ctx = ctx

    # -- main loop
    def _run(self):
        import krpc  # imported lazily so mock mode works even if krpc is broken

        while not self._stop.is_set():
            conn = None
            try:
                self._on_status(connected=False, message="Connecting to kRPC...")
                conn = krpc.connect(name="JebCom", address=self.address, port=self.port)
                version = conn.krpc.get_status().version
                self._on_status(connected=True, version=version, message="Connected to kRPC")
                self._collect(conn)
            except Exception as exc:  # noqa: BLE001 - we want to survive anything here
                log.warning("kRPC connection problem: %s", exc)
                self._set(None)
                self._on_status(
                    connected=False,
                    version="",
                    message=_friendly_krpc_error(exc, self.address, self.port),
                )
            finally:
                if conn is not None:
                    try:
                        conn.close()
                    except Exception:  # noqa: BLE001
                        pass
            for _ in range(30):  # wait ~3 s before reconnecting, but stay stoppable
                if self._stop.is_set():
                    return
                time.sleep(0.1)

    def _collect(self, conn):
        vessel = None
        body = None
        core: dict[str, Any] = {}
        fuel: Optional[FuelStreams] = None
        body_name, atm_depth = "Kerbin", 70000.0
        last_check = 0.0
        last_ctx = 0.0
        interval = 1.0 / self.RATE_HZ

        def drop_fuel():
            if fuel is not None:
                fuel.close()

        while not self._stop.is_set():
            loop_start = time.monotonic()

            if vessel is None or loop_start - last_check > 1.0:
                last_check = loop_start
                # If the connection died this raises, which sends us back to the reconnect loop.
                conn.krpc.get_status()
                try:
                    active = conn.space_center.active_vessel
                    active_body = active.orbit.body if active is not None else None
                except Exception:  # noqa: BLE001 - not in a flight scene
                    active, active_body = None, None
                if active is None or active_body is None:
                    self._set(None)
                    self._on_status(
                        connected=True,
                        message="Connected, but no vessel found. Load a flight scene (the launch pad counts).",
                    )
                    vessel = None
                    drop_fuel()
                    fuel = None
                    time.sleep(0.5)
                    continue
                # New vessel, or we changed sphere of influence: the speed frame must follow the body.
                if vessel is None or active != vessel or body is None or active_body != body:
                    vessel, body = active, active_body
                    drop_fuel()
                    fuel = None
                    core = build_core_streams(conn, vessel, body, self.RATE_HZ)
                    self._on_status(connected=True, message="Connected to kRPC")
                try:
                    body_name, atm_depth = body.name, float(body.atmosphere_depth)
                except Exception:  # noqa: BLE001
                    pass

            try:
                raw_stage = int(core["current_stage"]())
                if fuel is None or raw_stage != fuel.raw_stage:
                    # Staging removes parts, so rebuild the per-stage fuel streams.
                    drop_fuel()
                    fuel = build_fuel_streams(conn, vessel, body, raw_stage, self.RATE_HZ)
                self._set(read_telemetry(core, fuel, body_name, atm_depth))
                if loop_start - last_ctx > self.CONTEXT_EVERY_S:
                    last_ctx = loop_start
                    self._read_context(conn, vessel, body)
            except Exception:
                # Vessel probably destroyed or scene changed. Drop it and look again
                # (the check above re-raises if the connection itself is gone).
                log.warning("Telemetry read failed:\n%s", traceback.format_exc())
                vessel = None
                self._set(None)

            rest = interval - (time.monotonic() - loop_start)
            if rest > 0:
                time.sleep(rest)


def _friendly_krpc_error(exc: Exception, address: str, port: int) -> str:
    return (
        f"Disconnected. Could not reach kRPC at {address}:{port} ({exc.__class__.__name__}). "
        "Check: Is KSP running and in a flight scene? Is the kRPC TCP/IP server green on port 50000? "
        "Is kRPC 0.8.0 installed? Retrying every few seconds, or switch to Mock mode."
    )


# ---------------------------------------------------------------- Source manager

class TelemetrySource:
    """Owns the active adapter and the connection status shown in the UI."""

    def __init__(self, mock_mode: bool, address: str, port: int,
                 scenario: str = "launch", speed: float = 1.0):
        self.address = address
        self.port = port
        self.scenario = scenario
        self.speed = speed
        self._status_lock = threading.Lock()
        self._status = {"mode": "mock", "connected": False, "version": "", "message": ""}
        self._mock: Optional[MockAdapter] = None
        self._krpc: Optional[KrpcAdapter] = None
        self.set_mode(mock=mock_mode)

    # status callback used by the kRPC thread
    def _on_status(self, **kw):
        with self._status_lock:
            self._status.update(kw)

    def status(self) -> dict:
        with self._status_lock:
            st = dict(self._status)
        if st["mode"] == "mock" and self._mock is not None:
            st.update(
                scenario=self.scenario,
                speed=self.speed,
                mock_finished=self._mock.finished(),
                mock_progress=min(1.0, self._mock._elapsed() / max(self._mock.duration, 1e-9)),
            )
        return st

    def set_mode(self, mock: bool):
        if self._krpc is not None:
            self._krpc.stop()
            self._krpc = None
        if mock:
            self._mock = MockAdapter(self.scenario, self.speed)
            with self._status_lock:
                self._status = {"mode": "mock", "connected": False, "version": "",
                                "message": "Mock mode: replaying a scripted flight."}
        else:
            self._mock = None
            with self._status_lock:
                self._status = {"mode": "krpc", "connected": False, "version": "",
                                "message": "Connecting to kRPC..."}
            self._krpc = KrpcAdapter(self.address, self.port, self._on_status)
            self._krpc.start()

    def set_krpc_address(self, address: str, port: int):
        self.address, self.port = address, port

    def reconnect(self):
        if self._krpc is not None:
            self.set_mode(mock=False)

    def set_scenario(self, scenario: str):
        if scenario not in MOCK_SCENARIOS:
            raise ValueError(f"Unknown scenario {scenario}")
        self.scenario = scenario
        if self._mock is not None:
            self._mock = MockAdapter(scenario, self.speed)

    def set_speed(self, speed: float):
        self.speed = speed
        if self._mock is not None:
            self._mock.set_speed(speed)

    def restart_mock(self):
        if self._mock is not None:
            self._mock.restart()

    def snapshot(self) -> Optional[Telemetry]:
        if self._mock is not None:
            return self._mock.snapshot()
        if self._krpc is not None:
            return self._krpc.latest()
        return None

    def context(self) -> Optional[dict]:
        """The mission briefing (crew, size, target, body...) that goes with the latest snapshot."""
        if self._mock is not None:
            from .context import mock_context
            return mock_context(self._mock.snapshot().t, self.scenario)
        if self._krpc is not None:
            return self._krpc.latest_context()
        return None
