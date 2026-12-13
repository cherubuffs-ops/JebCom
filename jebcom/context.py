"""Mission context: the slow-changing facts a mission controller would know (who is aboard, how big
and heavy the ship is, what is targeted, where it is), as opposed to the 10 Hz flight numbers.

Read from kRPC about every two seconds (never streamed at 10 Hz) and handed to the event layer and to
the LLM as a compact briefing. Everything here is READ-ONLY: nothing in this file writes to the game.

Every kRPC attribute used below was checked against the 0.8.0 docs (Vessel, CrewMember, Parts,
CelestialBody, SpaceCenter). Each field is read on its own inside try/except, so an attribute that is
missing on some setup (a mod, an unmanned craft, a vessel mid-scene-change) costs us that one field,
never the whole briefing.
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

log = logging.getLogger("jebcom.context")

G0 = 9.80665


@dataclass
class CrewInfo:
    name: str = ""
    role: str = ""            # CrewMember.trait: Pilot, Engineer, Scientist
    gender: str = ""
    stars: int = 0            # CrewMember.experience_level, 0 to 5
    courage: float = 0.5
    stupidity: float = 0.5
    badass: bool = False
    veteran: bool = False
    log: list = field(default_factory=list)       # CrewMember.career_log as [[type, target], ...]

    @property
    def first_name(self) -> str:
        return (self.name or "").split(" ")[0]

    @property
    def quirks(self) -> list:
        """Plain words derived from courage and stupidity (0 to 1). The thresholds are ours."""
        q = []
        if self.courage >= 0.7:
            q.append("fearless")
        elif self.courage <= 0.3:
            q.append("cautious")
        if self.stupidity >= 0.7:
            q.append("scatterbrained")
        elif self.stupidity <= 0.3:
            q.append("sharp")
        return q

    def to_dict(self) -> dict:
        d = asdict(self)
        d["quirks"] = self.quirks
        return d


@dataclass
class MissionContext:
    vessel_name: str = ""
    vessel_type: str = ""
    mass_t: Optional[float] = None
    dry_mass_t: Optional[float] = None
    length_m: Optional[float] = None          # longest side of the vessel's bounding box
    width_m: Optional[float] = None           # the wider of the other two sides
    parts: Optional[int] = None
    engines: Optional[int] = None
    stages: Optional[int] = None
    crew_count: int = 0
    crew_capacity: int = 0
    crew: list = field(default_factory=list)
    launch_site: str = ""
    biome: str = ""
    game_mode: str = ""
    target_kind: str = ""                     # "body", "vessel" or ""
    target_name: str = ""
    body: str = ""
    gravity: Optional[float] = None           # m/s2 at the surface of the current body
    has_atmosphere: Optional[bool] = None
    atmosphere_km: Optional[float] = None
    radius_km: Optional[float] = None
    moons: Optional[int] = None
    electric_pct: Optional[float] = None
    delta_v: Optional[float] = None           # only when the game says its figures are current
    twr: Optional[float] = None               # max thrust / weight right now
    met_s: Optional[float] = None
    part_titles: list = field(default_factory=list)       # distinct Part.title values on the ship (cached)
    science_ready: Optional[int] = None       # experiments that hold data (Experiment.has_data)
    science_titles: list = field(default_factory=list)
    target_distance_m: Optional[float] = None # to a targeted vessel (read only)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["crew"] = [c.to_dict() if isinstance(c, CrewInfo) else c for c in self.crew]
        return d


# ---------------------------------------------------------------- reading kRPC (read-only)

def _safe(fn, default=None):
    try:
        return fn()
    except Exception:  # noqa: BLE001 - one missing field must not cost the whole briefing
        return default


def _enum_name(value) -> str:
    return str(getattr(value, "name", value) or "").lower()


def box_size(bbox) -> tuple:
    """(length, width) in meters from a bounding box: the longest side, and the wider of the other two.
    Accepts the client's tuple form ((minx, miny, minz), (maxx, maxy, maxz)) or an object with .min/.max."""
    lo = getattr(bbox, "min", None)
    hi = getattr(bbox, "max", None)
    if lo is None or hi is None:
        lo, hi = bbox[0], bbox[1]
    sides = sorted(abs(float(h) - float(l)) for l, h in zip(lo, hi))
    return round(sides[2], 1), round(sides[1], 1)


