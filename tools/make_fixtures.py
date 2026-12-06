"""Developer tool: regenerate fixtures/mock_launch.json and fixtures/mock_crash.json.

Run with:  .\\.venv\\Scripts\\python.exe tools\\make_fixtures.py

The fixtures are hand-shaped, plausible Kerbin flights (not a physics simulation).
Everything is derived from a few keypoint curves so the numbers stay self-consistent
(vertical speed = derivative of altitude, Q = 0.5 * rho * v^2, and so on).
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
from scipy.interpolate import PchipInterpolator

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from jebcom.telemetry import telemetry_from_dict  # noqa: E402

DT = 0.5
G0 = 9.81
SEA_LEVEL_RHO = 1.225
SCALE_HEIGHT = 5600.0
ATM_DEPTH = 70000.0


def curve(points):
    xs, ys = zip(*points)
    return PchipInterpolator(xs, ys, extrapolate=False)


def lerp_seg(t, t0, t1, v0, v1):
    if t <= t0:
        return v0
    if t >= t1:
        return v1
    return v0 + (v1 - v0) * (t - t0) / (t1 - t0)


def density(alt):
    return 0.0 if alt >= ATM_DEPTH else SEA_LEVEL_RHO * math.exp(-max(alt, 0) / SCALE_HEIGHT)


def build_rows(times, alt_c, hs_c, apo_c, peri_c, pitch_c, heading_c, roll_c, per_t):
    alts = np.array([float(alt_c(t)) for t in times])
    vs = np.gradient(alts, times)
    rows = []
    for i, t in enumerate(times):
        alt = float(alts[i])
        hs = float(hs_c(t))
        v_s = float(vs[i])
        speed = math.hypot(hs, v_s)
        rho = density(alt)
        extra = per_t(float(t), alt, v_s)
        row = {
            "t": round(float(t), 2),
            "vessel_name": "Mock Rocket I",
            "body": "Kerbin",
            "mean_altitude": round(alt, 2),
            "surface_altitude": round(max(alt - 70.0, 0.0), 2),
            "speed": round(speed, 2),
            "horizontal_speed": round(hs, 2),
            "vertical_speed": round(v_s, 2),
            "dynamic_pressure": round(0.5 * rho * speed * speed, 1),
            "atmosphere_density": round(rho, 5),
            "apoapsis_altitude": round(float(apo_c(t)), 1),
            "periapsis_altitude": round(float(peri_c(t)), 1),
            "atmosphere_depth": ATM_DEPTH,
            "pitch": round(float(pitch_c(t)), 2),
            "heading": round(float(heading_c(t)) % 360.0, 2),
            "roll": round(float(roll_c(t)), 2),
        }
        row.update(extra)
        rows.append(row)
    return rows


# ------------------------------------------------------------------ launch

def make_launch():
    times = np.arange(0.0, 400.0 + DT / 2, DT)

    alt_c = curve([
        (0, 75), (5, 75), (10, 100), (20, 600), (30, 1800), (40, 3800), (50, 6500),
        (60, 9500), (70, 13500), (90, 24000), (110, 35000), (130, 46000), (150, 55000),
        (180, 66500), (210, 75000), (240, 80500), (270, 83000), (300, 85000),
        (325, 85500), (400, 85500),
    ])
    hs_c = curve([
        (0, 0), (5, 0), (10, 3), (20, 15), (30, 45), (40, 110), (50, 190), (60, 250),
        (70, 330), (90, 600), (110, 900), (130, 1250), (150, 1600), (180, 1620),
        (210, 1640), (240, 1660), (270, 1680), (285, 1780), (300, 1930), (315, 2080),
        (325, 2150), (400, 2150),
    ])
    apo_c = curve([
        (0, 75), (5, 80), (10, 400), (20, 1500), (40, 8000), (60, 22000), (70, 30000), (90, 52000),
        (110, 68000), (130, 80000), (150, 85000), (270, 85000), (325, 86000), (400, 86000),
    ])
    peri_c = curve([
        (0, -590000), (6, -590000), (30, -585000), (70, -560000), (110, -480000),
        (150, -350000), (270, -330000), (285, -250000), (300, -90000), (310, 20000),
        (318, 71000), (325, 80000), (400, 80500),
    ])
    pitch_c = curve([
        (0, 90), (10, 90), (20, 85), (40, 70), (60, 52), (80, 40), (100, 30),
        (120, 22), (150, 15), (210, 8), (270, 0), (400, 0),
    ])
    heading_c = curve([(0, 90), (400, 90)])
    roll_c = curve([(0, 0), (400, 0)])

    def per_t(t, alt, v_s):
        if t < 5.0:
            situation, stage = "pre_launch", 2
        else:
            stage = 2 if t < 70 else (1 if t < 266 else 0)
            if t < 6.0:
                situation = "pre_launch"
            elif t >= 318.0:
                situation = "orbiting"
            elif alt >= ATM_DEPTH:
                situation = "sub_orbital"
            else:
                situation = "flying"

        # throttle, thrust, and per-stage fuel
        throttle = lerp_seg(t, 5.0, 6.0, 0.0, 1.0) if t < 150 else 0.0
        if 268.0 <= t < 325.0:
            throttle = 1.0
        e2 = 100.0 - lerp_seg(t, 6.0, 69.0, 0.0, 98.0) if t < 70 else 0.0
        e1 = 100.0 if t < 70 else (100.0 - lerp_seg(t, 70.0, 149.0, 0.0, 99.0) if t < 150 else 0.0)
        e0 = 100.0 - lerp_seg(t, 268.0, 325.0, 0.0, 65.0)
        thrust = 0.0
        twr = 0.0
        if t >= 5.0:
            if t < 70:
                thrust, twr = 600000.0, lerp_seg(t, 6, 69, 1.5, 3.2)
            elif t < 150:
                thrust, twr = 215000.0, lerp_seg(t, 70, 149, 1.3, 2.9)
            elif t >= 266:
                thrust, twr = 60000.0, lerp_seg(t, 268, 325, 1.1, 1.8)
        if situation == "pre_launch":
            g = 1.0
        else:
            g = round(throttle * twr, 2)
        return {
            "situation": situation,
            "current_stage": stage,
            "throttle": round(throttle, 3),
            "available_thrust": thrust,
            "g_force": g,
            "angular_speed": 0.0 if situation == "pre_launch" else 0.03,
            "stage_fuels": [[2, round(e2, 1)], [1, round(e1, 1)], [0, round(e0, 1)]],
            "liquid_fuel_pct": round(0.5 * e2 + 0.3 * e1 + 0.2 * e0, 1),
        }

    return build_rows(times, alt_c, hs_c, apo_c, peri_c, pitch_c, heading_c, roll_c, per_t)


# ------------------------------------------------------------------ crash

def make_crash():
    times = np.arange(0.0, 113.0 + DT / 2, DT)

    alt_c = curve([
        (0, 75), (5, 75), (10, 100), (20, 450), (30, 1300), (40, 2600), (45, 3300),
        (60, 5200), (70, 5900), (80, 5400), (90, 4000), (100, 2000), (106, 700),
        (110, 150), (112.5, 70), (113, 70),
    ])
    hs_c = curve([
        (0, 0), (5, 0), (10, 5), (20, 40), (30, 150), (45, 400), (60, 380),
        (80, 340), (100, 320), (112.5, 300), (113, 0),
    ])
    apo_c = curve([(0, 75), (5, 80), (20, 900), (35, 4000), (45, 5800), (70, 5900), (113, 5900)])
    peri_c = curve([(0, -590000), (60, -590000), (113, -595000)])
    pitch_c = curve([
        (0, 90), (10, 90), (30, 75), (45, 65), (50, 40), (60, 5), (70, -30),
        (80, -75), (100, -88), (113, -88),
    ])
    heading_c = curve([(0, 90), (45, 90), (113, 150)])
    # tumbling after the engine cut: roll spins at 90 deg/s (about 1.57 rad/s)
    roll_c = lambda t: 0.0 if t < 45 else (((t - 45.0) * 90.0 + 180.0) % 360.0) - 180.0  # noqa: E731

    def per_t(t, alt, v_s):
        landed = t >= 112.5
        if t < 6.0:
            situation = "pre_launch"
        elif landed:
            situation = "landed"
        else:
            situation = "flying"
        throttle = lerp_seg(t, 5.0, 6.0, 0.0, 1.0) if t < 45 else 0.0
        fuel = 100.0 - lerp_seg(t, 6.0, 45.0, 0.0, 100.0)
        thrust = 215000.0 if 5.0 <= t < 45 else 0.0
        if situation in ("pre_launch", "landed"):
            g = 1.0
        elif t < 45:
            g = round(throttle * lerp_seg(t, 6, 45, 1.6, 2.6), 2)
        else:
            g = 0.0
        speed_hint = 0.0
        if 112.0 <= t < 112.5:
            g = 21.5  # the hard impact
        return {
            "situation": situation,
            "current_stage": 1,
            "throttle": round(throttle, 3),
            "available_thrust": thrust,
            "g_force": g,
            "angular_speed": 0.0 if situation in ("pre_launch", "landed") else (0.03 if t < 45 else 1.571),
            "stage_fuels": [[1, round(fuel, 1)], [0, 100.0]],
            "liquid_fuel_pct": round(0.7 * fuel + 0.3 * 100.0, 1),
        }

    rows = build_rows(times, alt_c, hs_c, apo_c, peri_c, pitch_c, heading_c, roll_c, per_t)
    # after impact the wreck is stationary
    for r in rows:
        if r["situation"] == "landed":
            r.update(speed=0.0, horizontal_speed=0.0, vertical_speed=0.0, dynamic_pressure=0.0)
    return rows


def main():
    out_dir = ROOT / "fixtures"
    out_dir.mkdir(exist_ok=True)
    for name, rows in (("mock_launch.json", make_launch()), ("mock_crash.json", make_crash())):
        for r in rows:
            telemetry_from_dict(r)  # validate every row
        with open(out_dir / name, "w", encoding="utf-8") as fh:
            json.dump(rows, fh, separators=(",", ":"))
        q = [r["dynamic_pressure"] for r in rows]
        peak_i = int(np.argmax(q))
        print(f"{name}: {len(rows)} rows, peak Q {q[peak_i]/1000:.1f} kPa at t={rows[peak_i]['t']}s, "
              f"alt {rows[peak_i]['mean_altitude']:.0f} m, final situation {rows[-1]['situation']}")


if __name__ == "__main__":
    main()
