"""Event detector: turns a stream of Telemetry snapshots into typed flight events.

Pure Python. No kRPC, no LLM, no audio. Every event has a factual caption and a small dict of
rounded real numbers (`numbers`) that Phase 3 will hand to the LLM.

Event types: liftoff, max_q, staging, meco, seco, low_fuel, orbit_achieved, leaving_atmosphere,
reentry, tumble, crash, flight_over.
"""
from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import asdict, dataclass, fields
from typing import Optional

from .stale import is_fast
from .telemetry import Telemetry

log = logging.getLogger("jebcom.events")

# Situations where the vessel is actually flying (not on the pad, the ground, or the water).
IN_FLIGHT = ("flying", "sub_orbital", "orbiting", "escaping")
ON_GROUND = ("landed", "splashed")


@dataclass
class EventConfig:
    """Thresholds. Every key can be overridden in config.yaml under `events:`."""

    # rate limits (seconds of telemetry time between two events of the same type)
    generic_gap_s: float = 3.0
    low_fuel_gap_s: float = 20.0
    tumble_gap_s: float = 10.0
    # liftoff
    liftoff_min_vspeed_ms: float = 1.0
    # max-Q: fires when Q has fallen this fraction below its peak (the peak must be at least min_pa)
    maxq_drop_fraction: float = 0.10
    maxq_min_pa: float = 2000.0
    # low fuel (percent remaining of the current stage)
    low_fuel_pct: float = 10.0
    # engine cutoff: unpowered for hold_s after a burn of at least min_burn_s; a cutoff within
    # stage_grace_s of a staging is treated as the gap between stages, not a cutoff
    cutoff_hold_s: float = 0.5
    cutoff_min_burn_s: float = 3.0
    stage_grace_s: float = 3.0
    # orbit: periapsis above the atmosphere for this long
    orbit_hold_s: float = 3.0
    fallback_atmosphere_m: float = 70000.0   # used when the body reports no atmosphere depth
    # leaving atmosphere / reentry: hysteresis so altitude jitter at the edge cannot flip-flop
    atmosphere_margin_m: float = 250.0
    # tumble: rotation rate and how long it must last
    tumble_rad_s: float = 1.0
    tumble_hold_s: float = 0.5
    # crash: a touchdown this fast (m/s) or this hard (g) in the last moments counts as a crash
    crash_speed_ms: float = 12.0
    crash_g: float = 10.0
    # the vessel snapshot must be missing for this many feeds in a row (~2 s at 10 Hz) to count as lost
    vessel_lost_feeds: int = 20
    # ---- ambient events (Phase 4.5): milestones, power, g-load, and idle chatter
    milestones_m: tuple = (10000.0, 25000.0, 50000.0, 100000.0, 250000.0, 500000.0)   # ascending altitudes
    high_g: float = 4.0                  # a g-load at or above this is announced...
    high_g_rearm: float = 2.5            # ...and re-armed once it falls below this
    high_g_gap_s: float = 10.0
    low_power_pct: float = 20.0          # electric charge below this percent is announced...
    low_power_rearm_pct: float = 40.0    # ...and re-armed above this
    chatter: bool = True                 # unprompted remarks in quiet stretches (needs a working AI)
    chatter_min_s: float = 45.0          # quiet time before a remark: random between min and max
    chatter_max_s: float = 110.0
    chatter_pad_max: int = 2             # at most this many remarks while still on the pad
    # ---- debrief (Phase 5): how long a stable orbit must hold before the flight counts as finished
    debrief_orbit_hold_s: float = 60.0
    # ---- crash awareness: still falling this fast (m/s) this close to the ground (m) means impact is coming
    impact_vspeed_ms: float = 100.0
    impact_alt_m: float = 2500.0
    # ---- docking and science awareness
    approach_m: float = 2000.0           # closing to within this distance of a targeted vessel is announced
    # ---- another vessel became active (a discarded stage, say): ignored unless it flies on this many snapshots
    vessel_switch_feeds: int = 30        # about 3 s

    @classmethod
    def from_dict(cls, d: Optional[dict]) -> "EventConfig":
        d = dict(d or {})
        known = {f.name for f in fields(cls)}
        for key in list(d):
            if key not in known:
                log.warning("Ignoring unknown events setting %r in config.yaml", key)
                del d[key]
        if "milestones_m" in d:
            try:
                d["milestones_m"] = tuple(sorted(float(x) for x in d["milestones_m"]))
            except (TypeError, ValueError):
                log.warning("Ignoring a bad events.milestones_m in config.yaml")
                del d["milestones_m"]
        return cls(**d)


