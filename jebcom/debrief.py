"""Phase 5: the mission debrief.

When a flight ends (landing, splashdown, crash, crew lost, a stable orbit held for a while, or the
"End flight" button) mission control gives a short spoken debrief. Only real data goes in:

  * `FlightStats` records the peaks in plain code (never by the AI),
  * `DebriefManager` decides when the flight is over and freezes a facts packet,
  * `generate` asks the AI for a verdict plus a short spoken text and runs it through the same
    number / unit / name checks as the callouts; anything that fails (or no AI at all) falls back to
    `template_debrief`, which is built from the numbers alone,
  * `MissionStore` saves the flight log plus the debrief under missions/ as a dated .json and .md file.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from .callouts import DEFAULT_PERSONA, PERSONAS, _digit_numbers, validate_line

log = logging.getLogger("jebcom.debrief")

IN_FLIGHT = ("flying", "sub_orbital", "orbiting", "escaping")
ON_GROUND = ("landed", "splashed")

MIN_WORDS = 40              # a debrief shorter than this is under about 17 seconds spoken
MAX_WORDS = 110             # ...and longer than this is over about 45 seconds
VERDICT_MAX_WORDS = 8
DEBRIEF_MAX_TOKENS = 600    # room for a short JSON reply (and some thinking on models that do it)
DEBRIEF_MIN_TIMEOUT_S = 20.0
WORDS_PER_SECOND = 2.3      # Kokoro at speed 0.9, roughly
SENTENCE_GAP_S = 0.35

# Log entries worth telling the story with (the rest, such as chatter and milestones, are noise here).
MOMENT_TYPES = ("liftoff", "max_q", "staging", "meco", "seco", "orbit_achieved", "leaving_atmosphere", "reentry",
                "tumble", "high_g", "crew_change", "escape", "docked", "science_data", "impact_imminent",
                "crash", "flight_over")
MAX_NUMBERS = 8             # an AI debrief that quotes more numbers than this is reading out a list
MAX_MOMENTS = 12

OUTCOME_LABELS = {
    "orbit": "Reached orbit", "landed": "Landed", "splashed": "Splashed down", "crashed": "Crashed",
    "vessel_lost": "Vessel lost", "crew_lost": "Crew lost", "ended": "Flight ended",
}


# ---------------------------------------------------------------- small helpers

def _n(x: float) -> str:
    """12.0 -> "12", 85.24 -> "85.2" (the same rounding the numbers dict uses)."""
    return f"{x:.1f}".rstrip("0").rstrip(".")


def _i(x: float) -> str:
    return f"{int(round(x)):,}"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def time_text(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    h, rest = divmod(s, 3600)
    m, sec = divmod(rest, 60)
    parts = []
    if h:
        parts.append(_plural(h, "hour"))
    if m:
        parts.append(_plural(m, "minute"))
    if sec or not parts:
        parts.append(_plural(sec, "second"))
    return " ".join(parts)


def speech_seconds(text: str) -> float:
    """A rough length of the spoken text, for the 20 to 40 second goal."""
    words = len((text or "").split())
    sentences = max(1, len(re.findall(r"[.!?](?:\s|$)", text or "")))
    return words / WORDS_PER_SECOND + SENTENCE_GAP_S * (sentences - 1)


def first_name(full: str) -> str:
    word = (full or "").split(" ")[0]
    return "Jeb" if word.lower() == "jebediah" else word


def _join(names: list) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


# ---------------------------------------------------------------- the peaks, tracked in code

class FlightStats:
    """Peaks and last-known values for one flight. Fed the same snapshots as the detector."""

    def __init__(self, fallback_atmosphere_m: float = 70000.0):
        self.fallback_atmosphere_m = fallback_atmosphere_m
        self.reset()

    def reset(self) -> None:
        self.started = False
        self.t_start: Optional[float] = None
        self.t_last: Optional[float] = None
        self.vessel = ""
        self.vessel_type = ""
        self.body = ""
        self.situation = ""
        self.max_alt = 0.0
        self.max_speed = 0.0
        self.max_g = 0.0
        self.max_q = 0.0
        self.max_q_alt = 0.0
        self.max_apo: Optional[float] = None
        self.last_apo: Optional[float] = None
        self.last_peri: Optional[float] = None
        self.fuel_pct: Optional[float] = None
        self.delta_v: Optional[float] = None
        self.stages: Optional[int] = None
        self.crew: list = []                 # [{"name", "role"}] (the fullest list seen)
        self.crew_now: Optional[int] = None
        self.vessel_gone = False             # the vessel disappeared after a crash

    def _feed_ctx(self, ctx: Optional[dict]) -> None:
        if not ctx:
            return
        crew = [{"name": c.get("name", ""), "role": c.get("role", "")} for c in (ctx.get("crew") or [])
                if c.get("name")]
        if crew and len(crew) >= len(self.crew):
            self.crew = crew
        if ctx.get("crew_count") is not None:
            self.crew_now = int(ctx["crew_count"])
        elif crew:
            self.crew_now = len(crew)
        self.vessel_type = ctx.get("vessel_type") or self.vessel_type
        if ctx.get("delta_v") is not None:
            self.delta_v = float(ctx["delta_v"])
        if ctx.get("stages"):
            self.stages = int(ctx["stages"])

    def feed(self, tel, ctx: Optional[dict] = None, primary: Optional[str] = None) -> None:
        """`primary` is the name of the vessel the detector is following; a snapshot (or briefing) of any
        other vessel, such as a discarded stage, is left out of the flight's numbers."""
        if primary and tel is not None and tel.vessel_name and tel.vessel_name != primary:
            return
        if primary and ctx and ctx.get("vessel_name") and ctx["vessel_name"] != primary:
            ctx = None
        self._feed_ctx(ctx)
        if tel is None:
            return
        self.vessel, self.body, self.situation = tel.vessel_name or self.vessel, tel.body or self.body, tel.situation
        if not self.started:
            if tel.situation == "pre_launch":
                return
            self.started = True
            self.t_start = tel.t
        self.t_last = tel.t
        self.max_alt = max(self.max_alt, tel.mean_altitude)
        self.max_speed = max(self.max_speed, tel.speed)
        self.max_g = max(self.max_g, tel.g_force)
        if tel.atmosphere_density > 0 and tel.dynamic_pressure > self.max_q:
            self.max_q, self.max_q_alt = tel.dynamic_pressure, tel.mean_altitude
        if tel.apoapsis_altitude is not None:
            self.max_apo = tel.apoapsis_altitude if self.max_apo is None else max(self.max_apo, tel.apoapsis_altitude)
        self.last_apo, self.last_peri = tel.apoapsis_altitude, tel.periapsis_altitude
        if tel.stage_fuels or tel.liquid_fuel_pct > 0:     # a craft with no fuel capacity has nothing "left"
            self.fuel_pct = tel.liquid_fuel_pct

    def flight_time(self) -> float:
        if self.t_start is None or self.t_last is None:
            return 0.0
        return max(0.0, self.t_last - self.t_start)

    def orbit_threshold(self, tel) -> float:
        return tel.atmosphere_depth if tel.atmosphere_depth > 0 else self.fallback_atmosphere_m


