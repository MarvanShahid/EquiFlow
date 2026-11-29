"""Runs EquiFlow's own vision pipeline on the CARLA approach cameras and scores it against SUMO's ground truth.

The pipeline is the backend's, unchanged (backend/app/vision/live.py): yolo26s + ByteTrack find and track vehicles,
the cls_v5_img128 classifier scores each crop, and the K-of-M vote confirms ambulances, with the weights and
thresholds of backend/config.live.yaml. Run it where the GPU stack is (Windows here):

    python cosim/detect.py                       # bridge at http://127.0.0.1:8814, serves on :8815

Each camera frame from cosim/cameras.py comes with the true boxes of the SUMO vehicles in view at that frame. Every
processed frame is scored: a detection matches a visible true box at IoU >= 0.5 (one to one, best first). True boxes
come from CARLA's instance segmentation (the pixels each vehicle really occupies); visible = at least half of its
projected 3D box shows and it is at least the pipeline's minimum box size. Frames are taken in order, every one, as
the tracker needs; frames that leave the bridge's buffer before the pipeline gets to them are counted as skipped. The annotated feed shows the
pipeline's boxes (class, track id, ambulance probability; red = confirmed ambulance) and outlines in magenta every
visible vehicle it missed.

The detections are for viewing and evaluation: the signals stay under the SUMO-side controller, which uses its own
virtual cameras.

HTTP (port 8815):
  GET /cameras                   names
  GET /annotated/<name>.jpg      latest annotated frame         GET /annotated/<name>.mjpg   MJPEG stream
  GET /stats                     per camera and overall: precision, recall, mean IoU, class accuracy, ambulance
                                 confirmation, processing time, latest detections"""
from __future__ import annotations

import argparse
import json
import logging
import math
import queue
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import load_config  # noqa: E402
from app.vision.live import DirectionTracker, SharedClassifier  # noqa: E402

log = logging.getLogger("cosim.detect")
IOU_MATCH = 0.5
# COCO class the detector reports -> SUMO vehicle type it should be (an ambulance is a COCO car or truck; whether it is
# an ambulance is the classifier's and the vote's job, scored separately)
SAME_TYPE = {"car": {"car"}, "motorcycle": {"motorcycle"}, "bus": {"bus"}, "truck": {"truck"}}


def iou(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)


def covers(det, true_box) -> bool:
    w = min(det[2], true_box[2]) - max(det[0], true_box[0])
    h = min(det[3], true_box[3]) - max(det[1], true_box[1])
    area = (true_box[2] - true_box[0]) * (true_box[3] - true_box[1])
    return w > 0 and h > 0 and w * h >= 0.5 * area


class Score:
    def __init__(self):
        self.frames = self.tp = self.fp = self.fn = 0
        self.iou_sum = 0.0
        self.cls_ok = self.cls_n = 0
        self.amb_seen = self.amb_confirmed = self.false_amb = 0
        self.ms_sum = 0.0
        self.skipped = 0          # camera frames that left the bridge's buffer before the pipeline got to them
        self.amb_p_sum = 0.0      # classifier's p(ambulance) on frames where a true ambulance was detected
        # recall by true box size (sqrt of area, as in COCO): small < 32 px, medium 32-96, large >= 96
        self.tp_small = self.fn_small = self.tp_medium = self.fn_medium = self.tp_large = self.fn_large = 0

    def add(self, other: "Score") -> None:
        for k, v in vars(other).items():
            setattr(self, k, getattr(self, k) + v)

    def summary(self) -> dict:
        d = lambda a, b: round(a / b, 3) if b else None  # noqa: E731
        return {"frames": self.frames, "true_positives": self.tp, "false_positives": self.fp, "missed": self.fn,
                "precision": d(self.tp, self.tp + self.fp), "recall": d(self.tp, self.tp + self.fn),
                "mean_iou": d(self.iou_sum, self.tp), "class_accuracy": d(self.cls_ok, self.cls_n),
                "ambulance_frames": self.amb_seen, "ambulance_confirmed_frames": self.amb_confirmed,
                "false_ambulance_frames": self.false_amb,
                "ambulance_mean_p": d(self.amb_p_sum, self.amb_seen),
                "recall_small": d(self.tp_small, self.tp_small + self.fn_small),
                "recall_medium": d(self.tp_medium, self.tp_medium + self.fn_medium),
                "recall_large": d(self.tp_large, self.tp_large + self.fn_large),
                "ms_per_frame": d(self.ms_sum, self.frames), "frames_skipped": self.skipped}


