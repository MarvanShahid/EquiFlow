"""Live vision: your two-model pipeline.

  Model 1  yolo26s (COCO)  + ByteTrack -> vehicle boxes with stable track IDs
  Model 2  cls_v4 classifier           -> p(ambulance) for each vehicle crop
  Voting   K of the last M frames      -> "confirmed ambulance"

The logic is the same as your tracking script. Differences for a long-running
service: per-track history is pruned, and each approach owns its detector (so
ByteTrack state is not shared) while the small classifier is shared behind a lock.

ultralytics is imported lazily so the backend still starts (in sim mode) on a
machine without it."""
from __future__ import annotations

import math
import threading
import time
from collections import defaultdict, deque

import cv2
import numpy as np

from ..config import VisionCfg
from .lanes import LaneModel
from .types import AmbDet, BaseSource, FrameResult, OnResult

PRUNE_AFTER_FRAMES = 300


class SharedClassifier:
    def __init__(self, cfg: VisionCfg):
        from . import gpu_compat
        gpu_compat.apply()             # blocked torchvision CUDA ops / lap DLL: see vision/gpu_compat.py
        from ultralytics import YOLO  # lazy
        self.cfg = cfg
        self.model = YOLO(cfg.cls_weights)
        names = self.model.names
        self.amb_idx = next(k for k, v in names.items() if v == "ambulance")
        self._lock = threading.Lock()

    def prob_ambulance(self, crops: list[np.ndarray]) -> list[float]:
        with self._lock:  # one GPU call at a time
            res = self.model.predict(crops, imgsz=self.cfg.cls_imgsz, device=self.cfg.device, verbose=False)
        return [r.probs.data[self.amb_idx].item() for r in res]


