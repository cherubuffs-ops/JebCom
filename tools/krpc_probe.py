"""Diagnostic: print what kRPC reports next to what KSP shows, so mismatches can be pinned down.

Run with KSP on the pad or in flight and the kRPC server running:
    .\\.venv\\Scripts\\python.exe tools\\krpc_probe.py

Then compare the printed numbers with KSP's own altimeter and stage counter, and tell the agent
which line matches. Read-only: it never touches controls.
"""
import math
import sys
import time

FUEL = ("LiquidFuel", "SolidFuel", "Oxidizer")


def main():
    try:
        import krpc
        conn = krpc.connect(name="JebCom probe", address="127.0.0.1", port=50000)
    except Exception as exc:
        print(f"Could not connect to kRPC: {exc}")
        print("Is KSP running, in a flight scene, with the kRPC TCP/IP server green on port 50000?")
        return 1

    try:
        vessel = conn.space_center.active_vessel
        body = vessel.orbit.body
        flight = vessel.flight()
        body_flight = vessel.flight(body.reference_frame)
        for i in range(5):
            raw = vessel.control.current_stage
            print(f"--- sample {i + 1} ---")
            print(f"control.current_stage (raw kRPC): {raw}   (JebCom shows {max(raw - 1, 0)})")
            print(f"speed, default vessel frame : {flight.speed:.1f} m/s  (expected 0, it moves with the ship)")
            print(f"speed, body frame           : {body_flight.speed:.1f} m/s   vertical {body_flight.vertical_speed:.1f}")
            print(f"mean_altitude (center of mass)    : {flight.mean_altitude:.1f} m")
            print(f"surface_altitude (center of mass) : {flight.surface_altitude:.1f} m")
            try:
                root = vessel.parts.root
                x, y, z = root.position(body.reference_frame)
                alt_root = math.sqrt(x * x + y * y + z * z) - body.equatorial_radius
                print(f"altitude of the root part ({root.name}): {alt_root:.1f} m")
            except Exception as exc:  # noqa: BLE001
                print(f"(root-part altitude unavailable: {exc})")
            print("decouple stages (stage number: amounts of each resource that belong to it):")
            for st in vessel.decouple_stages:
                r = st.resources(cumulative=False)
                parts = ", ".join(f"{n} {r.amount(n):.0f}/{r.max(n):.0f}" for n in FUEL if n in r.names)
                print(f"   stage {st.number:>2}: {parts or '(no fuel)'}")
            time.sleep(1)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
