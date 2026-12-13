"""Following the right vessel: a discarded stage (or any other vessel) that becomes active for a while must not
be read as our ship crashing or staging. Found in a real flight: a successful reentry was logged as a crash
at 2529 m/s the moment KSP reported a landed piece of debris."""
from jebcom.debrief import DebriefManager
from jebcom.events import EventDetector, MissionMonitor
from jebcom.telemetry import Telemetry


def snap(t, name="Tourist", **kw):
    base = dict(t=t, vessel_name=name, situation="flying", body="Kerbin", mean_altitude=40000.0, speed=2000.0,
                vertical_speed=-300.0, g_force=3.0, dynamic_pressure=30000.0, atmosphere_density=0.1,
                apoapsis_altitude=900000.0, periapsis_altitude=-10000.0, surface_altitude=39900.0,
                atmosphere_depth=70000.0, throttle=0.0, current_stage=1, available_thrust=0.0,
                liquid_fuel_pct=2.0, stage_fuels=[[1, 2.0]], angular_speed=0.05)
    base.update(kw)
    return Telemetry(**base)


def debris(t, **kw):
    base = dict(situation="landed", mean_altitude=149.0, surface_altitude=2.0, speed=0.0, vertical_speed=0.0,
                g_force=1.0, current_stage=0, periapsis_altitude=-500000.0)
    base.update(kw)
    return snap(t, "Tourist Debris", **base)


def pad(t=0.0):
    return snap(t, situation="pre_launch", mean_altitude=75.0, speed=0.0, vertical_speed=0.0, g_force=1.0,
                throttle=0.0, surface_altitude=2.0)


def started(det=None, name="Tourist"):
    """A detector that has seen the climb and is now coming down."""
    det = det or EventDetector()
    det.feed(pad())
    det.feed(snap(1.0, name, situation="flying", mean_altitude=200.0, speed=50.0, vertical_speed=50.0, throttle=1.0))
    out = []
    for i in range(40):
        out += det.feed(snap(10.0 + i * 0.1, name, mean_altitude=50000.0 - i * 30.0))
    return det, out


def kinds(events):
    return [e.type for e in events]


def test_a_landed_piece_of_debris_does_not_end_a_reentry_that_is_still_going():
    det, _ = started()
    out = []
    for i in range(100):                                          # ten seconds of a different, landed vessel
        out += det.feed(debris(20.0 + i * 0.1), {"vessel_type": "debris", "crew_count": 0})
    assert out == [] and not det.over                              # no staging, no crash
    for i in range(40):                                            # our ship comes back, far lower, and carries on
        out += det.feed(snap(31.0 + i * 0.1, mean_altitude=900.0 - i * 5.0, speed=40.0, vertical_speed=-40.0))
    assert not det.over and "crash" not in kinds(out)
    out += det.feed(snap(36.0, situation="landed", mean_altitude=70.0, speed=5.0, vertical_speed=0.0,
                         surface_altitude=1.0, g_force=1.0))
    assert "flight_over" in kinds(out) or "crash" in kinds(out)    # the real touchdown is still reported
    assert det.over


def test_the_real_landing_after_a_debris_interlude_is_a_soft_landing_not_a_crash():
    det, _ = started()
    for i in range(50):
        det.feed(debris(20.0 + i * 0.1))
    for i in range(10):
        det.feed(snap(30.0 + i * 0.1, mean_altitude=300.0 - i * 20.0, speed=6.0, vertical_speed=-6.0, g_force=1.0,
                      surface_altitude=100.0))
    out = det.feed(snap(31.5, situation="landed", mean_altitude=70.0, speed=0.0, vertical_speed=0.0, g_force=1.0,
                        surface_altitude=1.0))
    assert kinds(out) == ["flight_over"]


