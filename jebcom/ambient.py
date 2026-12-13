"""Ambient events: the things a real mission controller would also remark on, beyond the core flight
events. Pure Python (no kRPC, no LLM). Fed one telemetry snapshot plus the slow mission briefing
(`context.py`) at a time.

  * pad_intro            on the pad: the vehicle's size and mass and who is aboard (once per flight)
  * target_set / target_changed / target_cleared
  * soi_change           entering another world's sphere of influence
  * altitude_milestone   first time up through 10, 25, 50, 100, 250, 500 km (configurable)
  * apoapsis_clear       apoapsis rises above the atmosphere
  * low_power            electric charge low
  * high_g               a hard g-load
  * crew_change          fewer crew aboard than before
  * docked / escape
  * chatter              an unprompted remark when nothing has happened for a while

Starting up in the middle of a flight announces nothing that clearly happened before we were watching.
"""
from __future__ import annotations

import random
from collections import deque
from typing import Callable, Optional

from .context import crew_line, log_summary
from .events import IN_FLIGHT, Event, EventConfig, _dist, _km
from .lore import Lore


# While a crash is coming, these are the only ambient lines worth saying.
_CRITICAL = ("impact_imminent", "high_g", "crew_change")


def _clock(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 60} min {s % 60} s" if s >= 60 else f"{s} s"