def _read_crew(vessel) -> list:
    crew = []
    for c in _safe(lambda: list(vessel.crew), []):
        info = CrewInfo(
            name=_safe(lambda: str(c.name), ""),
            role=_safe(lambda: str(c.trait), ""),
            gender=_safe(lambda: _enum_name(c.gender), ""),
            stars=_safe(lambda: int(c.experience_level), 0),
            courage=_safe(lambda: float(c.courage), 0.5),
            stupidity=_safe(lambda: float(c.stupidity), 0.5),
            badass=_safe(lambda: bool(c.badass), False),
            veteran=_safe(lambda: bool(c.veteran), False),
            log=_safe(lambda: [[str(e.type), str(e.target)] for e in c.career_log], []),
        )
        if info.name:
            crew.append(info)
    return crew


def read_context(conn, vessel, body, cache: Optional[dict] = None) -> MissionContext:
    """One read of the briefing. `conn` is the kRPC connection, `vessel` the active vessel, `body` the
    body whose sphere of influence it is in. `cache` (a dict kept by the caller) lets the part titles be
    read only when the part count changes. Never raises."""
    sc = conn.space_center
    ctx = MissionContext()
    ctx.vessel_name = _safe(lambda: str(vessel.name), "")
    ctx.vessel_type = _safe(lambda: _enum_name(vessel.type), "")
    mass = _safe(lambda: float(vessel.mass))
    ctx.mass_t = round(mass / 1000.0, 2) if mass is not None else None
    dry = _safe(lambda: float(vessel.dry_mass))
    ctx.dry_mass_t = round(dry / 1000.0, 2) if dry is not None else None
    size = _safe(lambda: box_size(vessel.bounding_box(vessel.reference_frame)))
    if size:
        ctx.length_m, ctx.width_m = size
    ctx.parts = _safe(lambda: len(vessel.parts.all))
    ctx.engines = _safe(lambda: len(vessel.parts.engines))
    ctx.stages = _safe(lambda: len(vessel.stages))
    ctx.crew_capacity = _safe(lambda: int(vessel.crew_capacity), 0)
    ctx.crew = _read_crew(vessel)
    ctx.crew_count = _safe(lambda: int(vessel.crew_count), len(ctx.crew))
    ctx.launch_site = _safe(lambda: str(vessel.launch_site.name), "")
    ctx.biome = _safe(lambda: str(vessel.biome), "")
    ctx.game_mode = _safe(lambda: _enum_name(sc.game_mode), "")
    ctx.met_s = _safe(lambda: float(vessel.met))

    tb = _safe(lambda: sc.target_body)
    tv = _safe(lambda: sc.target_vessel)
    if tb is not None:
        ctx.target_kind, ctx.target_name = "body", _safe(lambda: str(tb.name), "")
    elif tv is not None:
        ctx.target_kind, ctx.target_name = "vessel", _safe(lambda: str(tv.name), "")

    if body is not None:
        ctx.body = _safe(lambda: str(body.name), "")
        ctx.gravity = _safe(lambda: round(float(body.surface_gravity), 2))
        ctx.has_atmosphere = _safe(lambda: bool(body.has_atmosphere))
        depth = _safe(lambda: float(body.atmosphere_depth))
        ctx.atmosphere_km = round(depth / 1000.0, 1) if depth else None
        radius = _safe(lambda: float(body.equatorial_radius))
        ctx.radius_km = round(radius / 1000.0, 1) if radius else None
        ctx.moons = _safe(lambda: len(body.satellites))
        if mass and ctx.gravity:
            thrust = _safe(lambda: float(vessel.max_thrust))
            if thrust is not None:
                ctx.twr = round(thrust / (mass * ctx.gravity), 2)

    def electric():
        res = vessel.resources
        if "ElectricCharge" not in res.names:
            return None
        mx = res.max("ElectricCharge")
        return round(100.0 * res.amount("ElectricCharge") / mx, 1) if mx > 0 else None

    ctx.electric_pct = _safe(electric)

    # Part titles: one call per part, so only when the number of parts changes (staging, docking).
    cache = cache if cache is not None else {}
    parts = _safe(lambda: list(vessel.parts.all))
    if parts is not None:
        if cache.get("n_parts") != len(parts):
            titles: list = []
            for p in parts:
                t = _safe(lambda: str(p.title), "")
                if t and t not in titles:
                    titles.append(t)
            cache["n_parts"], cache["titles"] = len(parts), titles[:60]
        ctx.part_titles = list(cache.get("titles", []))

    # Science: how many experiments hold data right now (Parts.experiments, Experiment.has_data / title).
    exps = _safe(lambda: list(vessel.parts.experiments))
    if exps is not None:
        ready = [t for t in (_safe(lambda: str(e.title), "") for e in exps if _safe(lambda: bool(e.has_data), False)) if t]
        ctx.science_ready, ctx.science_titles = len(ready), ready[:6]

    # Distance to a targeted vessel (Vessel.position in our own frame), for docking awareness.
    if ctx.target_kind == "vessel" and tv is not None:
        pos = _safe(lambda: tv.position(vessel.reference_frame))
        if pos is not None:
            ctx.target_distance_m = round(sum(float(c) ** 2 for c in pos) ** 0.5, 1)
    # delta-v is only read when the game says it is current (otherwise the call can wait).
    if _safe(lambda: bool(vessel.delta_v_ready), False):
        dv = _safe(lambda: float(vessel.delta_v))
        ctx.delta_v = round(dv) if dv is not None else None
    return ctx