# ---------------------------------------------------------------- the facts packet

def key_moments(entries: list) -> list:
    """[{t_s, type, caption}] for the entries that tell the story, at most MAX_MOMENTS."""
    out = [{"t_s": None if e.get("met") is None else int(round(e["met"])), "type": e["type"],
            "caption": e["caption"]} for e in entries if e.get("type") in MOMENT_TYPES]
    if len(out) > MAX_MOMENTS:
        out = out[:MAX_MOMENTS // 2] + out[-(MAX_MOMENTS - MAX_MOMENTS // 2):]
    return out


def build_packet(stats: FlightStats, outcome: str, end_numbers: dict, entries: list, reason: str) -> dict:
    """Freeze everything the debrief may talk about. Every number is rounded the way it will be spoken."""
    crew = list(stats.crew)
    if not crew:
        crew_status = "unmanned"
    elif outcome == "crew_lost" or stats.crew_now == 0:
        crew_status = "lost"
    elif stats.crew_now is not None and stats.crew_now < len(crew):
        crew_status = "partial"
    elif outcome == "vessel_lost" or stats.vessel_gone:
        crew_status = "unknown"           # the ship vanished, so we cannot say what happened to them
    else:
        crew_status = "survived"
    types = [e.get("type") for e in entries]
    orbit = "orbit_achieved" in types
    ft = stats.flight_time()
    nums: dict = {
        "max_altitude_km": round(stats.max_alt / 1000, 1),
        "max_speed_ms": round(stats.max_speed),
        "max_g": round(stats.max_g, 1),
        "flight_time_s": round(ft),
        "flight_minutes": int(ft // 60),
        "flight_seconds": int(round(ft)) % 60,
        "stagings": types.count("staging"),
        "tumbles": types.count("tumble"),
    }
    if int(ft // 3600):
        nums["flight_hours"] = int(ft // 3600)
        nums["flight_minutes"] = int(ft % 3600 // 60)
    if stats.max_q > 0:
        nums["max_q_kpa"] = round(stats.max_q / 1000, 1)
        nums["max_q_altitude_km"] = round(stats.max_q_alt / 1000, 1)
    if stats.max_apo is not None and stats.max_apo > 0:
        nums["max_apoapsis_km"] = round(stats.max_apo / 1000, 1)
    if orbit and stats.last_apo is not None and stats.last_peri is not None:
        nums["orbit_apoapsis_km"] = round(stats.last_apo / 1000, 1)
        nums["orbit_periapsis_km"] = round(stats.last_peri / 1000, 1)
    if stats.fuel_pct is not None:
        nums["fuel_pct"] = round(stats.fuel_pct, 1)
    if stats.delta_v is not None:
        nums["delta_v_ms"] = round(stats.delta_v)
    if stats.stages:
        nums["stages"] = stats.stages
    if crew:
        nums["crew_count"] = len(crew)
    for key in ("impact_speed_ms", "peak_g", "altitude_km", "speed_ms"):
        if key in (end_numbers or {}) and isinstance(end_numbers[key], (int, float)):
            nums[{"altitude_km": "end_altitude_km", "speed_ms": "end_speed_ms",
                  "peak_g": "impact_g"}.get(key, key)] = end_numbers[key]
    return {
        "vessel": stats.vessel or "the vessel", "body": stats.body, "outcome": outcome,
        "outcome_label": OUTCOME_LABELS.get(outcome, "Flight ended"), "reason": reason,
        "orbit_achieved": orbit, "crew": crew, "crew_status": crew_status,
        "numbers": nums, "moments": key_moments(entries),
    }


def packet_caption(packet: dict) -> str:
    """One block of text with every fact in the packet: the 'caption' the number check compares against."""
    n = packet["numbers"]
    bits = [f"{packet['vessel']} at {packet['body']}: {packet['outcome_label']}."]
    bits.append(f"Flight time {time_text(n['flight_time_s'])}.")
    bits.append(f"Peak altitude {n['max_altitude_km']} km, top speed {n['max_speed_ms']} m/s, peak {n['max_g']} g.")
    if "max_q_kpa" in n:
        bits.append(f"Max Q {n['max_q_kpa']} kPa at {n['max_q_altitude_km']} km.")
    if "orbit_apoapsis_km" in n:
        bits.append(f"Orbit {n['orbit_apoapsis_km']} km by {n['orbit_periapsis_km']} km.")
    if "fuel_pct" in n:
        bits.append(f"Fuel left {n['fuel_pct']}%.")
    if "delta_v_ms" in n:
        bits.append(f"Delta-v left {n['delta_v_ms']} m/s.")
    bits += [m["caption"] for m in packet["moments"]]
    if packet.get("notes"):
        bits.append(packet["notes"])
    return " ".join(bits)


def known_names_text(packet: dict) -> str:
    return " ".join([packet["vessel"], packet["body"], " ".join(c["name"] for c in packet["crew"]),
                     " ".join(m["caption"] for m in packet["moments"]), packet.get("notes", "")])


def _moment_time(t: Optional[int]) -> str:
    return "pre-launch" if t is None else f"T+{t // 60:02d}:{t % 60:02d}"


# ---------------------------------------------------------------- the plain (no AI) debrief

def template_verdict(packet: dict) -> str:
    n, out, crew = packet["numbers"], packet["outcome"], packet["crew"]
    status = packet["crew_status"]
    if out == "crew_lost" or status == "lost":
        return "Crew lost"
    if out == "crashed":
        if status == "survived":
            who = first_name(crew[0]["name"]) + " survived" if len(crew) == 1 else "The crew survived"
            return f"{who}, the rocket did not"
        return "Rocket destroyed"
    if out == "vessel_lost":
        return "Vessel lost"
    if out == "orbit":
        if status == "partial":
            return "Orbit reached, with losses"
        smooth = n["max_g"] < 4 and n["tumbles"] == 0 and n.get("fuel_pct", 0) >= 10
        return "Textbook ascent" if smooth else "Orbit achieved"
    if out in ("landed", "splashed"):
        if packet["orbit_achieved"]:
            return "Orbit and back"
        return "Safe return" if crew else "Soft landing"
    return "Flight ended early"


def _highlights(packet: dict) -> list:
    n, out = packet["numbers"], packet["outcome"]
    found = []
    if n["tumbles"]:
        found.append("The ship went into a tumble during the flight, which is the mistake to fix first.")
    if n["max_g"] >= 4 and out != "crashed":
        found.append(f"The g-load peaked at {_n(n['max_g'])} g, which is hard on the crew.")
    if out == "orbit" or packet["orbit_achieved"]:
        if n.get("fuel_pct") is not None:
            if n["fuel_pct"] < 10:
                found.append("The fuel margin was thin, so plan a little more fuel next time.")
            elif n["fuel_pct"] >= 40:
                found.append("There was plenty of fuel left over for another burn.")
    if n["stagings"] and out != "crashed":
        found.append(f"The ship staged {_plural(n['stagings'], 'time')}.")
    return found[:2]


def template_debrief(packet: dict) -> dict:
    """A plain debrief built from the numbers alone: {verdict, text}."""
    n, out = packet["numbers"], packet["outcome"]
    names = [c["name"] for c in packet["crew"]]
    body = packet["body"] or "the planet"
    s = [f"Debrief for {packet['vessel']}, " + (f"crewed by {_join(names)}." if names else "an unmanned flight.")]
    if out == "orbit" and "orbit_apoapsis_km" in n:
        s.append(f"It reached a stable orbit of {_n(n['orbit_apoapsis_km'])} by {_n(n['orbit_periapsis_km'])} "
                 f"kilometers around {body}.")
    elif out == "orbit":
        s.append(f"It reached a stable orbit around {body}.")
    elif out == "crashed":
        s.append(f"It crashed into {body}" + (f" at {_i(n['impact_speed_ms'])} meters per second."
                                              if "impact_speed_ms" in n else "."))
    elif out in ("landed", "splashed"):
        verb = "splashed down" if out == "splashed" else "touched down"
        s.append(f"It {verb} on {body}" + (f" at {_n(n['impact_speed_ms'])} meters per second."
                                          if "impact_speed_ms" in n else "."))
    elif out == "vessel_lost":
        s.append("The vessel was lost" + (f" at {_n(n['end_altitude_km'])} kilometers." if "end_altitude_km" in n else "."))
    elif out == "crew_lost":
        s.append("Everyone aboard was lost.")
    else:
        s.append("The flight was ended from the console.")
        if "orbit_apoapsis_km" in n:
            s.append(f"It had reached an orbit of {_n(n['orbit_apoapsis_km'])} by {_n(n['orbit_periapsis_km'])} kilometers.")
    status = packet["crew_status"]
    if out in ("crashed", "vessel_lost") or status == "partial":
        if status == "survived" and names:
            s.append(f"{_join(names)} survived the impact.")
        elif status == "unknown":
            s.append("The crew status is unknown.")
        elif status == "partial":
            s.append("Some of the crew were lost.")
    s.append(f"Flight time was {time_text(n['flight_time_s'])}.")
    s.append(f"Peak altitude was {_n(n['max_altitude_km'])} kilometers, top speed {_i(n['max_speed_ms'])} "
             f"meters per second, and the peak load was {_n(n['max_g'])} g.")
    if "max_q_kpa" in n:
        s.append(f"Max Q was {_n(n['max_q_kpa'])} kilopascals at {_n(n['max_q_altitude_km'])} kilometers.")
    left = []
    if "fuel_pct" in n:
        left.append(f"{_n(n['fuel_pct'])} percent fuel")
    if "delta_v_ms" in n:
        left.append(f"{_i(n['delta_v_ms'])} meters per second of delta-v")
    if left and out not in ("crashed", "vessel_lost"):
        s.append(f"{' and '.join(left).capitalize()} left.")
    s += _highlights(packet)
    return {"verdict": template_verdict(packet), "text": " ".join(s)}


# ---------------------------------------------------------------- the AI debrief

DEBRIEF_PROMPT = (
    "You are the voice of mission control giving the short spoken debrief after a Kerbal Space Program flight. "
    "Reply with JSON only, nothing else: {\"verdict\": \"...\", \"text\": \"...\"}. "
    "verdict: a grade or headline of 2 to 6 words. Examples of the tone only, use one only if it is true: "
    "Textbook ascent, Jeb survived, the rocket did not. "
    "text: 3 to 5 sentences, 45 to 80 words, to be read aloud in 20 to 35 seconds. Say how the flight went and "
    "ended in plain words, then one or two specific highlights or mistakes that the facts show. "
    "Pick only the 3 or 4 most telling numbers, at most 6 in all. Do not read out the list of key moments, do "
    "not list every statistic, and do not call out MECO, SECO or other jargon times. "
    "Sound like a real, slightly dry flight director talking to the crew afterwards: plain and specific, no "
    "catchphrases, no exclamation marks, no 'everybody stay calm', no forced jokes, no praise words such as "
    "clean, perfect or flawless unless the facts clearly show it. "
    "American English. Plain text only: no markdown, no emoji, no quotation marks. Write numbers as digits "
    "with their units written out (kilometers, meters per second, kilopascals, percent, g). "
    "Use only the numbers, names and facts given below, written the same way. "
    "Never invent a number, a crew member, a cause or any other fact; if unsure, leave it out. "
)


def packet_for_prompt(packet: dict) -> str:
    n = packet["numbers"]
    lines = [f"Vessel: {packet['vessel']}", f"Body: {packet['body']}", f"How it ended: {packet['outcome_label']}"]
    if packet["crew"]:
        lines.append("Crew: " + "; ".join(f"{c['name']} ({c['role'].lower() or 'crew'})" for c in packet["crew"]))
        lines.append("Crew status at the end: " + {
            "survived": "all survived", "lost": "all lost", "partial": "some were lost",
            "unknown": "unknown, the vessel was lost"}.get(packet["crew_status"], packet["crew_status"]))
    else:
        lines.append("Crew: none (unmanned)")
    lines.append(f"Flight time: {time_text(n['flight_time_s'])}")
    lines.append(f"Peak altitude: {n['max_altitude_km']} km")
    lines.append(f"Top speed: {n['max_speed_ms']} m/s")
    lines.append(f"Peak g-load: {n['max_g']} g")
    if "max_q_kpa" in n:
        lines.append(f"Max Q: {n['max_q_kpa']} kPa at {n['max_q_altitude_km']} km")
    if "orbit_apoapsis_km" in n:
        lines.append(f"Final orbit: {n['orbit_apoapsis_km']} km by {n['orbit_periapsis_km']} km")
    elif "max_apoapsis_km" in n:
        lines.append(f"Highest apoapsis: {n['max_apoapsis_km']} km (no stable orbit)")
    if "fuel_pct" in n:
        lines.append(f"Fuel left: {n['fuel_pct']}%")
    if "delta_v_ms" in n:
        lines.append(f"Delta-v left: {n['delta_v_ms']} m/s")
    lines.append(f"Stagings: {n['stagings']}; tumbles: {n['tumbles']}")
    if "impact_speed_ms" in n:
        lines.append(f"Impact speed: {n['impact_speed_ms']} m/s")
    if packet.get("notes"):
        lines.append("Mission background from the flight director (do not recite it, and do not say the goal "
                     "was reached unless the numbers show it): " + packet["notes"])
    lines.append("Key moments (for your understanding, do not read them out):")
    lines += [f"- {_moment_time(m['t_s'])} {m['caption']}" for m in packet["moments"]]
    return "\n".join(lines)


def build_debrief_messages(persona: str, packet: dict) -> list:
    style = PERSONAS.get(persona, PERSONAS[DEFAULT_PERSONA])["style"]
    style += " For the debrief keep this persona very light: a few words of it at most; the rest is plain speech."
    return [{"role": "system", "content": DEBRIEF_PROMPT + style},
            {"role": "user", "content": "Flight facts (all real):\n" + packet_for_prompt(packet)}]


def parse_reply(content: str) -> Optional[dict]:
    """The {verdict, text} object from a model reply (it may be wrapped in a code fence or chatter)."""
    m = re.search(r"\{.*\}", content or "", re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("verdict"), str) or not isinstance(data.get("text"), str):
        return None
    return data


def check_reply(data: Optional[dict], packet: dict) -> tuple:
    """(ok, verdict, text, reason): the same number, unit and name checks as the callouts."""
    if data is None:
        return False, "", "", "the reply was not the expected verdict and text"
    caption, numbers, known = packet_caption(packet), packet["numbers"], known_names_text(packet)
    ok, verdict, why = validate_line(data["verdict"], caption, numbers, None, known, max_words=VERDICT_MAX_WORDS)
    if not ok:
        return False, "", "", "the verdict: " + why
    ok, text, why = validate_line(data["text"], caption, numbers, None, known, max_words=MAX_WORDS)
    if not ok:
        return False, "", "", why
    if len(text.split()) < MIN_WORDS:
        return False, "", "", "the debrief was too short"
    if len(_digit_numbers(text)) > MAX_NUMBERS:
        return False, "", "", "the debrief read out too many numbers"
    return True, verdict.rstrip(".!"), text, ""


_WHY_NOT = {
    "no_key": "No AI key is set, so this is the plain debrief.",
    "offline": "The local AI is not answering, so this is the plain debrief.",
    "cap": "The spend cap is reached, so this is the plain debrief.",
    "unpriced": "The model has no price entered, so this is the plain debrief.",
}


def generate(service, persona: str, packet: dict) -> dict:
    """The finished debrief: {verdict, text, source ("ai" or "template"), model, cost_usd, note}."""
    plain = template_debrief(packet)
    base = {"source": "template", "model": "", "cost_usd": 0.0, "note": ""}
    if service is None:
        return {**plain, **base}
    messages = build_debrief_messages(persona, packet)
    cost, model, reason = 0.0, "", ""
    for attempt in range(2):
        result, content = service.raw_call(messages, DEBRIEF_MAX_TOKENS, DEBRIEF_MIN_TIMEOUT_S)
        cost += result.cost_usd
        model = result.model or model
        if result.status != "ok":
            note = _WHY_NOT.get(result.status) or ("The AI call failed (" + (result.note or "no details") + "), "
                                                   "so this is the plain debrief.")
            return {**plain, **base, "model": model, "cost_usd": cost, "note": note}
        ok, verdict, text, reason = check_reply(parse_reply(content), packet)
        if ok:
            return {"verdict": verdict, "text": text, "source": "ai", "model": model, "cost_usd": cost, "note": ""}
        log.info("Discarded a debrief (attempt %d): %s", attempt + 1, reason)
        messages = messages + [
            {"role": "assistant", "content": content or ""},
            {"role": "user", "content": f"That was rejected: {reason}. Write it again as JSON, using only the facts given."}]
    return {**plain, **base, "model": model, "cost_usd": cost,
            "note": f"The AI's debrief did not pass the fact check ({reason}), so this is the plain debrief."}


def spoken_debrief(debrief: dict) -> str:
    return f"{debrief['verdict']}. {debrief['text']}"


# ---------------------------------------------------------------- saved flights

_ID_OK = re.compile(r"^[0-9A-Za-z_\-]+$")


def _slug(text: str) -> str:
    return re.sub(r"[^0-9A-Za-z]+", "-", text or "").strip("-")[:30] or "flight"


def render_markdown(record: dict) -> str:
    d, p = record["debrief"], record["packet"]
    n = p["numbers"]
    out = [f"# {p['vessel']}: {d['verdict']}", "",
           f"*{record['saved_at']} - {p['outcome_label']} - {p['body']}*", "", d["text"], "",
           "## Numbers", "", "| What | Value |", "|---|---|",
           f"| Flight time | {time_text(n['flight_time_s'])} |",
           f"| Peak altitude | {n['max_altitude_km']} km |",
           f"| Top speed | {n['max_speed_ms']} m/s |",
           f"| Peak g-load | {n['max_g']} g |"]
    if "max_q_kpa" in n:
        out.append(f"| Max Q | {n['max_q_kpa']} kPa at {n['max_q_altitude_km']} km |")
    if "orbit_apoapsis_km" in n:
        out.append(f"| Orbit | {n['orbit_apoapsis_km']} km by {n['orbit_periapsis_km']} km |")
    elif "max_apoapsis_km" in n:
        out.append(f"| Highest apoapsis | {n['max_apoapsis_km']} km |")
    if "fuel_pct" in n:
        out.append(f"| Fuel left | {n['fuel_pct']}% |")
    if "delta_v_ms" in n:
        out.append(f"| Delta-v left | {n['delta_v_ms']} m/s |")
    if p["crew"]:
        out.append(f"| Crew | {', '.join(c['name'] for c in p['crew'])} ({p['crew_status']}) |")
    out += ["", "## Flight log", "", "| Time | Event | Radio line |", "|---|---|---|"]
    for e in record["log"]:
        say = (e.get("callout") or {})
        line = say.get("text") if say.get("status") == "ok" else ""
        out.append(f"| {_moment_time(None if e.get('met') is None else int(round(e['met'])))} | "
                   f"{e['caption'].replace('|', '/')} | {(line or '').replace('|', '/')} |")
    src = "AI (" + d.get("model", "") + ")" if d.get("source") == "ai" else "plain template"
    out += ["", f"*Debrief written by: {src}.*" + (f" {d['note']}" if d.get("note") else ""), ""]
    return "\n".join(out)


class MissionStore:
    """missions/<date>_<time>_<vessel>.json (the full record) and .md (to read), one pair per flight."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)

    def save(self, record: dict) -> str:
        self.folder.mkdir(parents=True, exist_ok=True)
        now = datetime.now()
        base = f"{now:%Y-%m-%d_%H%M%S}_{_slug(record['packet']['vessel'])}"
        name, k = base, 1
        while (self.folder / f"{name}.json").exists():
            k += 1
            name = f"{base}_{k}"
        record = {**record, "id": name, "saved_at": f"{now:%Y-%m-%d %H:%M:%S}"}
        (self.folder / f"{name}.json").write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
        (self.folder / f"{name}.md").write_text(render_markdown(record), encoding="utf-8")
        return name

    def get(self, flight_id: str) -> Optional[dict]:
        if not _ID_OK.match(flight_id or ""):
            return None
        path = self.folder / f"{flight_id}.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def list(self) -> list:
        """Newest first. A missing folder is an empty list; a damaged file is skipped."""
        if not self.folder.is_dir():
            return []
        out = []
        for path in sorted(self.folder.glob("*.json"), reverse=True):
            try:
                rec = json.loads(path.read_text(encoding="utf-8"))
                out.append({"id": rec["id"], "saved_at": rec["saved_at"], "vessel": rec["packet"]["vessel"],
                            "outcome_label": rec["packet"]["outcome_label"], "verdict": rec["debrief"]["verdict"],
                            "source": rec["debrief"].get("source", "template")})
            except (OSError, ValueError, KeyError, TypeError):
                log.warning("Skipping an unreadable mission file: %s", path.name)
        return out


# ---------------------------------------------------------------- when is the flight over?

class DebriefManager:
    """Watches one flight at a time and says when it has ended. At most one debrief per flight.
    `observe` is called from the 10 Hz loop with the same snapshot, briefing and new log entries as the
    detector; it returns a request (a dict) the first time the flight ends, otherwise None."""

    def __init__(self, orbit_hold_s: float = 60.0, fallback_atmosphere_m: float = 70000.0,
                 settle_feeds: int = 50):
        self.orbit_hold_s = orbit_hold_s
        self.settle_feeds = settle_feeds      # snapshots (about 0.1 s each) to wait after an impact
        self.stats = FlightStats(fallback_atmosphere_m)
        self._lock = threading.Lock()
        self.epoch: Optional[int] = None
        self.rev = 0                    # bumps whenever `current` changes (the page watches it)
        self.current: Optional[dict] = None
        self._clear()

    def _clear(self) -> None:
        self.stats.reset()
        self.done = False
        self.orbit_seen = False
        self.orbit_since: Optional[float] = None
        self.pending: Optional[dict] = None     # a hard impact waiting for the crew to be judged
        self.current = None

    def _new_epoch(self, epoch: Optional[int]) -> None:
        self.epoch = epoch
        self._clear()
        self.rev += 1

    # -- the 10 Hz loop
    def observe(self, tel, ctx: Optional[dict], added: list, epoch: int, entries_fn: Callable[[], list],
                primary: Optional[str] = None) -> Optional[dict]:
        with self._lock:
            if epoch != self.epoch:
                self._new_epoch(epoch)
            self.stats.feed(tel, ctx, primary)
            if self.done or not self.stats.started:
                return None
            crash = lost = over = None
            for ev in added:
                t, nums = ev["type"], ev.get("numbers") or {}
                if t == "orbit_achieved":
                    self.orbit_seen = True
                elif t == "crash":
                    crash = ("vessel_lost" if "last_situation" in nums else "crashed", nums)
                elif t == "crew_change" and nums.get("crew_now") == 0 and self.stats.vessel_type != "eva":
                    lost = ("crew_lost", nums)
                elif t == "flight_over":
                    if "last_situation" in nums:
                        over = ("orbit" if self.orbit_seen else "ended", nums)
                    else:
                        over = ("splashed" if self.stats.situation == "splashed" else "landed", nums)
            if crash and crash[0] == "crashed":
                # Wait a few seconds before judging the crew: a ship that hits hard is usually gone a moment
                # later, so only a vessel that is still there with its crew counted can be called survivors.
                self.pending = {"hit": crash, "feeds": 0, "gone": 0}
                crash = None
            if self.pending is not None:
                self.pending["feeds"] += 1
                if tel is None:
                    self.pending["gone"] += 1
                if self.pending["feeds"] < self.settle_feeds:
                    return None
                self.stats.vessel_gone = self.pending["gone"] >= max(1, self.settle_feeds // 5)
                outcome, nums = self.pending["hit"]
                return self._finish(outcome, nums, "automatic", entries_fn())
            hit = crash or lost or over
            ours = tel is not None and (not primary or not tel.vessel_name or tel.vessel_name == primary)
            if hit is None and self.orbit_seen and ours:
                if tel.situation == "orbiting" and tel.periapsis_altitude > self.stats.orbit_threshold(tel):
                    if self.orbit_since is None:
                        self.orbit_since = tel.t
                    elif tel.t - self.orbit_since >= self.orbit_hold_s:
                        hit = ("orbit", {})
                else:
                    self.orbit_since = None
            if hit is None:
                return None
            return self._finish(hit[0], hit[1], "automatic", entries_fn())

    def end_now(self, entries_fn: Callable[[], list]) -> dict:
        """The End flight button. Raises ValueError with a plain message if there is nothing to debrief."""
        with self._lock:
            if self.done:
                raise ValueError("This flight already has a debrief.")
            if not self.stats.started:
                raise ValueError("There is no flight to debrief yet. Launch first.")
            if self.pending is not None:                  # pressed during the pause after an impact
                self.stats.vessel_gone = self.pending["gone"] > 0
                outcome, nums = self.pending["hit"]
                return self._finish(outcome, nums, "manual", entries_fn())
            outcome = ("orbit" if self.orbit_seen and self.stats.situation == "orbiting" else
                       self.stats.situation if self.stats.situation in ON_GROUND else "ended")
            return self._finish(outcome, {}, "manual", entries_fn())

    def _finish(self, outcome: str, end_numbers: dict, reason: str, entries: list) -> dict:
        self.done = True
        packet = build_packet(self.stats, outcome, end_numbers, entries, reason)
        self.current = {"status": "pending", "vessel": packet["vessel"], "outcome_label": packet["outcome_label"]}
        self.rev += 1
        return {"epoch": self.epoch, "packet": packet, "entries": entries}

    # -- results
    def publish(self, epoch: Optional[int], debrief: Optional[dict]) -> None:
        """Show a finished debrief on the card (ignored if a new flight has started meanwhile)."""
        with self._lock:
            if epoch == self.epoch:
                self.current = debrief
                self.rev += 1

    def view(self) -> tuple:
        with self._lock:
            return self.rev, self.current


class DebriefRunner:
    """Turns a request into a saved, shown and spoken debrief. `start` runs it on a background thread."""

    def __init__(self, manager: DebriefManager, service, store: MissionStore, get_persona: Callable[[], str],
                 get_entries: Callable[[], tuple], speak: Optional[Callable[[str], object]] = None,
                 get_notes: Optional[Callable[[], str]] = None):
        self.manager, self.service, self.store = manager, service, store
        self.get_persona, self.get_entries, self.speak = get_persona, get_entries, speak
        self.get_notes = get_notes

    def start(self, request: dict) -> threading.Thread:
        t = threading.Thread(target=self._safe_run, args=(request,), name="jebcom-debrief", daemon=True)
        t.start()
        return t

    def _safe_run(self, request: dict) -> None:
        try:
            self.run(request)
        except Exception:  # noqa: BLE001 - a failed debrief must never take the app down
            log.exception("The debrief failed")

    def run(self, request: dict) -> dict:
        packet = request["packet"]
        notes = self.get_notes() if self.get_notes else ""
        if notes:
            packet = {**packet, "notes": notes}
        debrief = generate(self.service, self.get_persona(), packet)
        entries = request["entries"]
        epoch, _, latest = self.get_entries()        # radio lines may have arrived since the flight ended
        if epoch == request["epoch"] and latest:
            entries = latest
        record = {"packet": packet, "debrief": debrief, "log": entries}
        try:
            record["id"] = self.store.save(record)
        except OSError:
            log.warning("Could not save the mission file under %s", self.store.folder)
            record["id"] = ""
        view = {"status": "ready", "id": record["id"], "packet": packet, "debrief": debrief,
                "seconds": round(speech_seconds(spoken_debrief(debrief)))}
        self.manager.publish(request["epoch"], view)
        if self.speak is not None and request["epoch"] == self.manager.epoch:
            try:
                self.speak(spoken_debrief(debrief))
            except Exception as exc:  # noqa: BLE001
                log.warning("Could not hand the debrief to the voice: %s", type(exc).__name__)
        return view
