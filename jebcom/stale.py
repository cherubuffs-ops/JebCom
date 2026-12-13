"""Latency awareness. A spoken line reaches the player several seconds after the event (the AI call, then
the voice). While the ship is climbing, burning or falling, a number such as "70 km" is already wrong by
then, so for those moments the AI and the voice are only given what stays true: what just happened, in the
past tense, without the ship's current altitude, speed or fuel. Slow moments (coasting in orbit, drifting
in a sub-orbit) keep their numbers, a short delay does not matter there. The Mission Log keeps the full
caption either way."""
from __future__ import annotations

from typing import Optional

# How quickly things must be changing for a line to go stale (any one of these).
FAST_VSPEED_MS = 100.0      # climbing or falling faster than this
FAST_THROTTLE = 0.05        # engines running (apoapsis, speed and fuel are changing)
FAST_SPIN_RAD_S = 1.0       # tumbling
FAST_G = 3.0                # a hard load

# A fast line that waited longer than this for its turn is not worth saying any more.
MAX_FAST_AGE_S = 20.0

FAST_NOTE = ("(this ship is moving fast, so your line will be heard several seconds late: say what has just "
             "happened in the past tense, and do not state where the ship is now or how fast it is going)")


def is_fast(tel) -> bool:
    if tel is None or tel.situation not in ("flying", "sub_orbital", "orbiting", "escaping"):
        return False
    return (abs(tel.vertical_speed) >= FAST_VSPEED_MS or tel.throttle >= FAST_THROTTLE
            or tel.angular_speed >= FAST_SPIN_RAD_S or tel.g_force >= FAST_G)


def _keep(numbers: dict, *keys: str) -> dict:
    return {k: numbers[k] for k in keys if k in numbers}


def _km(x) -> str:
    return "?" if not isinstance(x, (int, float)) else f"{x:g}"


# type -> (caption, numbers) built from the original event's numbers
def _rules(numbers: dict) -> dict:
    n = numbers
    return {
        "liftoff": ("Liftoff", _keep(n, "vessel", "body")),
        "max_q": (f"Max-Q passed: {n.get('q_kpa')} kPa, the peak came at {_km(n.get('altitude_km'))} km"
                  if "q_kpa" in n and "altitude_km" in n else "Max-Q passed",
                  _keep(n, "q_kpa", "altitude_km")),
        "staging": (f"Staging: stage {n.get('from_stage')} to {n.get('to_stage')}",
                    _keep(n, "from_stage", "to_stage")),
        "meco": ("MECO: main engine cutoff", _keep(n, "burn_seconds")),
        "seco": (f"SECO: second engine cutoff, apoapsis {_km(n.get('apoapsis_km'))} km, periapsis "
                 f"{_km(n.get('periapsis_km'))} km" if "apoapsis_km" in n and "periapsis_km" in n
                 else "SECO: second engine cutoff", _keep(n, "apoapsis_km", "periapsis_km", "burn_seconds")),
        "leaving_atmosphere": (f"Crossed the edge of the atmosphere, which is {_km(n.get('altitude_km'))} km up",
                               {"atmosphere_edge_km": n.get("altitude_km")}),
        "reentry": (f"Reentry: crossed back into the atmosphere, which starts {_km(n.get('altitude_km'))} km up",
                    {"atmosphere_edge_km": n.get("altitude_km")}),
        "altitude_milestone": (f"Passed the {_km(n.get('altitude_km'))} km mark",
                               {"milestone_km": n.get("altitude_km")}),
        "apoapsis_clear": ("Apoapsis is now above the atmosphere", {}),
        "tumble": ("Tumbling: the ship is spinning", {}),
        "high_g": ("High g-load", {}),
        "low_fuel": (f"Low fuel in stage {n.get('stage')}", _keep(n, "stage")),
        "escape": (f"On an escape trajectory from {n.get('body')}", _keep(n, "body")),
        "orbit_achieved": ("Orbit achieved", _keep(n, "body")),
        "impact_imminent": ("Impact imminent", {}),
    }


def stale_proof(event: dict) -> dict:
    """The {type, caption, numbers} to give the AI and the voice for this event. Unchanged unless the entry
    is marked `fast` and its type has a rule."""
    if not event.get("fast"):
        return {k: event[k] for k in ("type", "caption", "numbers")}
    rule = _rules(event.get("numbers") or {}).get(event["type"])
    if rule is None:
        return {k: event[k] for k in ("type", "caption", "numbers")}
    caption, numbers = rule
    return {"type": event["type"], "caption": caption, "numbers": numbers, "fast": True}