# ---------------------------------------------------------------- the mock's briefing

MOCK_CREW = [
    CrewInfo("Jebediah Kerman", "Pilot", "male", 3, 0.9, 0.4, True, True, [["Orbit", "Kerbin"], ["Land", "Mun"]]),
    CrewInfo("Bill Kerman", "Engineer", "male", 1, 0.25, 0.8, False, False, []),
]


def mock_context(t: float, scenario: str = "launch") -> dict:
    """A scripted briefing for mock mode, so the new events can be tested without KSP: a two-person
    crew, a 38 t rocket, Mun targeted at t=200 s of the orbital launch, and electric charge draining
    through the second half of it."""
    ctx = MissionContext(
        vessel_name="Mock Rocket I", vessel_type="ship", mass_t=38.2, dry_mass_t=9.6, length_m=31.4,
        width_m=2.5, parts=14, engines=3, stages=3, crew_count=2, crew_capacity=3, crew=list(MOCK_CREW),
        launch_site="LaunchPad", biome="Shores" if t < 8 else "", game_mode="career",
        body="Kerbin", gravity=9.81, has_atmosphere=True, atmosphere_km=70.0, radius_km=600.0, moons=2,
        twr=1.5, met_s=max(0.0, t - 6.0),
        part_titles=["Mk1-3 Command Pod", "FL-T800 Fuel Tank", "Rockomax X200-32 Fuel Tank",
                     "Z-200 Rechargeable Battery Pack", "Probodobodyne OKTO"])
    if scenario == "launch":
        if t >= 200:
            ctx.target_kind, ctx.target_name = "body", "Mun"
        ctx.electric_pct = round(100.0 - max(0.0, t - 120.0) * 0.31, 1)
    else:
        ctx.electric_pct = 100.0
    return ctx.to_dict()


