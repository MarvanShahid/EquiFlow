"""Simulated camera: lets you build and demo the whole stack without GPUs,
weights or videos. It draws a synthetic road with moving cars and (on demand or
at random) an ambulance, and emits the same FrameResult the live pipeline does.

The cars obey the approach's signal: they follow each other, stop at the stop line on red (and on yellow when
they can still stop), queue behind one another and pull away when it turns green. So the counts and queues the
controller reads build up on red and drain on green, as at a real junction. Traffic makes way for an ambulance: it
drives between the two lanes, past queued cars, and waits only at the stop line until the signal lets it go."""
from __future__ import annotations

import random
import time
from typing import Callable

import cv2
import numpy as np

from ..config import SimCfg
from .types import AmbDet, BaseSource, FrameResult, OnResult

W, H = 640, 360
FPS = 10
# direction a vehicle travels on screen for each approach (they drive towards the junction)
VEC = {"North": (0, 1), "South": (0, -1), "East": (-1, 0), "West": (1, 0)}
# positions are s in 0..1 along the view, the junction end at 1
STOP_LINE_S = 0.88       # where the front vehicle's centre stops; the stop line is drawn just ahead of it
GAP_S = 0.12             # centre-to-centre spacing of queued vehicles
ACCEL = 0.12             # s per second^2: pulling away from a stop
STOPPED = 0.004          # below this speed (s per second) a vehicle counts as queued
YELLOW_GO_S = 0.06       # on yellow, a vehicle this close to the stop line carries on (it cannot stop)
AMB_LANE = 0.5           # the ambulance drives between lanes 0 and 1: queued cars pull aside for it
VIEW_END_S = 1.1         # a vehicle leaves the camera's view here, just past the stop line
EXIT_S = 2.8             # ... and is followed on, straight through the junction and up the far arm, to here