def test_nothing_is_adopted_from_debris_or_from_an_empty_craft_after_a_crewed_flight():
    det, _ = started()
    det.feed(snap(14.0), {"crew_count": 3})
    for i in range(200):                                           # debris that is still falling
        det.feed(snap(20.0 + i * 0.1, "Tourist Debris", mean_altitude=30000.0),
                 {"vessel_type": "debris", "crew_count": 0})
    assert det.primary_name == "Tourist"
    for i in range(200):                                           # an uncrewed thing, not typed as debris
        det.feed(snap(50.0 + i * 0.1, "Tourist Probe", mean_altitude=30000.0),
                 {"vessel_type": "probe", "crew_count": 0})
    assert det.primary_name == "Tourist"


def test_when_the_capsule_itself_becomes_a_new_vessel_it_is_followed_quietly():
    det, _ = started()
    det.feed(snap(14.0), {"crew_count": 3})
    out = []
    for i in range(80):
        out += det.feed(snap(20.0 + i * 0.1, "Tourist Capsule", mean_altitude=900.0 - i * 10.0, speed=30.0, vertical_speed=-30.0), {"crew_count": 3})
    assert det.primary_name == "Tourist Capsule" and out == []     # a silent switch, no staging or crash noise
    out = det.feed(snap(30.0, "Tourist Capsule", situation="landed", mean_altitude=70.0, speed=4.0,
                        vertical_speed=0.0, surface_altitude=1.0, g_force=1.0))
    assert kinds(out) in (["flight_over"], ["crash"])


def test_a_jump_of_position_with_the_same_name_is_not_a_crash():
    det, _ = started()
    out = det.feed(snap(14.2, situation="landed", mean_altitude=149.0, speed=0.0, vertical_speed=0.0,
                        surface_altitude=2.0, g_force=1.0, current_stage=0))
    assert out == [] and not det.over
    out = det.feed(snap(14.3, situation="landed", mean_altitude=149.0, speed=0.0, vertical_speed=0.0,
                        surface_altitude=2.0, g_force=1.0, current_stage=0))
    assert out == []


def test_returning_to_the_pad_is_still_a_new_launch_not_a_jump():
    det, _ = started()
    det.feed(snap(60.0, situation="landed", mean_altitude=70.0, speed=1.0, vertical_speed=0.0, surface_altitude=1.0,
                  g_force=1.0))
    assert det.over
    resets = det.resets
    det.feed(pad(5.0))                                             # time went back: a revert
    assert det.resets == resets + 1 and det.primary_name is None


def test_the_monitor_gives_the_log_and_the_extras_nothing_from_another_vessel():
    mon = MissionMonitor()
    mon.process(pad(0.0), None, allow_chatter=False)
    mon.process(snap(1.0, mean_altitude=200.0, speed=50.0, vertical_speed=50.0, throttle=1.0), None, allow_chatter=False)
    for i in range(40):
        mon.process(snap(10.0 + i * 0.1, mean_altitude=50000.0 - i * 30.0), None, allow_chatter=False)
    n = len(mon.entries)
    for i in range(300):
        mon.process(debris(20.0 + i * 0.1), {"vessel_type": "debris", "crew_count": 0}, allow_chatter=True)
    assert len(mon.entries) == n
    assert not mon.detector.over and mon.ambient.prev is not None


def test_the_debrief_ignores_a_vessel_that_is_not_the_one_flown():
    mgr = DebriefManager(60.0)
    mon = MissionMonitor()

    def entries():
        return mon.read(None, 0)[2]

    seq = [pad(0.0), snap(1.0, mean_altitude=2000.0, speed=300.0, vertical_speed=200.0, throttle=1.0, g_force=2.0)]
    seq += [snap(2.0 + i * 0.1, mean_altitude=9000.0 + i * 100, speed=600.0 + i, g_force=2.0) for i in range(20)]
    seq += [debris(5.0 + i * 0.1, speed=0.0) for i in range(50)]
    for tel in seq:
        added = mon.process(tel, None, allow_chatter=False)
        assert mgr.observe(tel, None, added, mon.epoch, entries, mon.detector.primary_name) is None
    assert mgr.stats.vessel == "Tourist" and mgr.stats.max_speed < 700 and mgr.stats.situation != "landed"
    assert not mgr.done