# ---------------------------------------------------------------- the briefing text for the LLM

def _num(x: float) -> str:
    return f"{x:.1f}".rstrip("0").rstrip(".")


def crew_line(c: dict) -> str:
    bits = [c.get("role", "").lower() or "crew", f"{c.get('stars', 0)} star" + ("" if c.get("stars") == 1 else "s")]
    if c.get("veteran"):
        bits.append("veteran")
    if c.get("badass"):
        bits.append("badass")
    bits += c.get("quirks", [])
    return f"{c.get('name', '?')} ({', '.join(bits)})"


def log_summary(c: dict) -> str:
    """"Orbit Kerbin x2, Land Mun" from a crew member's career log."""
    counts: dict = {}
    for kind, target in c.get("log", []):
        counts[(kind, target)] = counts.get((kind, target), 0) + 1
    return ", ".join(f"{k} {t}" + (f" x{n}" if n > 1 else "") for (k, t), n in list(counts.items())[:6])


def briefing_lines(ctx: Optional[dict], history: tuple = ()) -> list:
    """The facts the LLM may use, as short lines. Only what is actually known is mentioned."""
    if not ctx and not history:
        return []
    ctx = ctx or {}
    lines = []
    veh = []
    if ctx.get("vessel_name"):
        veh.append(ctx["vessel_name"])
    if ctx.get("mass_t") is not None:
        veh.append(f"{_num(ctx['mass_t'])} t")
    if ctx.get("length_m") is not None:
        veh.append(f"{_num(ctx['length_m'])} m long")
    if ctx.get("width_m") is not None:
        veh.append(f"{_num(ctx['width_m'])} m wide")
    if ctx.get("stages"):
        veh.append(f"{ctx['stages']} stages")
    if ctx.get("parts"):
        veh.append(f"{ctx['parts']} parts")
    if ctx.get("launch_site"):
        veh.append(f"launched from {ctx['launch_site']}")
    if veh:
        lines.append("Vehicle: " + ", ".join(veh))
    crew = ctx.get("crew") or []
    if crew:
        lines.append(f"Crew ({ctx.get('crew_count', len(crew))} of {ctx.get('crew_capacity', len(crew))} seats): "
                     + "; ".join(crew_line(c) for c in crew))
        hist = [f"{c['name']}: {log_summary(c)}" for c in crew if c.get("log")]
        if hist:
            lines.append("Crew history: " + "; ".join(hist))
    elif ctx.get("vessel_name"):
        lines.append("Crew: none aboard (unmanned)")
    if ctx.get("body"):
        w = [ctx["body"]]
        if ctx.get("gravity") is not None:
            w.append(f"surface gravity {ctx['gravity']:.2f} m/s2")
        if ctx.get("has_atmosphere") and ctx.get("atmosphere_km"):
            w.append(f"atmosphere {_num(ctx['atmosphere_km'])} km deep")
        elif ctx.get("has_atmosphere") is False:
            w.append("no atmosphere")
        if ctx.get("biome"):
            w.append(f"biome {ctx['biome']}")
        lines.append("Location: " + ", ".join(w))
    if ctx.get("target_name"):
        lines.append(f"Target: {ctx['target_name']} ({ctx.get('target_kind') or 'target'})")
    if ctx.get("electric_pct") is not None:
        lines.append(f"Electric charge: {_num(ctx['electric_pct'])}%")
    if ctx.get("delta_v") is not None:
        lines.append(f"Delta-v left: {ctx['delta_v']:.0f} m/s")
    if ctx.get("game_mode"):
        lines.append(f"Game mode: {ctx['game_mode']}")
    if ctx.get("notes"):
        lines.append("Mission notes from the flight director (background only: mention at most in passing, "
                     "never recite or restate them, and most lines should not refer to them): " + ctx["notes"])
    if history:
        lines.append("Earlier in this flight: " + " | ".join(history))
    return lines