class AmbientDetector:
    def __init__(self, cfg: Optional[EventConfig] = None, rng: Optional[random.Random] = None,
                 met_fn: Optional[Callable[[float], Optional[float]]] = None, lore: Optional[Lore] = None):
        self.cfg = cfg or EventConfig()
        self.lore = lore or Lore()
        self.rng = rng or random.Random()
        self.met_fn = met_fn or (lambda ts: None)
        self.reset()

    def reset(self) -> None:
        self.prev = None
        self.body = None
        self.milestones_done: set = set()
        self.apo_done = False
        self.pad_intro_done = False
        self.target = None                      # (kind, name) or None once the first briefing is seen
        self.target_seen = False
        self.crew_count: Optional[int] = None
        self.power_armed = True
        self.g_armed = True
        self.last_activity: Optional[float] = None
        self.next_at: Optional[float] = None
        self.pad_chatter = 0
        self.recent_angles: deque = deque(maxlen=2)
        self._last_emit: dict = {}
        self.doomed = False                     # falling toward the ground too fast: only critical lines now
        self.science_n: Optional[int] = None
        self.approach_armed = True
        self.angle_last: dict = {}              # chatter angle -> time it was last used
        self.angle_count: dict = {}             # chatter angle -> times used this flight
        self.lore_used: set = set()             # lore lines already told this flight

    # ---- helpers
    def _emit(self, out: list, etype: str, ts: float, caption: str, numbers: dict, gap: float = 3.0) -> bool:
        last = self._last_emit.get(etype)
        if last is not None and ts - last < gap:
            return False
        self._last_emit[etype] = ts
        out.append(Event(etype, ts, caption, numbers, self.met_fn(ts)))
        return True

    # ---- the main entry point
    def feed(self, tel, ctx: Optional[dict], in_flight: bool, over: bool, other_events: list,
             allow_chatter: bool = True) -> list:
        out: list = []
        if tel is None or over:
            return out
        ts, cfg, prev = tel.t, self.cfg, self.prev
        ctx = ctx or {}
        if prev is None:
            self._baseline(tel, ctx)
        else:
            self._detect(out, tel, prev, ctx, in_flight)
            if self.doomed:          # a ship about to hit the ground: nothing but the critical things
                out[:] = [e for e in out if e.type in _CRITICAL]
        self.prev = tel
        activity = bool(other_events) or bool(out)
        self._maybe_chatter(out, tel, ctx, in_flight, activity, allow_chatter)
        return out

    def _baseline(self, tel, ctx: dict) -> None:
        self.body = tel.body
        self.science_n = ctx.get("science_ready") if ctx else None       # data already held is not news
        self.milestones_done = {m for m in self.cfg.milestones_m if tel.mean_altitude >= m}
        atm = tel.atmosphere_depth
        self.apo_done = atm > 0 and tel.apoapsis_altitude > atm and tel.situation != "pre_launch"
        if tel.situation != "pre_launch":
            self.pad_intro_done = True          # joined mid-flight: there is no pad to introduce

    def _detect(self, out: list, tel, prev, ctx: dict, in_flight: bool) -> None:
        cfg, ts = self.cfg, tel.t

        # pad introduction
        if (not self.pad_intro_done and tel.situation == "pre_launch" and ctx.get("vessel_name")
                and (ctx.get("mass_t") is not None or ctx.get("crew"))):
            self.pad_intro_done = True
            bits = [ctx["vessel_name"]]
            nums: dict = {"vessel": ctx["vessel_name"]}
            if ctx.get("mass_t") is not None:
                bits.append(f"{ctx['mass_t']:.1f} t")
                nums["mass_t"] = ctx["mass_t"]
            if ctx.get("length_m") is not None:
                bits.append(f"{ctx['length_m']:.0f} m tall")
                nums["length_m"] = ctx["length_m"]
            crew = ctx.get("crew") or []
            bits.append(f"{len(crew)} crew" if crew else "unmanned")
            if crew:
                nums["crew"] = [{"name": c["name"], "role": c.get("role", ""), "stars": c.get("stars", 0),
                                 "quirks": c.get("quirks", []), "veteran": c.get("veteran", False),
                                 "badass": c.get("badass", False)} for c in crew][:4]
            if ctx.get("twr") is not None:
                nums["twr"] = ctx["twr"]
            self._emit(out, "pad_intro", ts, "On the pad: " + ", ".join(bits), nums, gap=0)

        # targets: read only (we never set one)
        if ctx:
            now = (ctx.get("target_kind"), ctx.get("target_name")) if ctx.get("target_name") else None
            if not self.target_seen:
                self.target, self.target_seen = now, True        # whatever is targeted at start is not news
            elif now != self.target:
                old, self.target = self.target, now
                if now and not old:
                    self._emit(out, "target_set", ts, f"Target set: {now[1]}",
                               {"target": now[1], "kind": now[0]}, gap=0)
                elif now and old:
                    self._emit(out, "target_changed", ts, f"Target changed: {old[1]} to {now[1]}",
                               {"target": now[1], "kind": now[0], "previous": old[1]}, gap=0)
                else:
                    self._emit(out, "target_cleared", ts, f"Target cleared (was {old[1]})",
                               {"previous": old[1]}, gap=0)

        # a new world
        if tel.body != self.body:
            old_body, self.body = self.body, tel.body
            nums = {"body": tel.body, "from_body": old_body}
            if ctx.get("body") == tel.body and ctx.get("gravity") is not None:
                nums["gravity_ms2"] = ctx["gravity"]
            self._emit(out, "soi_change", ts, f"Entering {tel.body}'s sphere of influence", nums, gap=0)
            self.milestones_done = {m for m in cfg.milestones_m if tel.mean_altitude >= m}
            self.apo_done = False

        if in_flight:
            # altitude milestones, going up, once each
            if tel.vertical_speed > 0:
                crossed = [m for m in cfg.milestones_m
                           if m not in self.milestones_done and prev.mean_altitude < m <= tel.mean_altitude]
                if crossed:
                    self.milestones_done.update(crossed)
                    top = max(crossed)
                    self._emit(out, "altitude_milestone", ts, f"Altitude milestone: {top / 1000:.0f} km",
                               {"altitude_km": round(top / 1000, 1), "speed_ms": round(tel.speed)}, gap=0)

            # apoapsis above the atmosphere
            atm = tel.atmosphere_depth
            if (not self.apo_done and atm > 0 and tel.apoapsis_altitude > atm >= prev.apoapsis_altitude
                    and tel.situation in ("flying", "sub_orbital")):
                self.apo_done = True
                self._emit(out, "apoapsis_clear", ts,
                           f"Apoapsis above the atmosphere: {_dist(tel.apoapsis_altitude)}",
                           {"apoapsis_km": _km(tel.apoapsis_altitude), "altitude_km": _km(tel.mean_altitude)}, gap=0)

            # a hard g-load
            if tel.g_force >= cfg.high_g and self.g_armed:
                if self._emit(out, "high_g", ts, f"High g-load: {tel.g_force:.1f} g",
                              {"g": round(tel.g_force, 1), "altitude_km": _km(tel.mean_altitude)},
                              gap=cfg.high_g_gap_s):
                    self.g_armed = False
            elif tel.g_force < cfg.high_g_rearm:
                self.g_armed = True

            # crew count dropping
            if ctx and ctx.get("crew_count") is not None:
                n = ctx["crew_count"]
                if self.crew_count is not None and n < self.crew_count:
                    self._emit(out, "crew_change", ts, f"Crew aboard changed: {self.crew_count} to {n}",
                               {"crew_before": self.crew_count, "crew_now": n}, gap=0)
                self.crew_count = n

            # docking and escape
            if tel.situation == "docked" and prev.situation != "docked":
                self._emit(out, "docked", ts, f"Docked: {tel.vessel_name}", {"vessel": tel.vessel_name}, gap=0)
            if tel.situation == "escaping" and prev.situation != "escaping":
                self._emit(out, "escape", ts, f"On an escape trajectory from {tel.body}",
                           {"body": tel.body, "speed_ms": round(tel.speed)}, gap=0)

        # crash awareness: still falling hard this close to the ground, on a path that ends underground
        falling = (tel.situation in ("flying", "sub_orbital") and tel.periapsis_altitude < 0
                   and tel.vertical_speed <= -cfg.impact_vspeed_ms
                   and 1.0 < tel.surface_altitude <= cfg.impact_alt_m)
        if falling and not self.doomed:
            self.doomed = True
            self._emit(out, "impact_imminent", ts, f"Impact imminent: descending at {-tel.vertical_speed:.0f} m/s, "
                       f"{_dist(tel.surface_altitude)} above the ground",
                       {"descent_ms": round(-tel.vertical_speed), "height_m": round(tel.surface_altitude)}, gap=0)
        elif self.doomed and (tel.vertical_speed > -40 or tel.situation not in ("flying", "sub_orbital")):
            self.doomed = False               # a parachute (or an engine) caught it

        # science: experiments that hold data (read about every 2 s)
        if ctx and ctx.get("science_ready") is not None:
            n, titles = int(ctx["science_ready"]), ctx.get("science_titles") or []
            if self.science_n is not None and n > self.science_n:
                what = ", ".join(titles[:3]) if titles else f"{n} experiments"
                self._emit(out, "science_data", ts, f"Science data collected: {what}",
                           {"experiments_with_data": n, "titles": titles[:3]}, gap=0)
            elif self.science_n is not None and n < self.science_n:
                self._emit(out, "science_cleared", ts, f"Experiment data cleared (sent, dumped or reset): "
                           f"{n} still hold data", {"experiments_with_data": n}, gap=0)
            self.science_n = n

        # docking: closing on a targeted vessel (distance read only)
        dist = ctx.get("target_distance_m") if ctx else None
        if dist is not None:
            if dist <= cfg.approach_m and self.approach_armed:
                self.approach_armed = False
                self._emit(out, "close_approach", ts, f"Closing on {ctx.get('target_name', 'the target')}: {dist:.0f} m",
                           {"target": ctx.get("target_name", ""), "distance_m": round(dist)}, gap=0)
            elif dist > cfg.approach_m * 2.5:
                self.approach_armed = True

        # electric charge (briefing is read about every 2 s)
        pct = ctx.get("electric_pct") if ctx else None
        if pct is not None:
            if pct < cfg.low_power_pct and self.power_armed:
                self.power_armed = False
                self._emit(out, "low_power", ts, f"Low electric charge: {pct:.0f}%", {"electric_pct": round(pct)}, gap=0)
            elif pct > cfg.low_power_rearm_pct:
                self.power_armed = True

    # ---- idle chatter
    def _angles(self, tel, ctx: dict, on_pad: bool) -> dict:
        """{angle: (caption, numbers)} for everything we have facts about right now."""
        a: dict = {}
        crew = ctx.get("crew") or []
        if crew:
            a["crew"] = ("Crew: " + "; ".join(crew_line(c) for c in crew[:3]),
                         {"crew": [{"name": c["name"], "role": c.get("role", ""), "stars": c.get("stars", 0),
                                    "quirks": c.get("quirks", []), "veteran": c.get("veteran", False),
                                    "badass": c.get("badass", False)} for c in crew[:3]]})
            hist = [c for c in crew if c.get("log")]
            if hist:
                c = self.rng.choice(hist)
                a["history"] = (f"Crew history: {c['name']}: {log_summary(c)}",
                                {"name": c["name"], "log": [f"{k} {t}" for k, t in c["log"][:6]]})
        if ctx.get("mass_t") is not None or ctx.get("length_m") is not None:
            bits, nums = [ctx.get("vessel_name", "Vehicle")], {}
            for key, fmt in (("mass_t", "{:.1f} t"), ("length_m", "{:.0f} m long"), ("width_m", "{:.1f} m wide")):
                if ctx.get(key) is not None:
                    bits.append(fmt.format(ctx[key]))
                    nums[key] = ctx[key]
            for key, word in (("stages", "stages"), ("parts", "parts"), ("engines", "engines")):
                if ctx.get(key):
                    bits.append(f"{ctx[key]} {word}")
                    nums[key] = ctx[key]
            a["vehicle"] = ("Vehicle: " + ", ".join(bits), nums)
        if ctx.get("target_name"):
            a["target"] = (f"Target: {ctx['target_name']}", {"target": ctx["target_name"], "kind": ctx.get("target_kind", "")})
        if ctx.get("body") and ctx.get("gravity") is not None:
            nums = {"body": ctx["body"], "gravity_ms2": ctx["gravity"]}
            cap = f"Location: {ctx['body']}, surface gravity {ctx['gravity']:.2f} m/s2"
            if ctx.get("atmosphere_km"):
                nums["atmosphere_km"] = ctx["atmosphere_km"]
            a["world"] = (cap, nums)
        if not on_pad:
            a["status"] = (
                f"Status: {_dist(tel.mean_altitude)}, {tel.speed:.0f} m/s, apoapsis {_dist(tel.apoapsis_altitude)}, "
                f"periapsis {_dist(tel.periapsis_altitude)}",
                {"altitude_km": _km(tel.mean_altitude), "speed_ms": round(tel.speed),
                 "apoapsis_km": _km(tel.apoapsis_altitude), "periapsis_km": _km(tel.periapsis_altitude)})
            fuel = next((p for n, p in tel.stage_fuels if n == tel.current_stage), None)
            if fuel is None and (tel.stage_fuels or tel.liquid_fuel_pct > 0):
                fuel = tel.liquid_fuel_pct
            if fuel is not None:
                nums = {"fuel_pct": round(fuel), "stage": tel.current_stage}
                cap = f"Propellant: {fuel:.0f}% in stage {tel.current_stage}"
                if ctx.get("delta_v") is not None:
                    nums["delta_v_ms"] = ctx["delta_v"]
                    cap += f", {ctx['delta_v']:.0f} m/s of delta-v left"
                a["propulsion"] = (cap, nums)
            met = self.met_fn(tel.t)
            if met is not None and met >= 30:
                a["time"] = (f"Mission time: {_clock(met)}", {"minutes": int(met // 60), "seconds": int(met % 60)})
        if ctx.get("electric_pct") is not None:
            a["power"] = (f"Electric charge: {ctx['electric_pct']:.0f}%", {"electric_pct": round(ctx["electric_pct"])})
        notes = self.lore.part_notes(ctx.get("part_titles") or [], self.lore_used)
        if notes:
            title, line = self.rng.choice(notes)
            a["parts"] = (f"Part on board: {title}. Background: {line}", {"part": title, "lore": line})
        world = ctx.get("target_name") if ctx.get("target_kind") == "body" else ctx.get("body")
        wline = self.lore.world_note(world) if world else None
        if wline and wline not in self.lore_used:
            a["lore"] = (f"About {world}: {wline}", {"world": world, "lore": wline})
        return a

    # How often a remark on each subject may come back. Nothing the crew already knows is repeated:
    # the size and weight of the vehicle, for instance, is mentioned once per flight at most.
    _WEIGHTS = {"crew": 2, "history": 1, "vehicle": 1, "target": 2, "world": 1, "status": 2, "propulsion": 1,
                "time": 1, "power": 1, "parts": 4, "lore": 3}
    _COOLDOWN_S = {"crew": 420, "history": 600, "target": 480, "world": 600, "status": 300, "propulsion": 360,
                   "time": 600, "power": 600, "parts": 240, "lore": 420}
    _MAX_USES = {"vehicle": 1, "world": 2, "target": 2, "history": 2, "time": 3, "power": 2, "crew": 3}

    def _angle_ready(self, angle: str, ts: float) -> bool:
        if self.angle_count.get(angle, 0) >= self._MAX_USES.get(angle, 99):
            return False
        last = self.angle_last.get(angle)
        return last is None or ts - last >= self._COOLDOWN_S.get(angle, 300)

    def _calm(self, tel, ctx: dict) -> bool:
        """A quiet moment for a casual remark: no burn, no spin, no hard g, no fast climb or fall through the
        air, no crash coming, no docking approach. (Orbiting or drifting slowly is calm.)"""
        if self.doomed or tel.throttle >= 0.05 or tel.angular_speed >= 0.5 or tel.g_force >= 2.5:
            return False
        if (tel.situation in IN_FLIGHT and abs(tel.vertical_speed) >= 60 and tel.atmosphere_depth > 0
                and tel.mean_altitude < tel.atmosphere_depth):
            return False
        dist = ctx.get("target_distance_m")
        return dist is None or dist >= 5000.0

    def _maybe_chatter(self, out: list, tel, ctx: dict, in_flight: bool, activity: bool, allow: bool) -> None:
        cfg, ts = self.cfg, tel.t
        if activity or not allow or not cfg.chatter or self.last_activity is None:
            self.last_activity = ts
            self.next_at = None
            if activity or not allow or not cfg.chatter:
                return
        if self.next_at is None:
            self.next_at = self.last_activity + self.rng.uniform(cfg.chatter_min_s, cfg.chatter_max_s)
        if ts < self.next_at:
            return
        on_pad = tel.situation == "pre_launch"
        if on_pad and self.pad_chatter >= cfg.chatter_pad_max:
            return
        if not on_pad and tel.situation not in IN_FLIGHT:
            return
        if not self._calm(tel, ctx):
            self.next_at = ts + 10.0          # busy: ask again shortly
            return
        angles = {k: v for k, v in self._angles(tel, ctx, on_pad).items() if self._angle_ready(k, ts)}
        pool = [k for k in angles if k not in self.recent_angles] or list(angles)
        if not pool:
            self.next_at = ts + 15.0
            return
        angle = self.rng.choices(pool, weights=[self._WEIGHTS.get(k, 1) for k in pool])[0]
        caption, numbers = angles[angle]
        numbers = dict(numbers, angle=angle)
        self.angle_last[angle] = ts
        self.angle_count[angle] = self.angle_count.get(angle, 0) + 1
        if "lore" in numbers:
            self.lore_used.add(numbers["lore"])
        self.recent_angles.append(angle)
        if on_pad:
            self.pad_chatter += 1
        out.append(Event("chatter", ts, caption, numbers, self.met_fn(ts)))
        self.last_activity, self.next_at = ts, None