@dataclass
class Event:
    type: str
    ts: float                 # telemetry time (mission seconds in mock, universal time in kRPC)
    caption: str              # factual, written by code, never by an LLM
    numbers: dict             # rounded real numbers for the future LLM prompt
    met: Optional[float] = None   # seconds since liftoff, None before liftoff

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------- formatting helpers

def _dist(m: float) -> str:
    return f"{m / 1000:.1f} km" if abs(m) >= 1000 else f"{m:.0f} m"


def _km(m: float) -> float:
    return round(m / 1000.0, 1)


class EventDetector:
    """Feed it one snapshot at a time (or None when the vessel is gone); it returns new events."""

    def __init__(self, cfg: Optional[EventConfig] = None):
        self.cfg = cfg or EventConfig()
        self.resets = 0          # counts automatic "new launch" resets; MissionMonitor watches this
        self.switches = 0        # counts silent re-baselines after another vessel was seen; so does MissionMonitor
        self.reset()

    # -- state
    def reset(self) -> None:
        self._clear()
        self.prev: Optional[Telemetry] = None
        self._none_feeds = 0

    def _clear(self) -> None:
        """Forget everything about the current flight (keeps `prev` handling to the caller)."""
        self.liftoff_done = False
        self.t0: Optional[float] = None
        self.over = False
        self.maxq_done = False
        self.peak_q = 0.0
        self.peak_q_alt = 0.0
        self.low_fuel_stages: set = set()
        self.burn_start: Optional[float] = None
        self.cut_since: Optional[float] = None
        self.cutoffs = 0
        self.last_stage_ts: Optional[float] = None
        self.orbit_done = False
        self.orbit_since: Optional[float] = None
        self.above_atm = False
        self.tumble_since: Optional[float] = None
        self.tumble_armed = True
        self.recent: deque = deque(maxlen=5)   # (speed, g) of the last few snapshots
        self._last_emit: dict = {}
        self.primary_name: Optional[str] = None   # the vessel this flight is about (see _other_vessel)
        self.crew_start: Optional[int] = None
        self.foreign_feeds = 0                    # snapshots in a row from some other vessel
        self.ignoring = False                     # True while the current snapshot is from another vessel

    # -- helpers
    def _met(self, ts: float) -> Optional[float]:
        return None if self.t0 is None else round(ts - self.t0, 1)

    def _emit(self, out: list, etype: str, ts: float, caption: str, numbers: dict,
              gap: Optional[float] = None) -> bool:
        gap = self.cfg.generic_gap_s if gap is None else gap
        last = self._last_emit.get(etype)
        if last is not None and ts - last < gap:
            return False
        self._last_emit[etype] = ts
        out.append(Event(etype, ts, caption, numbers, self._met(ts)))
        return True

    @staticmethod
    def _atm(tel: Telemetry) -> float:
        return tel.atmosphere_depth if tel.atmosphere_depth > 0 else 0.0

    def _orbit_threshold(self, tel: Telemetry) -> float:
        atm = self._atm(tel)
        return atm if atm > 0 else self.cfg.fallback_atmosphere_m

    def _is_new_launch(self, tel: Telemetry) -> bool:
        prev = self.prev
        if prev is None:
            return False
        if tel.t < prev.t - 1.0:                       # time went backwards: revert / restart
            return True
        # back on the pad after a flight (revert to launch, new vessel on the pad)
        return tel.situation == "pre_launch" and prev.situation != "pre_launch" and self.liftoff_done

    # -- main entry point
    def feed(self, tel: Optional[Telemetry], ctx: Optional[dict] = None) -> list:
        self.ignoring = False
        if tel is None:
            return self._feed_none()
        self._none_feeds = 0
        if self._other_vessel(tel, ctx):
            return []
        if ctx and ctx.get("crew_count") is not None and self.liftoff_done:
            self.crew_start = max(self.crew_start or 0, int(ctx["crew_count"]))
        if self.prev is not None and self.liftoff_done and not self.over and self._jumped(tel):
            self._rebaseline(tel)          # same name but the numbers jumped: not the ship we were following
            self.ignoring = True
            return []
        if self.primary_name is None and self.liftoff_done and tel.vessel_name:
            self.primary_name = tel.vessel_name
        if self._is_new_launch(tel):
            self._clear()
            self.prev = None
            self.resets += 1
        out: list = []
        if self.prev is None:
            self._init_from(tel)
        elif not self.over:
            self._detect(tel, out)
        self.prev = tel
        self.recent.append((tel.speed, tel.g_force))
        return out

    # -- following the right vessel
    def _jumped(self, tel: Telemetry) -> bool:
        """Position that no real ship could have moved to since the last snapshot (another vessel)."""
        p = self.prev
        if tel.t < p.t - 1.0 or tel.situation == "pre_launch":     # a revert or a return to the pad is a new launch
            return False
        dt = max(tel.t - p.t, 0.1)
        return abs(tel.mean_altitude - p.mean_altitude) > 3000.0 + 2.0 * (p.speed + tel.speed) * dt

    def _rebaseline(self, tel: Telemetry) -> None:
        """Carry on from this snapshot without announcing anything (the flight itself is unchanged)."""
        self.prev = tel
        self.recent.clear()
        self.recent.append((tel.speed, tel.g_force))
        self.burn_start = self.cut_since = self.orbit_since = self.tumble_since = None
        atm = self._atm(tel)
        self.above_atm = atm > 0 and tel.mean_altitude >= atm
        self.switches += 1

    def _other_vessel(self, tel: Telemetry, ctx: Optional[dict]) -> bool:
        """True if this snapshot belongs to some other vessel than the one flown (for example a discarded
        stage that KSP made the active vessel for a moment), so it must not be read as our ship landing or
        crashing. Such snapshots are ignored. They are adopted as "the ship" only if the vessel keeps
        flying for a few seconds and is not debris and not an empty craft after a crewed flight (then the
        capsule itself became a new vessel). When the original name comes back, we resume silently."""
        if not self.liftoff_done or self.over or self.primary_name is None or not tel.vessel_name:
            return False
        if self.prev is not None and tel.t < self.prev.t - 1.0:    # a revert: the new-launch rule handles it
            return False
        if tel.vessel_name == self.primary_name:
            if self.foreign_feeds:
                self.foreign_feeds = 0
                self._rebaseline(tel)       # back on our ship: no events for the gap
                self.ignoring = True
                return True
            return False
        self.foreign_feeds += 1
        self.ignoring = True
        ctx = ctx or {}
        debris = ctx.get("vessel_type") == "debris" or tel.vessel_name.endswith(" Debris")
        empty = bool(self.crew_start) and ctx.get("crew_count") == 0
        if (self.foreign_feeds >= self.cfg.vessel_switch_feeds and tel.situation in IN_FLIGHT
                and not debris and not empty):
            log.info("Following %r instead of %r from now on", tel.vessel_name, self.primary_name)
            self.primary_name = tel.vessel_name
            self.foreign_feeds = 0
            self._rebaseline(tel)
        return True

    def _init_from(self, tel: Telemetry) -> None:
        """First snapshot of a flight. If we join a flight already in progress, do not announce
        things that clearly happened before we started watching."""
        if tel.situation in IN_FLIGHT:
            self.liftoff_done = True
            self.t0 = tel.t
        atm = self._atm(tel)
        self.above_atm = atm > 0 and tel.mean_altitude >= atm
        if self.liftoff_done and tel.periapsis_altitude > self._orbit_threshold(tel) and tel.situation != "escaping":
            self.orbit_done = True

    # -- vessel gone
    def _feed_none(self) -> list:
        self._none_feeds += 1
        out: list = []
        p = self.prev
        if (self._none_feeds == self.cfg.vessel_lost_feeds and p is not None
                and self.liftoff_done and not self.over):
            self.over = True
            nums = {"altitude_km": _km(p.mean_altitude), "speed_ms": round(p.speed),
                    "last_situation": p.situation}
            if p.situation in ("flying", "sub_orbital"):
                self._emit(out, "crash", p.t,
                           f"Vessel lost at {_dist(p.mean_altitude)}, last speed {p.speed:.0f} m/s", nums, gap=0)
            else:
                self._emit(out, "flight_over", p.t,
                           f"Flight over: vessel no longer available (last seen {p.situation.replace('_', ' ')})",
                           nums, gap=0)
        return out

    # -- the rules
    def _detect(self, tel: Telemetry, out: list) -> None:
        cfg, prev, ts = self.cfg, self.prev, tel.t
        alt = tel.mean_altitude
        atm = self._atm(tel)

        # Liftoff: leaves the pad, or rising under power while still reading as pre-launch / flying.
        if not self.liftoff_done:
            left_pad = prev.situation == "pre_launch" and tel.situation in IN_FLIGHT
            rising = (tel.situation in ("pre_launch", "flying") and tel.throttle > 0
                      and tel.vertical_speed > cfg.liftoff_min_vspeed_ms)
            if left_pad or rising:
                self.liftoff_done = True
                self.t0 = ts
                self._emit(out, "liftoff", ts, "Liftoff",
                           {"vessel": tel.vessel_name, "body": tel.body, "altitude_m": round(alt)}, gap=0)
        if not self.liftoff_done:
            return

        # Staging: the KSP stage number went down. Igniting on the pad is not staging.
        if tel.current_stage < prev.current_stage and tel.situation != "pre_launch":
            self.last_stage_ts = ts
            self._emit(out, "staging", ts,
                       f"Staging: stage {prev.current_stage} to {tel.current_stage} at {_dist(alt)}",
                       {"from_stage": prev.current_stage, "to_stage": tel.current_stage,
                        "altitude_km": _km(alt), "speed_ms": round(tel.speed)})

        # Max-Q: once per ascent, in the atmosphere, when Q is 10% below its peak.
        in_atm = atm > 0 and alt < atm and tel.atmosphere_density > 0
        if not self.maxq_done and in_atm:
            if tel.dynamic_pressure > self.peak_q:
                self.peak_q, self.peak_q_alt = tel.dynamic_pressure, alt
            elif (self.peak_q >= cfg.maxq_min_pa
                  and tel.dynamic_pressure <= self.peak_q * (1.0 - cfg.maxq_drop_fraction)):
                if self._emit(out, "max_q", ts,
                              f"Max-Q: {self.peak_q / 1000:.1f} kPa at {_dist(self.peak_q_alt)}",
                              {"q_kpa": round(self.peak_q / 1000, 1), "altitude_km": _km(self.peak_q_alt),
                               "speed_ms": round(tel.speed)}):
                    self.maxq_done = True

        # Engine cutoff: MECO the first time, SECO the second time. Later cutoffs are not announced.
        powered = tel.throttle >= 0.02 and tel.available_thrust > 0
        if powered:
            if self.burn_start is None:
                self.burn_start = ts
            self.cut_since = None
        elif self.burn_start is not None:
            if self.last_stage_ts is not None and ts - self.last_stage_ts < cfg.stage_grace_s:
                self.cut_since = None             # the gap between two stages
            elif self.cut_since is None:
                self.cut_since = ts
            elif ts - self.cut_since >= cfg.cutoff_hold_s:
                burn_len = self.cut_since - self.burn_start
                self.burn_start = None
                self.cut_since = None
                if burn_len >= cfg.cutoff_min_burn_s and tel.situation in IN_FLIGHT:
                    self.cutoffs += 1
                    nums = {"altitude_km": _km(alt), "speed_ms": round(tel.speed),
                            "apoapsis_km": _km(tel.apoapsis_altitude), "periapsis_km": _km(tel.periapsis_altitude),
                            "burn_seconds": round(burn_len)}
                    if self.cutoffs == 1:
                        self._emit(out, "meco", ts, f"MECO: main engine cutoff at {_dist(alt)}, "
                                   f"{tel.speed:.0f} m/s", nums, gap=0)
                    elif self.cutoffs == 2:
                        self._emit(out, "seco", ts, f"SECO: second engine cutoff at {_dist(alt)}, apoapsis "
                                   f"{_dist(tel.apoapsis_altitude)}, periapsis {_dist(tel.periapsis_altitude)}",
                                   nums, gap=0)

        # Low fuel: the current stage's fuel (else the vessel total), once per stage.
        if tel.situation in IN_FLIGHT:
            pct, stage_label = None, None
            for number, p in tel.stage_fuels:
                if number == tel.current_stage:
                    pct, stage_label = p, tel.current_stage
            if pct is None and (tel.stage_fuels or tel.liquid_fuel_pct > 0):
                pct = tel.liquid_fuel_pct         # no entry for this stage: use the vessel total
            if (pct is not None and pct < cfg.low_fuel_pct
                    and tel.current_stage not in self.low_fuel_stages):
                caption = (f"Low fuel: stage {stage_label} at {pct:.1f}%" if stage_label is not None
                           else f"Low fuel: {pct:.1f}% remaining")
                if self._emit(out, "low_fuel", ts, caption,
                              {"fuel_pct": round(pct, 1), "stage": tel.current_stage,
                               "altitude_km": _km(alt)}, gap=cfg.low_fuel_gap_s):
                    self.low_fuel_stages.add(tel.current_stage)

        # Orbit: periapsis above the atmosphere and staying there. Apoapsis alone never counts.
        if not self.orbit_done and tel.situation in ("flying", "sub_orbital", "orbiting"):
            if tel.periapsis_altitude > self._orbit_threshold(tel):
                if self.orbit_since is None:
                    self.orbit_since = ts
                elif ts - self.orbit_since >= cfg.orbit_hold_s:
                    self.orbit_done = True
                    self._emit(out, "orbit_achieved", ts,
                               f"Orbit achieved: {_dist(tel.apoapsis_altitude)} x {_dist(tel.periapsis_altitude)}",
                               {"apoapsis_km": _km(tel.apoapsis_altitude),
                                "periapsis_km": _km(tel.periapsis_altitude), "body": tel.body}, gap=0)
            else:
                self.orbit_since = None

        # Leaving atmosphere / reentry: crossing the atmosphere depth (with a little hysteresis).
        if tel.body != prev.body or tel.atmosphere_depth != prev.atmosphere_depth:
            self.above_atm = atm > 0 and alt >= atm       # new body: re-baseline, announce nothing
        elif atm > 0:
            if not self.above_atm and alt >= atm:
                self.above_atm = True
                self._emit(out, "leaving_atmosphere", ts,
                           f"Leaving atmosphere: {_dist(atm)} at {tel.speed:.0f} m/s",
                           {"altitude_km": _km(atm), "speed_ms": round(tel.speed)})
            elif self.above_atm and alt < atm - cfg.atmosphere_margin_m:
                self.above_atm = False
                self._emit(out, "reentry", ts,
                           f"Reentry: descending through {_dist(atm)} at {tel.speed:.0f} m/s",
                           {"altitude_km": _km(atm), "speed_ms": round(tel.speed),
                            "vertical_speed_ms": round(tel.vertical_speed)})

        # Tumble: spinning fast for a moment. Must calm down before it can be announced again.
        if tel.situation in IN_FLIGHT:
            if tel.angular_speed >= cfg.tumble_rad_s:
                if self.tumble_since is None:
                    self.tumble_since = ts
                if self.tumble_armed and ts - self.tumble_since >= cfg.tumble_hold_s:
                    if self._emit(out, "tumble", ts, f"Tumble: spinning at {tel.angular_speed * 57.2958:.0f} deg/s",
                                  {"rate_deg_s": round(tel.angular_speed * 57.2958),
                                   "altitude_km": _km(alt)}, gap=cfg.tumble_gap_s):
                        self.tumble_armed = False
            else:
                self.tumble_since = None
                if tel.angular_speed < cfg.tumble_rad_s * 0.5:
                    self.tumble_armed = True

        # Crash or touchdown: reached the ground or water after flying.
        if tel.situation in ON_GROUND and prev.situation not in ON_GROUND:
            speed = max(s for s, _ in self.recent)
            g = max(g for _, g in self.recent)
            nums = {"impact_speed_ms": round(speed), "peak_g": round(g, 1), "body": tel.body}
            if speed >= cfg.crash_speed_ms or g >= cfg.crash_g:
                self._emit(out, "crash", ts, f"Crash: hard impact at {speed:.0f} m/s, {g:.1f} g", nums, gap=0)
            else:
                word = "Splashdown" if tel.situation == "splashed" else "Touchdown"
                self._emit(out, "flight_over", ts, f"{word} on {tel.body} at {speed:.1f} m/s", nums, gap=0)
            self.over = True