class DirectionTracker:
    """Detect -> track -> classify -> vote, for one approach."""

    def __init__(self, cfg: VisionCfg, classifier: SharedClassifier, zone: list[list[float]] | None = None,
                 lanes: list[dict] | None = None, calibration: dict | None = None):
        from . import gpu_compat
        gpu_compat.apply()
        from ultralytics import YOLO  # lazy
        self.cfg = cfg
        self.cls = classifier
        self.det = YOLO(cfg.det_weights)
        self.zone = np.array(zone, dtype=np.float32) if zone and len(zone) >= 3 else None
        self.lanes = LaneModel(lanes, calibration) if lanes else None    # calibrated lane-level queues
        self._reset_state()

    def in_zone(self, x: float, y: float, W: int, H: int) -> bool:
        if self.zone is None:
            return True
        poly = (self.zone * np.array([W, H], dtype=np.float32)).reshape(-1, 1, 2)
        return cv2.pointPolygonTest(poly, (float(x), float(y)), False) >= 0

    def _reset_state(self) -> None:
        c = self.cfg
        self.votes: dict[int, deque] = defaultdict(lambda: deque(maxlen=c.m))
        self.probs: dict[int, deque] = defaultdict(lambda: deque(maxlen=c.m))
        self.centers: dict[int, deque] = defaultdict(lambda: deque(maxlen=15))
        self.last_frame: dict[int, int] = {}
        self.active: set[int] = set()
        self.confirmed: set[int] = set()
        self.frame_no = 0

    def reset(self) -> None:
        """Call when a video loops: forget tracks and restart ByteTrack."""
        self._reset_state()
        self.det.predictor = None  # next .track() builds a fresh tracker
        try:
            from ultralytics.trackers.basetrack import BaseTrack
            BaseTrack.reset_id()
        except Exception:  # noqa: BLE001
            pass

    def process(self, frame: np.ndarray) -> FrameResult:
        c = self.cfg
        H, W = frame.shape[:2]
        self.frame_no += 1
        min_side = c.min_side * W / 1920
        thick, fscale = max(2, W // 600), max(0.6, W / 1800)

        r = self.det.track(source=frame, tracker="bytetrack.yaml", persist=True, imgsz=c.imgsz,
                           conf=c.det_conf, classes=c.vehicle_classes, device=c.device, verbose=False)[0]

        crops, keep, cls_of = [], [], {}
        if r.boxes is not None and r.boxes.id is not None:
            ids = r.boxes.id.int().cpu().tolist()
            cls = getattr(r.boxes, "cls", None)          # detector class per box, when the result carries it
            label_of = getattr(r, "names", None) or {}
            names = ([label_of.get(int(k), "vehicle") for k in cls.int().cpu().tolist()] if cls is not None
                     else ["vehicle"] * len(ids))
            for tid, name, (x1, y1, x2, y2) in zip(ids, names, r.boxes.xyxy.cpu().numpy()):
                cls_of[int(tid)] = name
                bw, bh = x2 - x1, y2 - y1
                if min(bw, bh) < min_side:
                    continue
                cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
                a = int(max(0, cx - bw / 2 * (1 + c.pad)))
                b = int(max(0, cy - bh / 2 * (1 + c.pad)))
                e = int(min(W, cx + bw / 2 * (1 + c.pad)))
                d = int(min(H, cy + bh / 2 * (1 + c.pad)))
                crop = frame[b:d, a:e]
                if crop.size == 0:
                    continue
                crops.append(crop)
                keep.append((int(tid), int(x1), int(y1), int(x2), int(y2)))

        ps = self.cls.prob_ambulance(crops) if crops else []
        seen: dict[int, tuple] = {}
        tracks: list[dict] = []
        new_confirmed: list[AmbDet] = []
        in_zone = queued = 0
        lane_pts: list[tuple[float, float, bool]] = []
        if self.zone is not None:
            poly = (self.zone * np.array([W, H], dtype=np.float32)).astype(np.int32).reshape(-1, 1, 2)
            cv2.polylines(frame, [poly], True, (255, 160, 0), thick)
        if self.lanes is not None:
            for ln in self.lanes.lanes:
                poly = (ln.polygon * np.array([W, H], dtype=np.float32)).astype(np.int32).reshape(-1, 1, 2)
                cv2.polylines(frame, [poly], True, (255, 220, 120), max(1, thick - 1))

        for (tid, x1, y1, x2, y2), p in zip(keep, ps):
            self.last_frame[tid] = self.frame_no
            self.probs[tid].append(p)
            self.votes[tid].append(int(p >= c.th_frame))
            self.centers[tid].append(((x1 + x2) / 2, (y1 + y2) / 2))
            n_votes = sum(self.votes[tid])
            (xa, ya), (xb, yb) = self.centers[tid][0], self.centers[tid][-1]
            moved = math.hypot(xb - xa, yb - ya)
            recent = list(self.centers[tid])[-c.queue_frames:]
            stationary = len(recent) >= 2 and (math.hypot(recent[-1][0] - recent[0][0], recent[-1][1] - recent[0][1])
                                               / (len(recent) - 1)) <= c.queue_max_move * W
            if self.lanes is not None:                        # bottom-centre = where it touches the road
                lane_pts.append((((x1 + x2) / 2) / W, y2 / H, stationary))
            if self.in_zone((x1 + x2) / 2, y2, W, H):          # bottom-centre = where it is on the road
                in_zone += 1
                if stationary:
                    queued += 1

            if (tid not in self.active and n_votes >= c.k
                    and float(np.mean(self.probs[tid])) >= c.mean_min and moved >= c.min_move * W):
                self.active.add(tid)
                if tid not in self.confirmed:
                    self.confirmed.add(tid)
                    new_confirmed.append(self._det(tid, p, x1, y1, x2, y2, W, H))
            elif tid in self.active and n_votes <= c.release:
                self.active.discard(tid)

            name = cls_of.get(tid, "vehicle")
            if tid in self.active:
                color, label, state = (0, 0, 255), f"AMBULANCE id{tid} p{p:.2f}", "ambulance"
            elif n_votes > 0:
                color, label, state = (0, 255, 255), f"? {name} id{tid} p{p:.2f}", "votes"
            else:
                color, label, state = (0, 200, 0), f"{name} id{tid} p{p:.2f}", "vehicle"
            tracks.append({"id": tid, "cls": name, "p": round(float(p), 3), "state": state, "box": (x1, y1, x2, y2)})
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, thick)
            cv2.putText(frame, label, (x1, max(y1 - 6, 20)), cv2.FONT_HERSHEY_SIMPLEX, fscale, color, thick)
            seen[tid] = (p, x1, y1, x2, y2)

        # tracks that are active but not in this frame's detections stay active until released
        ambulances = [self._det(t, *seen[t], W, H) for t in self.active if t in seen]
        if self.frame_no % 100 == 0:
            self._prune()
        lanes = self.lanes.measure(lane_pts) if self.lanes is not None else None
        if lanes is not None:
            for ln in self.lanes.lanes:                       # lane queue label at its stop line
                r, at = lanes[ln.id], (ln.stop_line[0] if ln.stop_line is not None else ln.polygon[0])
                txt = f"{ln.id}: {r['queued']}q" + (f" {r['queue_m']:.0f} m" if r["queue_m"] is not None else "")
                cv2.putText(frame, txt, (int(at[0] * W), int(at[1] * H) - 6), cv2.FONT_HERSHEY_SIMPLEX,
                            fscale * 0.8, (255, 220, 120), max(1, thick - 1))
        if self.zone is None and lanes is not None:           # lanes but no zone: the lanes are the approach
            return FrameResult(vehicles=sum(r["vehicles"] for r in lanes.values()), ambulances=ambulances,
                               new_confirmed=new_confirmed, annotated=frame,
                               queue=sum(r["queued"] for r in lanes.values()), lanes=lanes, tracks=tracks)
        if self.zone is None:
            return FrameResult(vehicles=len(keep), ambulances=ambulances, new_confirmed=new_confirmed,
                               annotated=frame, tracks=tracks)
        return FrameResult(vehicles=in_zone, ambulances=ambulances, new_confirmed=new_confirmed, annotated=frame,
                           queue=queued, lanes=lanes, tracks=tracks)

    @staticmethod
    def _det(tid, p, x1, y1, x2, y2, W, H) -> AmbDet:
        return AmbDet(track_id=tid, confidence=float(p), cx=round(((x1 + x2) / 2) / W, 4),
                      cy=round(((y1 + y2) / 2) / H, 4), bbox=(x1, y1, x2, y2))

    def _prune(self) -> None:
        for tid in [t for t, f in self.last_frame.items() if self.frame_no - f > PRUNE_AFTER_FRAMES]:
            for d in (self.votes, self.probs, self.centers, self.last_frame):
                d.pop(tid, None)
            self.active.discard(tid)


