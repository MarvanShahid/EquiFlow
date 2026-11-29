from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Callable

import cv2


@dataclass
class AmbDet:
    track_id: int
    confidence: float
    cx: float  # centre, normalised 0..1
    cy: float
    bbox: tuple[int, int, int, int]


@dataclass
class FrameResult:
    vehicles: int                       # tracked vehicles this frame (inside the approach zone, if one is set)
    ambulances: list[AmbDet]            # confirmed ambulance tracks currently active
    new_confirmed: list[AmbDet]         # tracks that became confirmed on this frame
    annotated: Any = None               # BGR image with boxes drawn (numpy array)
    queue: int | None = None            # vehicles standing still inside the zone (None = no zone configured)
    lanes: dict | None = None           # lane id -> {vehicles, queued, queue_m} (None = no lanes configured)
    # every tracked box this frame: {"id", "cls" (detector class name), "p" (ambulance probability),
    # "state" ("ambulance" | "votes" | "vehicle"), "box": (x1, y1, x2, y2)}; used by cosim/detect.py's evaluation
    tracks: list[dict] | None = None
    # where each vehicle is along the approach, for the dashboard's 3D view (simulated sources only; None when the
    # source has no ground positions): {"id", "s" (0 = far end of the view, 1 = stop line), "lane" (0/1),
    # "v" (s per second), "type" ("car" | "ambulance"), "confirmed", "color" ("#rrggbb", as drawn in the feed),
    # "exiting" (true once it has left the view through the junction: s > 1.1, straight on; not counted)}
    positions: list[dict] | None = None


OnResult = Callable[[str, FrameResult, float], None]  # (approach, result, fps)


class BaseSource(threading.Thread):
    """One camera / video feed for one approach. Produces FrameResults and a
    JPEG of the latest annotated frame for the MJPEG stream."""

    kind = "base"

    def __init__(self, approach: str, on_result: OnResult, stream_width: int = 640, jpeg_quality: int = 70):
        super().__init__(daemon=True, name=f"src-{approach}")
        self.approach = approach
        self.on_result = on_result
        self.stream_width = stream_width
        self.jpeg_quality = jpeg_quality
        self._stop_evt = threading.Event()
        self._jpeg: bytes | None = None
        self._lock = threading.Lock()
        self.ok = False
        self.error: str | None = None
        self.fps = 0.0

    def stop(self) -> None:
        self._stop_evt.set()

    def latest_jpeg(self) -> bytes | None:
        with self._lock:
            return self._jpeg

    def publish_frame(self, frame, result: FrameResult, dt: float) -> None:
        if dt > 0:
            inst = 1.0 / dt
            self.fps = inst if self.fps == 0 else 0.8 * self.fps + 0.2 * inst
        h, w = frame.shape[:2]
        if w > self.stream_width:
            frame = cv2.resize(frame, (self.stream_width, int(h * self.stream_width / w)))
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])
        if ok:
            with self._lock:
                self._jpeg = buf.tobytes()
        self.on_result(self.approach, result, self.fps)

    def info(self) -> dict:
        return {"kind": self.kind, "ok": self.ok, "error": self.error, "fps": round(self.fps, 1)}
