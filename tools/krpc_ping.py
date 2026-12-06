"""Phase 0: prove JebCom can talk to kRPC 0.8.0 (TCP/IP on port 50000)."""
import sys
import time

CHECKLIST = """
Could not connect to kRPC. Please check:
  1. Is KSP running?
  2. Are you in a flight scene? (Sitting on the launch pad counts.)
  3. Does the kRPC window show a green TCP/IP server on port 50000?
  4. Did you install kRPC 0.8.0 in KSP, and run: pip install krpc==0.8.0 ?
     (An old client cannot talk to a 0.8 server.)
"""


def main():
    try:
        import krpc
    except ImportError:
        print("The krpc package is missing. Run setup.bat first.")
        return 1

    try:
        conn = krpc.connect(name="JebCom", address="127.0.0.1", port=50000)
    except Exception as exc:
        print(f"Connection error: {exc}")
        print(CHECKLIST)
        return 1

    try:
        print("kRPC server version:", conn.krpc.get_status().version)
        vessel = conn.space_center.active_vessel
        flight = vessel.flight()
        for _ in range(10):
            print(
                f"Vessel: {vessel.name} | situation: {vessel.situation} "
                f"| altitude: {flight.mean_altitude:.1f} m"
            )
            time.sleep(1)
    except KeyboardInterrupt:
        print("Stopped.")
    except Exception as exc:
        print(f"Connected, but reading the vessel failed: {exc}")
        print("Is a vessel loaded in a flight scene?")
        return 1
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