class LiveSource(BaseSource):
    kind = "live"

    def __init__(self, approach: str, source: str, tracker: DirectionTracker, cfg: VisionCfg,
                 on_result: OnResult, loop_video: bool | None = None):
        super().__init__(approach, on_result, cfg.stream_width, cfg.jpeg_quality)
        self.source = int(source) if str(source).isdigit() else source
        self.tracker = tracker
        self.cfg = cfg
        is_file = isinstance(self.source, str) and not self.source.lower().startswith(("rtsp://", "http://", "https://"))
        self.loop_video = is_file if loop_video is None else loop_video

    def run(self) -> None:
        while not self._stop_evt.is_set():
            cap = cv2.VideoCapture(self.source)
            if not cap.isOpened():
                self.ok, self.error = False, f"cannot open source: {self.source}"
                self._stop_evt.wait(3.0)
                continue
            self.ok, self.error = True, None
            native_fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
            interval = 1.0 / native_fps
            n = 0
            next_t = time.monotonic()
            while not self._stop_evt.is_set():
                ok, frame = cap.read()
                if not ok:
                    break
                n += 1
                t0 = time.monotonic()
                if n % max(1, self.cfg.process_every) == 0:
                    try:
                        res = self.tracker.process(frame)
                    except Exception as e:  # noqa: BLE001 - keep the feed alive
                        self.error = f"inference error: {e}"
                        continue
                    self.publish_frame(frame, res, time.monotonic() - t0)
                # keep real-time pace for files; if inference is slower than the video, drop frames
                next_t += interval
                lag = time.monotonic() - next_t
                if lag > 0:
                    for _ in range(min(5, int(lag / interval))):
                        cap.grab()
                    next_t = time.monotonic()
                else:
                    self._stop_evt.wait(-lag)
            cap.release()
            if self.loop_video and not self._stop_evt.is_set():
                self.tracker.reset()
            elif not self._stop_evt.is_set():
                self.ok, self.error = False, "stream ended; reconnecting"
                self._stop_evt.wait(3.0)