# ---------------------------------------------------------------- mission log

class MissionMonitor:
    """One detector plus the in-memory mission log. Thread-safe, so API calls (which run in a
    thread pool) and the 10 Hz loop can both touch it. The log is cleared on a new launch."""

    def __init__(self, cfg: Optional[EventConfig] = None, rng=None):
        from .ambient import AmbientDetector      # imported here: ambient.py imports this module
        self.detector = EventDetector(cfg)
        self.ambient = AmbientDetector(self.detector.cfg, rng, met_fn=self.detector._met)
        self._lock = threading.Lock()
        self.entries: list = []
        self.epoch = 0
        self.rev = 0            # bumps whenever an entry is added or changed (a radio line arrives)
        self._next_id = 1

    def _clear_log(self) -> None:
        self.entries = []
        self.epoch += 1
        self.rev += 1

    def process(self, tel: Optional[Telemetry], ctx: Optional[dict] = None, allow_chatter: bool = True) -> list:
        """Feed one snapshot (and the mission briefing, if there is one). Returns the new log entries."""
        with self._lock:
            before, switched = self.detector.resets, self.detector.switches
            events = self.detector.feed(tel, ctx)
            if self.detector.resets != before:
                self._clear_log()
                self.ambient.reset()
            det = self.detector
            if det.switches != switched:           # another vessel came and went: restart the baselines quietly
                self.ambient.prev = None
                self.ambient.doomed = False
            if not det.ignoring:                   # a snapshot of some other vessel says nothing about this flight
                events = events + self.ambient.feed(
                    tel, ctx, in_flight=det.liftoff_done and not det.over, over=det.over,
                    other_events=events, allow_chatter=allow_chatter)
            added = []
            fast = is_fast(tel)          # moving fast: a spoken line would be stale (see stale.py)
            for ev in events:
                d = ev.to_dict()
                d["fast"] = fast
                d["id"] = self._next_id
                self._next_id += 1
                self.rev += 1
                d["rev"] = self.rev
                d["callout"] = None     # the radio line (Phase 3) is attached later
                self.entries.append(d)
                added.append(dict(d))
            return added

    def update_callout(self, entry_id: int, epoch: int, callout: dict) -> Optional[dict]:
        """Attach the radio-line result to an entry. Ignored if a new launch already cleared it."""
        with self._lock:
            if epoch != self.epoch:
                return None
            for e in self.entries:
                if e["id"] == entry_id:
                    self.rev += 1
                    e["rev"] = self.rev
                    e["callout"] = callout
                    return dict(e)
        return None

    def reset(self) -> None:
        """Mock restart, scenario change, mode change: forget the flight and empty the log."""
        with self._lock:
            self.detector.reset()
            self.ambient.reset()
            self._clear_log()

    def recent_captions(self, before_id: int, n: int = 5) -> tuple:
        """Captions of the last few log entries before `before_id` (what just happened), for the AI."""
        with self._lock:
            older = [e["caption"] for e in self.entries if e["id"] < before_id and e["type"] != "chatter"]
        return tuple(older[-n:])

    def read(self, seen_epoch: Optional[int], last_rev: int) -> tuple:
        """(epoch, rev, entries that are new or changed since `last_rev`).
        A different epoch means a new flight: everything is returned and the caller starts over."""
        with self._lock:
            if seen_epoch != self.epoch:
                last_rev = 0
            return self.epoch, self.rev, [dict(e) for e in self.entries if e["rev"] > last_rev]
