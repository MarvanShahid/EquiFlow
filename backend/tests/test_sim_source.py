"""The simulated camera's vehicles obey the approach's signal (app/vision/sim.py)."""
from app.config import SimCfg
from app.vision.sim import GAP_S, STOP_LINE_S, SimSource


def make(lamp: dict) -> SimSource:
    return SimSource("North", SimCfg(auto_ambulance=False), lambda *_: None, seed=3, lamp=lambda: lamp["now"])


def run(src: SimSource, seconds: float, t0: float = 0.0):
    res = None
    for i in range(int(seconds * 10)):
        _, res = src._step(t0 + i * 0.1, 0.1)
    return res


def test_red_builds_a_queue_at_the_stop_line_and_nobody_crosses():
    lamp = {"now": "red"}
    src = make(lamp)
    res = run(src, 60)
    assert all(c["s"] <= STOP_LINE_S + 1e-9 for c in src.cars)
    assert res.queue and res.queue >= 4
    for lane in (0, 1):
        ss = sorted((c["s"] for c in src.cars if c["lane"] == lane), reverse=True)
        assert all(a - b >= GAP_S - 1e-9 for a, b in zip(ss, ss[1:])), "vehicles overlap in the queue"
    assert all(p["v"] == 0 for p in res.positions if p["s"] >= STOP_LINE_S - 1e-6)


def test_green_drains_the_queue():
    lamp = {"now": "red"}
    src = make(lamp)
    queued = run(src, 60).queue
    lamp["now"] = "green"
    res = run(src, 20, t0=60)
    assert res.queue < queued
    assert any(p["v"] > 0 for p in res.positions)


def test_yellow_lets_a_vehicle_at_the_line_go_but_stops_one_further_back():
    lamp = {"now": "yellow"}
    src = make(lamp)
    src.cars = [{"id": 1, "s": STOP_LINE_S - 0.02, "lane": 0, "v": 0.1, "u": 0.1, "col": (1, 1, 1)},
                {"id": 2, "s": 0.3, "lane": 1, "v": 0.1, "u": 0.1, "col": (1, 1, 1)}]
    src.rng.random = lambda: 1.0    # no new vehicles
    for _ in range(80):
        src._drive(0.1)
    near, far = src.cars
    assert near["s"] > STOP_LINE_S
    assert far["s"] <= STOP_LINE_S


def test_queued_traffic_makes_way_for_an_ambulance_and_it_waits_only_at_the_line():
    lamp = {"now": "red"}
    src = make(lamp)
    run(src, 60)                                  # a red queue in both lanes
    src.amb_until = 60.0 + 30.0                   # an ambulance call on the test clock (trigger() uses the real one)
    t = 60.0
    for _ in range(200):                          # 20 s: it drives past the queue to the stop line
        src._step(t, 0.1)
        t += 0.1
    assert src.amb is not None and abs(src.amb["s"] - STOP_LINE_S) < 1e-6, "the ambulance waits at the stop line"
    assert all(c["s"] <= STOP_LINE_S + 1e-9 for c in src.cars), "nobody crosses on red"
    lamp["now"] = "green"                         # priority green
    for i in range(80):
        src._step(t, 0.1)
        t += 0.1
        if src.amb is None:
            break
    assert src.amb is None, "with the green the ambulance is through within 8 s"


def test_vehicles_drive_on_through_the_junction_after_the_green_and_leave_the_counts():
    lamp = {"now": "red"}
    src = make(lamp)
    queued = run(src, 60)
    lamp["now"] = "green"
    res = run(src, 15, t0=60)
    out = [p for p in res.positions if p.get("exiting")]
    assert out, "vehicles that crossed the line are still followed"
    assert all(p["s"] >= 1.1 and p["v"] > 0 for p in out), "past the view and moving"
    assert res.vehicles == len([p for p in res.positions if not p.get("exiting")])
    assert res.vehicles < queued.vehicles