class SimSource(BaseSource):
    kind = "sim"

    def __init__(self, approach: str, cfg: SimCfg, on_result: OnResult, stream_width: int = 640,
                 jpeg_quality: int = 70, seed: int | None = None, lamp: Callable[[], str] | None = None):
        super().__init__(approach, on_result, stream_width, jpeg_quality)
        self.cfg = cfg
        self.rng = random.Random(seed)
        self.cars: list[dict] = []
        # vehicles that have left the view through the junction: no longer counted or drawn in the feed, but still
        # moving (straight on, at their own speed) for the dashboard's 3D view until they are well up the far arm
        self.exiting: list[dict] = []
        self.amb: dict | None = None
        self.amb_until = 0.0
        self.next_auto = time.monotonic() + self.rng.uniform(5, cfg.max_gap_s)
        self.track_ctr = 0
        self.ok = True
        self.vx, self.vy = VEC.get(approach, (0, 1))
        self._last_lamp = "green"
        self.lamp = lamp or (lambda: "green")   # the approach's signal as drivers see it (none: always go)

    # called by the API when an operator presses "Simulate ambulance"
    def trigger(self, duration_s: float | None = None) -> None:
        self.amb_until = time.monotonic() + (duration_s or self.cfg.ambulance_s)

    def run(self) -> None:
        dt = 1.0 / FPS
        while not self._stop_evt.is_set():
            t0 = time.monotonic()
            frame, res = self._step(t0, dt)
            self.publish_frame(frame, res, dt)
            self._stop_evt.wait(max(0.0, dt - (time.monotonic() - t0)))

    # ------------------------------------------------------------------
    def _lane_pos(self, s: float, lane: int) -> tuple[float, float]:
        """s in 0..1 along the direction of travel, lane 0/1 across."""
        if self.vx == 0:  # vertical road
            x = W * (0.42 + 0.16 * lane)
            y = H * (s if self.vy > 0 else 1 - s)
            return x, y
        y = H * (0.42 + 0.16 * lane)
        x = W * (s if self.vx > 0 else 1 - s)
        return x, y

    def _step(self, now: float, dt: float):
        if self.cfg.auto_ambulance and now >= self.next_auto and self.amb is None:
            self.trigger()
            self.next_auto = now + self.rng.uniform(self.cfg.min_gap_s, self.cfg.max_gap_s)

        amb_on = now < self.amb_until
        if amb_on and self.amb is None:
            self.track_ctr += 1
            self.amb = {"s": -0.05, "lane": AMB_LANE, "v": 0.09, "u": 0.09, "id": 1000 + self.track_ctr, "frames": 0,
                        "confirmed": False}
        self._drive(dt)
        for c in self.exiting:
            c["u"] = min(c["v"], c["u"] + ACCEL * dt)
            c["s"] += c["u"] * dt
        self.exiting = [c for c in self.exiting if c["s"] < EXIT_S]
        self.exiting += [dict(c, type="car") for c in self.cars if c["s"] >= VIEW_END_S]
        self.cars = [c for c in self.cars if c["s"] < VIEW_END_S]
        if self.amb is not None:
            self.amb["frames"] += 1
            if self.amb["s"] >= VIEW_END_S:      # through the junction: this call is over
                self.exiting.append(dict(self.amb, type="ambulance"))
                self.amb = None
                self.amb_until = 0.0
        if self.rng.random() < 0.18 and len(self.cars) < 20:
            lane = self.rng.randint(0, 1)
            back = min((c["s"] for c in self._lane(lane)), default=1.0)
            if back > -0.05 + GAP_S:          # room at the far end of the view (else the queue reaches past it)
                v = self.rng.uniform(0.07, 0.14)
                self.track_ctr += 1
                self.cars.append({"id": self.track_ctr, "s": -0.05, "lane": lane, "v": v, "u": v,
                                  "col": self.rng.choice([(90, 90, 200), (60, 160, 90), (170, 120, 60),
                                                          (150, 150, 150), (40, 160, 200)])})

        frame = self._draw_road()
        self._draw_stop_line(frame)
        for c in self.cars:
            self._draw_vehicle(frame, c, c["col"], f"id{int(c['s'] * 1000) % 97}")

        ambs: list[AmbDet] = []
        new: list[AmbDet] = []
        if self.amb is not None and -0.02 < self.amb["s"] < VIEW_END_S:
            x, y = self._lane_pos(self.amb["s"], self.amb["lane"])
            confirmed = self.amb["frames"] >= 5  # mimics the K-of-M voting delay
            bw, bh = self._size()
            det = AmbDet(self.amb["id"], 0.93, round(x / W, 4), round(y / H, 4),
                         (int(x - bw / 2), int(y - bh / 2), int(x + bw / 2), int(y + bh / 2)))
            if confirmed:
                ambs.append(det)
                if not self.amb["confirmed"]:
                    self.amb["confirmed"] = True
                    new.append(det)
            self._draw_vehicle(frame, self.amb, (245, 245, 245), f"AMBULANCE id{self.amb['id']}" if confirmed else "?",
                               red=confirmed, flash=int(now * 4) % 2)
        hexcol = lambda bgr: "#%02x%02x%02x" % (bgr[2], bgr[1], bgr[0])  # noqa: E731
        positions = [{"id": c["id"], "s": round(c["s"], 4), "lane": c["lane"], "v": round(c["u"], 4), "type": "car",
                      "confirmed": False, "color": hexcol(c["col"])} for c in self.cars]
        if self.amb is not None:
            a = self.amb
            positions.append({"id": a["id"], "s": round(a["s"], 4), "lane": a["lane"],
                              "v": round(a["u"], 4), "type": "ambulance",
                              "confirmed": bool(a["confirmed"]), "color": "#f5f5f5"})
        for c in self.exiting:
            amb = c["type"] == "ambulance"
            positions.append({"id": c["id"], "s": round(c["s"], 4), "lane": c["lane"], "v": round(c["u"], 4),
                              "type": c["type"], "confirmed": bool(c.get("confirmed")),
                              "color": "#f5f5f5" if amb else hexcol(c["col"]), "exiting": True})
        standing = self._lane(0) + self._lane(1) + ([self.amb] if self.amb is not None else [])
        queued = sum(1 for c in standing if c["u"] < STOPPED and 0 <= c["s"] <= STOP_LINE_S)
        return frame, FrameResult(vehicles=len(self.cars) + (1 if self.amb else 0), ambulances=ambs,
                                  new_confirmed=new, annotated=frame, queue=queued, positions=positions)

    def _lane(self, lane: int) -> list[dict]:
        out = [c for c in self.cars if c["lane"] == lane]
        if self.amb is not None and self.amb["lane"] == lane:
            out.append(self.amb)
        return out

    def _drive(self, dt: float) -> None:
        """Move every vehicle: up to its own speed (accelerating from a stop), never closer than GAP_S to the
        vehicle ahead in its lane, and not past the stop line unless the signal lets it go."""
        lamp = self.lamp()
        everyone = self._lane(0) + self._lane(1) + ([self.amb] if self.amb is not None else [])
        if lamp == "yellow" and self._last_lamp != "yellow":
            # drivers decide when the yellow comes on: those too close to stop carry on, everyone else stops
            for c in everyone:
                c["go"] = 0 <= STOP_LINE_S - c["s"] <= YELLOW_GO_S
        self._last_lamp = lamp

        def move(c: dict, limit: float) -> None:
            if c["s"] <= STOP_LINE_S and (lamp == "red" or (lamp == "yellow" and not c.get("go"))):
                limit = min(limit, STOP_LINE_S)
            u = min(c["v"], c.get("u", c["v"]) + ACCEL * dt)
            new = min(c["s"] + u * dt, max(c["s"], limit))
            c["u"] = (new - c["s"]) / dt if dt > 0 else 0.0
            c["s"] = new

        for lane in (0, 1):
            ahead = None
            for c in sorted(self._lane(lane), key=lambda c: -c["s"]):
                move(c, ahead["s"] - GAP_S if ahead is not None else 9.9)
                ahead = c
        if self.amb is not None:
            move(self.amb, 9.9)          # nothing in its way: the cars have pulled aside

    def _size(self) -> tuple[int, int]:
        return (22, 38) if self.vx == 0 else (38, 22)

    def _draw_road(self) -> np.ndarray:
        f = np.full((H, W, 3), (38, 40, 44), np.uint8)
        if self.vx == 0:
            cv2.rectangle(f, (int(W * 0.35), 0), (int(W * 0.65), H), (58, 60, 66), -1)
            for y in range(0, H, 30):
                cv2.line(f, (W // 2, y), (W // 2, y + 14), (200, 200, 200), 2)
        else:
            cv2.rectangle(f, (0, int(H * 0.35)), (W, int(H * 0.65)), (58, 60, 66), -1)
            for x in range(0, W, 30):
                cv2.line(f, (x, H // 2), (x + 14, H // 2), (200, 200, 200), 2)
        return f

    def _draw_stop_line(self, frame) -> None:
        """The stop line in the colour of the approach's signal, just ahead of where the front vehicle stops."""
        col = {"green": (80, 200, 60), "yellow": (30, 180, 245)}.get(self.lamp(), (60, 60, 235))
        bw, bh = self._size()
        x0, y0 = self._lane_pos(STOP_LINE_S, 0)
        if self.vx == 0:
            y = int(y0 + (bh / 2 + 4) * self.vy)
            cv2.line(frame, (int(W * 0.35), y), (int(W * 0.65), y), col, 4)
        else:
            x = int(x0 + (bw / 2 + 4) * self.vx)
            cv2.line(frame, (x, int(H * 0.35)), (x, int(H * 0.65)), col, 4)

    def _draw_vehicle(self, frame, c, color, label, red=False, flash=0):
        x, y = self._lane_pos(c["s"], c["lane"])
        bw, bh = self._size()
        p1, p2 = (int(x - bw / 2), int(y - bh / 2)), (int(x + bw / 2), int(y + bh / 2))
        cv2.rectangle(frame, p1, p2, color, -1)
        if red:
            cv2.rectangle(frame, p1, p2, (0, 0, 255), 2)
            bar = (0, 0, 255) if flash else (255, 80, 0)
            cv2.rectangle(frame, (p1[0], p1[1]), (p2[0], p1[1] + 5), bar, -1)
            cv2.putText(frame, label, (p1[0] - 20, max(p1[1] - 8, 16)), cv2.FONT_HERSHEY_SIMPLEX, 0.5,
                        (0, 0, 255), 2)