class CameraRun:
    def __init__(self, name: str, cfg, classifier):
        self.name = name
        self.tracker = DirectionTracker(cfg, classifier)
        self.min_side = cfg.min_side
        self.last_frame = -1
        self.score = Score()
        self.annotated = None            # latest annotated frame (encoded to JPEG only when someone asks)
        self.latest: dict = {}
        self.queue: "queue.Queue" = queue.Queue(maxsize=30)
        self.first_y: dict[int, float] = {}   # track id -> box bottom (fraction of image height) when first seen


# --drive-signals sends only ambulances coming towards the junction. Each CARLA camera sits at the stop line and looks
# up its approach, so an inbound vehicle moves down the image and an outbound one (leaving the junction on this arm's
# other lanes) moves up. A confirmed track is sent once its box bottom has moved down by APPROACH_DY (fraction of the
# image height) since it was first seen; that stays true while it waits at a red light.
APPROACH_DY = 0.02


class Detector:
    def __init__(self, args):
        self.args = args
        self.cfg = load_config(str(ROOT / "backend" / args.config)).vision
        if args.cls_weights:                       # e.g. the CARLA-tuned classifier; the live config is not changed
            self.cfg.cls_weights = str(Path(args.cls_weights).resolve())
        log.info("pipeline: %s + ByteTrack, classifier %s (%d px), vote %d of %d, mean >= %.2f, device %s",
                 Path(self.cfg.det_weights).name, Path(self.cfg.cls_weights).parent.parent.name, self.cfg.cls_imgsz,
                 self.cfg.k, self.cfg.m, self.cfg.mean_min, self.cfg.device)
        self.classifier = SharedClassifier(self.cfg)
        self.runs: dict[str, CameraRun] = {}
        self.lock = threading.Lock()
        # --drive-signals: confirmed ambulances go to the backend, whose SUMO junction then takes its priority
        # decision from them (a run started with vision 'carla'); sent from their own thread, never blocking the GPU
        self.signals = {"enabled": bool(args.drive_signals), "sent": 0, "failed": 0, "last_error": None,
                        "suppressed_outbound": 0}
        self.outbox: "queue.Queue" = queue.Queue(maxsize=500)
        if args.drive_signals:
            threading.Thread(target=self._send_loop, daemon=True, name="signals").start()
            log.info("driving signals: confirmed ambulances -> %s/api/sumo/detections", args.backend)

    def _send_loop(self) -> None:
        while True:
            body = self.outbox.get()
            try:
                req = urllib.request.Request(self.args.backend + "/api/sumo/detections", json.dumps(body).encode(),
                                             {"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=3).read()
                self.signals["sent"] += 1
            except Exception as e:  # noqa: BLE001 - a backend that is down or a run without vision 'carla'
                self.signals["failed"] += 1
                self.signals["last_error"] = str(e)[:200]

    def bridge(self, path: str, timeout: float = 5.0):
        return urllib.request.urlopen(f"{self.args.bridge}{path}", timeout=timeout)

    def wait_for_cameras(self) -> list[str]:
        log.info("waiting for the bridge's cameras at %s", self.args.bridge)
        while True:
            try:
                names = [c["name"] for c in json.load(self.bridge("/cameras"))]
                if names:
                    return names
            except OSError:
                pass
            time.sleep(2.0)

    def fetch(self, run: CameraRun) -> None:
        """Per camera thread: pulls every frame in order (as ByteTrack needs) and queues it, so the GPU loop never
        waits on the network or on JPEG decoding."""
        last_new = time.monotonic()
        while True:
            try:
                r = self.bridge(f"/frame/{run.name}?after={run.last_frame}")
            except OSError as e:
                if getattr(e, "code", 404) != 404:   # 404 = no new frame yet; anything else is a bridge error
                    log.warning("camera %s: bridge error %s", run.name, e)
                # CARLA restarted (its frame numbers start again from a small number): nothing will ever be newer
                # than our last frame, so start over from the bridge's oldest buffered frame
                if time.monotonic() - last_new > 3.0 and run.last_frame >= 0:
                    try:
                        latest = int(self.bridge(f"/frame/{run.name}").headers.get("X-Frame", "-1"))
                    except OSError:
                        latest = -1
                    if 0 <= latest < run.last_frame:
                        log.info("camera %s: CARLA frame numbers restarted (%d after %d), following the new run",
                                 run.name, latest, run.last_frame)
                        run.last_frame = -1
                    last_new = time.monotonic()
                time.sleep(0.02)
                continue
            last_new = time.monotonic()
            frame_no = int(r.headers.get("X-Frame", "-1"))
            if frame_no <= run.last_frame:
                continue
            run.last_frame = frame_no
            item = (frame_no, int(r.headers.get("X-Skipped", "0")), float(r.headers.get("X-Sim-Time", "0")),
                    json.loads(r.headers.get("X-Truth", "null")) or [],
                    cv2.imdecode(np.frombuffer(r.read(), np.uint8), cv2.IMREAD_COLOR))
            run.queue.put(item)              # blocks when the GPU loop is behind; the bridge then counts skips

    def step(self, run: CameraRun) -> bool:
        try:
            frame_no, skipped, sim_time, truth, img = run.queue.get_nowait()
        except queue.Empty:
            return False
        run.score.skipped += skipped
        t0 = time.perf_counter()
        res = run.tracker.process(img)
        ms = (time.perf_counter() - t0) * 1000.0
        if self.signals["enabled"]:
            H = img.shape[0]
            for t in res.tracks or []:
                y2 = t["box"][3] / H
                y0 = run.first_y.setdefault(t["id"], y2)
                if len(run.first_y) > 5000:            # forget old tracks
                    for k in list(run.first_y)[:2500]:
                        run.first_y.pop(k, None)
                if t["state"] != "ambulance":          # not confirmed by the K-of-M vote
                    continue
                if y2 - y0 < APPROACH_DY:              # leaving the junction, or not yet seen moving towards it
                    self.signals["suppressed_outbound"] += 1
                    continue
                try:
                    self.outbox.put_nowait({"approach": run.name, "track_id": int(t["id"]),
                                            "p": round(float(t["p"]), 3), "sim_time": float(sim_time)})
                except queue.Full:
                    self.signals["failed"] += 1
        self.evaluate(run, res, truth, img, sim_time, frame_no, ms)
        return True

    def evaluate(self, run: CameraRun, res, truth: list, img, sim_time: float, frame_no: int, ms: float) -> None:
        H, W = img.shape[:2]
        min_side = run.min_side * W / 1920
        visible = [t for t in truth if not t["occluded"]
                   and min(t["box"][2] - t["box"][0], t["box"][3] - t["box"][1]) >= min_side]
        dets = res.tracks or []
        pairs = sorted(((iou(d["box"], t["box"]), i, j) for i, d in enumerate(dets) for j, t in enumerate(visible)),
                       reverse=True)
        used_d, used_t, matches = set(), set(), []
        for v, i, j in pairs:
            if v < IOU_MATCH:
                break
            if i in used_d or j in used_t:
                continue
            used_d.add(i)
            used_t.add(j)
            matches.append((dets[i], visible[j], v))
        s = Score()
        s.frames, s.ms_sum = 1, ms
        s.tp = len(matches)
        # detecting a vehicle that is there but not counted as visible (mostly hidden, cut by the image edge, tiny) is
        # not an error: a detection covering at least half of such a vehicle's visible pixels' box is not a false one
        hidden = [t for t in truth if t not in visible]
        s.fp = sum(1 for i, d in enumerate(dets) if i not in used_d
                   and not any(covers(d["box"], t["box"]) for t in hidden))
        s.fn = len(visible) - len(used_t)
        def size(t):
            a = math.sqrt(max(0.0, (t["box"][2] - t["box"][0]) * (t["box"][3] - t["box"][1])))
            return "small" if a < 32 else "medium" if a < 96 else "large"
        for j, t in enumerate(visible):
            k = ("tp_" if j in used_t else "fn_") + size(t)
            setattr(s, k, getattr(s, k) + 1)
        for d, t, v in matches:
            s.iou_sum += v
            if t["type"] == "ambulance":
                s.amb_p_sum += d["p"]
            if t["type"] != "ambulance":
                s.cls_n += 1
                s.cls_ok += t["type"] in SAME_TYPE.get(d["cls"], set())
            else:
                s.amb_seen += 1
                s.amb_confirmed += d["state"] == "ambulance"
            if d["state"] == "ambulance" and t["type"] != "ambulance":
                s.false_amb += 1
        # draw what was missed, and a header
        frame = res.annotated if res.annotated is not None else img
        for j, t in enumerate(visible):
            if j not in used_t:
                x1, y1, x2, y2 = (int(c) for c in t["box"])
                cv2.rectangle(frame, (x1, y1), (x2, y2), (255, 0, 255), 2)
                cv2.putText(frame, f"missed {t['type']}", (x1, max(18, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                            (255, 0, 255), 2)
        run.score.add(s)
        tot = run.score.summary()
        head = (f"CARLA {run.name} | SUMO t={sim_time:6.1f}s | detected {len(dets)} | visible {len(visible)} | "
                f"P {tot['precision'] if tot['precision'] is not None else '-'} "
                f"R {tot['recall'] if tot['recall'] is not None else '-'} | {ms:.0f} ms")
        cv2.rectangle(frame, (0, 0), (W, 34), (20, 20, 20), -1)
        cv2.putText(frame, head, (10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (240, 240, 240), 2)
        with self.lock:
            run.annotated = frame
            run.latest = {"frame": frame_no, "sim_time": sim_time, "visible": len(visible),
                          "detections": [{k: d[k] for k in ("id", "cls", "p", "state")} | {"box": list(d["box"])}
                                         for d in dets],
                          "missed": [t["type"] for j, t in enumerate(visible) if j not in used_t],
                          # the ground truth this frame was scored against (CARLA instance segmentation), so a
                          # client can check the scoring without fetching the frame again
                          "truth": [{"id": t["id"], "type": t["type"], "box": [round(v) for v in t["box"]],
                                     "occluded": t["occluded"]} for t in truth]}

    def jpeg(self, run: CameraRun) -> bytes | None:
        with self.lock:
            frame = run.annotated
        if frame is None:
            return None
        ok, jpg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        return jpg.tobytes() if ok else None

    def stats(self) -> dict:
        with self.lock:
            total = Score()
            out = {}
            for n, r in self.runs.items():
                total.add(r.score)
                out[n] = {"score": r.score.summary(), "latest": r.latest}
            return {"cameras": out, "overall": total.summary(), "iou_threshold": IOU_MATCH,
                    "classifier": Path(self.cfg.cls_weights).parent.parent.name, "signals": dict(self.signals)}

    def run(self) -> None:
        for name in self.wait_for_cameras():
            self.runs[name] = CameraRun(name, self.cfg, self.classifier)
            threading.Thread(target=self.fetch, args=(self.runs[name],), daemon=True, name=f"fetch-{name}").start()
        log.info("running the pipeline on cameras %s", sorted(self.runs))
        self.serve()
        last = time.monotonic()
        while True:
            busy = False
            for run in self.runs.values():        # one GPU, one camera at a time
                busy |= self.step(run)
            if not busy:
                time.sleep(0.02)
            if time.monotonic() - last > 10:
                last = time.monotonic()
                o = self.stats()["overall"]
                log.info("frames %d (skipped %d) | precision %s recall %s (small %s, medium %s, large %s) mean IoU %s | "
                         "class accuracy %s | ambulance confirmed %s/%s frames (mean p %s), false %s | %s ms/frame",
                         o["frames"], o["frames_skipped"], o["precision"], o["recall"], o["recall_small"],
                         o["recall_medium"], o["recall_large"], o["mean_iou"], o["class_accuracy"],
                         o["ambulance_confirmed_frames"], o["ambulance_frames"], o["ambulance_mean_p"],
                         o["false_ambulance_frames"], o["ms_per_frame"])

    def serve(self) -> None:
        det = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def _send(self, code, body: bytes, ctype: str):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                p = self.path.split("?")[0].strip("/").split("/")
                if p == ["cameras"]:
                    return self._send(200, json.dumps(sorted(det.runs)).encode(), "application/json")
                if p == ["stats"]:
                    return self._send(200, json.dumps(det.stats()).encode(), "application/json")
                if len(p) == 2 and p[0] == "annotated":
                    name, ext = p[1].rsplit(".", 1) if "." in p[1] else (p[1], "jpg")
                    run = det.runs.get(name)
                    if run is None:
                        return self._send(404, b"no such camera", "text/plain")
                    if ext == "jpg":
                        jpg = det.jpeg(run)
                        return self._send(200, jpg, "image/jpeg") if jpg else self._send(404, b"no frame", "text/plain")
                    self.send_response(200)
                    self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    last = None
                    try:
                        while True:
                            with det.lock:
                                current = run.annotated
                            jpg = det.jpeg(run) if current is not None and current is not last else None
                            if jpg is not None:
                                last = current
                                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                                 + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                            time.sleep(0.05)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        return
                return self._send(404, b"not found", "text/plain")

        srv = ThreadingHTTPServer(("0.0.0.0", self.args.port), H)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True, name="detect-http").start()
        log.info("annotated feeds on http://localhost:%d/annotated/<camera>.mjpg, statistics on /stats", self.args.port)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--bridge", default="http://127.0.0.1:8814",
                   help="cosim/bridge.py camera server (127.0.0.1, not localhost: Windows tries IPv6 first, a 2 s stall per request)")
    p.add_argument("--config", default="config.live.yaml", help="backend config with the vision settings")
    p.add_argument("--port", type=int, default=8815)
    p.add_argument("--cls-weights", help="classifier weights to use instead of the config's (e.g. "
                   "Projects/runs/cls_v6_carla/weights/best.pt)")
    p.add_argument("--drive-signals", action="store_true",
                   help="send confirmed ambulances to the backend (POST /api/sumo/detections): with a run started "
                        "with vision 'carla', SUMO's priority at the camera junction then comes from this pipeline")
    p.add_argument("--backend", default="http://127.0.0.1:8000")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        Detector(args).run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
