"""Approach cameras for the CARLA co-simulation (used by cosim/bridge.py).

One RGB camera per inbound approach, mounted like a signal-mast camera: 6.5 m above the stop line, looking back up the
approach at the oncoming queue. Each is named by the compass side its traffic comes from (North, East, South, West),
the convention of the backend's camera junction.

Ground truth, for cosim/detect.py to score the detector against. Next to every RGB camera sits an instance
segmentation camera with the same pose, which labels each pixel with the CARLA actor it shows (actor id = G + 256 B).
The bridge tells this module which CARLA actor is which SUMO vehicle (id and type) and its full 3D box. For each frame
a vehicle's true box is the extent of its visible pixels; it counts as visible when that box is at least MIN_BOX_PX
in both directions and covers at least VISIBLE_FRACTION of the area its full 3D box projects to (less means it is
mostly hidden behind another vehicle or cut by the image edge). Both views come from the same render tick.

Frames are kept in order (the last BUFFER per camera), so the detector can take every frame in sequence, as a tracker
needs, rather than only the newest.

HTTP (port 8814; WSL forwards it to Windows, use 127.0.0.1 there):
  GET /cameras                       [{name, width, height, fov, location, yaw}]
  GET /frame/<name>?after=<frame>    the oldest buffered frame newer than <frame> (newest if omitted), as JPEG;
                                     headers X-Frame, X-Sim-Time (SUMO s), X-Truth (JSON), X-Skipped (frames that
                                     were newer than <frame> but have already left the buffer)
  GET /stream/<name>.mjpg            raw MJPEG, for a quick look in a browser
  GET /stream/overview.mjpg          the whole junction from above the south arm (dashboard 3D view)
  GET /overview.jpg                  its latest frame
  GET /status                        {"overview_age_s": seconds since CARLA last rendered (it keeps rendering
                                     between runs, so a large age means the CARLA server stopped), "cameras": n}"""
from __future__ import annotations

import io
import json
import logging
import math
import threading
import time
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import carla
import numpy as np
from PIL import Image

log = logging.getLogger("cosim.cameras")

WIDTH, HEIGHT, FOV = 1280, 720, 90.0
MOUNT_H = 6.5            # m above the road
PITCH = -14.0            # degrees, looking down the approach
SENSOR_TICK = 0.2        # simulated seconds between frames (5 frames per simulated second)
MAX_RANGE_M = 90.0
MIN_BOX_PX = 20          # the pipeline's own minimum box side (vision.min_side at 1920 px width, scaled)
VISIBLE_FRACTION = 0.5
BUFFER = 60              # frames kept per camera
JPEG_QUALITY = 90
POST_EFFECTS_OFF = ("motion_blur_intensity", "bloom_intensity", "lens_flare_intensity")


def compass(dx: float, dy_sumo: float) -> str:
    """Side of the junction a point lies on, in SUMO coordinates (y north)."""
    ang = math.degrees(math.atan2(dx, dy_sumo)) % 360.0        # 0 = north, clockwise
    return ["North", "East", "South", "West"][int(((ang + 45.0) % 360.0) // 90.0)]


class Camera:
    def __init__(self, name: str, rgb: carla.Sensor, seg: carla.Sensor, transform: carla.Transform):
        self.name, self.rgb, self.seg, self.transform = name, rgb, seg, transform
        self.world_to_cam = np.array(transform.get_inverse_matrix())
        self.f = WIDTH / (2.0 * math.tan(math.radians(FOV) / 2.0))
        self.lock = threading.Lock()
        self.frames: "OrderedDict[int, np.ndarray]" = OrderedDict()    # frame -> RGB
        self.segs: "OrderedDict[int, np.ndarray]" = OrderedDict()      # frame -> actor id per pixel
        self.truth: "OrderedDict[int, tuple[float, list]]" = OrderedDict()   # frame -> (sim time, candidates)

    @staticmethod
    def _push(buf: OrderedDict, frame: int, value) -> None:
        buf[frame] = value
        while len(buf) > BUFFER:
            buf.popitem(last=False)

    def on_rgb(self, img: carla.Image) -> None:
        a = np.frombuffer(img.raw_data, dtype=np.uint8).reshape(img.height, img.width, 4)[:, :, 2::-1].copy()
        with self.lock:
            self._push(self.frames, img.frame, a)

    def on_seg(self, img: carla.Image) -> None:
        a = np.frombuffer(img.raw_data, dtype=np.uint8).reshape(img.height, img.width, 4)
        ids = a[:, :, 1].astype(np.int32) | (a[:, :, 0].astype(np.int32) << 8)      # G + 256 B
        with self.lock:
            self._push(self.segs, img.frame, ids)

    def project(self, vertices: list[carla.Location]) -> tuple[float, float, float, float] | None:
        """Image box of the full 3D box (clipped to the image), or None when any corner is behind the lens."""
        pts = np.array([[v.x, v.y, v.z, 1.0] for v in vertices]).T
        cam = self.world_to_cam @ pts                  # UE camera frame: x forward, y right, z up
        if np.any(cam[0] < 0.5):
            return None
        u = WIDTH / 2.0 + self.f * cam[1] / cam[0]
        v = HEIGHT / 2.0 - self.f * cam[2] / cam[0]
        x1, x2, y1, y2 = max(0.0, u.min()), min(WIDTH, u.max()), max(0.0, v.min()), min(HEIGHT, v.max())
        if x2 <= x1 or y2 <= y1:
            return None
        return float(x1), float(y1), float(x2), float(y2)

    def truth_for(self, frame: int) -> list | None:
        """True boxes in this frame from the visible pixels of each candidate vehicle."""
        with self.lock:
            ids, cand = self.segs.get(frame), self.truth.get(frame)
        if ids is None or cand is None:
            return None
        out = []
        for c in cand[1]:
            ys, xs = np.nonzero(ids == (c["actor"] & 0xFFFF))
            if len(xs) == 0:
                continue
            box = [float(xs.min()), float(ys.min()), float(xs.max() + 1), float(ys.max() + 1)]
            w, h = box[2] - box[0], box[3] - box[1]
            p = c["projected"]
            full = max(1.0, (p[2] - p[0]) * (p[3] - p[1]))
            out.append({"id": c["id"], "type": c["type"], "box": box, "depth": c["depth"], "pixels": int(len(xs)),
                        "occluded": bool(w < MIN_BOX_PX or h < MIN_BOX_PX or w * h < VISIBLE_FRACTION * full)})
        return out


class ApproachCameras:
    def __init__(self, world: carla.World, centre_sumo: tuple[float, float], port: int, fps: float = 1.0 / SENSOR_TICK):
        self.world = world
        self.sensor_tick = 1.0 / fps          # simulated seconds between frames
        self.cams: dict[str, Camera] = {}
        self.boxes: dict[int, carla.BoundingBox] = {}           # actor id -> its model's bounding box
        self.sim_time = 0.0
        self._spawn(centre_sumo)
        self._spawn_overview(centre_sumo)
        self.server = ThreadingHTTPServer(("0.0.0.0", port), self._handler())
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True, name="camera-http").start()
        log.info("cameras %s (RGB + instance segmentation), frames on http://<host>:%d/frame/<name>",
                 sorted(self.cams), port)

    # ---- placement
    def _spawn(self, centre_sumo: tuple[float, float]) -> None:
        cx, cy = centre_sumo
        cmap = self.world.get_map()
        stops: dict[int, list[carla.Waypoint]] = {}
        for wp in cmap.generate_waypoints(1.0):     # last waypoint of every inbound lane before the junction
            if wp.is_junction or wp.lane_type != carla.LaneType.Driving:
                continue
            nxt = wp.next(1.0)
            if nxt and nxt[0].is_junction:
                stops.setdefault(wp.road_id, []).append(wp)
        lib = self.world.get_blueprint_library()

        def blueprint(kind: str):
            bp = lib.find(kind)
            for k, v in {"image_size_x": WIDTH, "image_size_y": HEIGHT, "fov": FOV, "sensor_tick": self.sensor_tick}.items():
                bp.set_attribute(k, str(v))
            return bp

        rgb_bp = blueprint("sensor.camera.rgb")
        # CARLA's default post-processing ghosts and washes out a continuously capturing camera here: vehicles are
        # moved by set_transform every substep, which the renderer's motion blur reads as extreme speed. A traffic
        # camera has none of these effects anyway.
        for attr in POST_EFFECTS_OFF:
            rgb_bp.set_attribute(attr, "0")
        seg_bp = blueprint("sensor.camera.instance_segmentation")
        for road, wps in stops.items():
            x = sum(w.transform.location.x for w in wps) / len(wps)
            y = sum(w.transform.location.y for w in wps) / len(wps)
            heading = wps[0].transform.rotation.yaw                    # direction of travel towards the junction
            name = compass(x - cx, -y - cy)
            r = math.radians(heading)
            loc = carla.Location(x=x + 3.0 * math.cos(r), y=y + 3.0 * math.sin(r), z=MOUNT_H)
            t = carla.Transform(loc, carla.Rotation(pitch=PITCH, yaw=heading + 180.0))
            cam = Camera(name, self.world.spawn_actor(rgb_bp, t), self.world.spawn_actor(seg_bp, t), t)
            cam.rgb.listen(cam.on_rgb)
            cam.seg.listen(cam.on_seg)
            self.cams[name] = cam

    def _spawn_overview(self, centre_sumo: tuple[float, float]) -> None:
        """A view of the whole junction for the dashboard (the same viewpoint as CARLA's own window): above the south
        arm, looking north. Viewing only; it is not scored and not listed in /cameras."""
        cx, cy = centre_sumo
        bp = self.world.get_blueprint_library().find("sensor.camera.rgb")
        # viewing only, so kept light: it shares the GPU with the approach cameras and the detector
        for k, v in {"image_size_x": 960, "image_size_y": 540, "fov": 80, "sensor_tick": 0.2}.items():
            bp.set_attribute(k, str(v))
        for attr in POST_EFFECTS_OFF:
            bp.set_attribute(attr, "0")
        t = carla.Transform(carla.Location(x=cx, y=-cy + 48.0, z=22.0), carla.Rotation(pitch=-24.0, yaw=-90.0))
        self.overview = self.world.spawn_actor(bp, t)
        self._overview_lock = threading.Lock()
        self._overview: tuple[int, np.ndarray] | None = None
        self._overview_at = 0.0   # wall clock of the last overview frame: stops when the CARLA server is gone

        def on_image(img: carla.Image) -> None:
            a = np.frombuffer(img.raw_data, dtype=np.uint8).reshape(img.height, img.width, 4)[:, :, 2::-1].copy()
            with self._overview_lock:
                self._overview = (img.frame, a)
                self._overview_at = time.monotonic()

        self.overview.listen(on_image)

    def overview_jpeg(self) -> tuple[int, bytes] | None:
        with self._overview_lock:
            latest = self._overview
        if latest is None:
            return None
        buf = io.BytesIO()
        Image.fromarray(latest[1]).save(buf, format="JPEG", quality=80)
        return latest[0], buf.getvalue()

    # ---- recorded by the bridge after every tick
    def record_truth(self, frame: int, sim_time: float, vehicles: dict) -> None:
        """vehicles: SUMO id -> (actor, transform applied this tick, SUMO vehicle type). Stores, per camera, the
        vehicles in range and in front of it with their full projected box; truth_for() turns them into true boxes
        from the segmentation of the same frame."""
        self.sim_time = sim_time
        for vid, (actor, t, vtype) in vehicles.items():
            if actor.id not in self.boxes:
                self.boxes[actor.id] = actor.bounding_box
        for cam in self.cams.values():
            cl = cam.transform.location
            cand = []
            for vid, (actor, t, vtype) in vehicles.items():
                if t.location.distance(cl) > MAX_RANGE_M:
                    continue
                p = cam.project(self.boxes[actor.id].get_world_vertices(t))
                if p is not None:
                    cand.append({"id": vid, "actor": actor.id, "type": vtype, "projected": p,
                                 "depth": round(t.location.distance(cl), 1)})
            with cam.lock:
                cam._push(cam.truth, frame, (sim_time, cand))

    def forget(self, actor_id: int) -> None:
        self.boxes.pop(actor_id, None)

    # ---- serving
    def frame(self, name: str, after: int | None) -> tuple[bytes, int, float, list | None, int] | None:
        cam = self.cams.get(name)
        if cam is None:
            return None
        with cam.lock:
            ready = [f for f in cam.frames if f in cam.segs and f in cam.truth]
            if not ready:
                return None
            if after is None:
                frame = ready[-1]
                skipped = 0
            else:
                newer = [f for f in ready if f > after]
                if not newer:
                    return None
                frame = newer[0]
                # frames newer than `after` that the buffer has already dropped (sensor frames are SENSOR_TICK apart)
                skipped = 0 if after < 0 else max(0, round((frame - after) / max(1, self._ticks_per_frame)) - 1)
            rgb = cam.frames[frame]
            sim_time = cam.truth[frame][0]
        truth = cam.truth_for(frame)
        buf = io.BytesIO()
        Image.fromarray(rgb).save(buf, format="JPEG", quality=JPEG_QUALITY)
        return buf.getvalue(), frame, sim_time, truth, skipped

    _ticks_per_frame = 1

    def set_tick(self, delta_s: float) -> None:
        """World tick length, to count frames the detector missed."""
        self._ticks_per_frame = max(1, round(self.sensor_tick / delta_s))

    def _handler(self):
        cams = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def _send(self, code, body: bytes, ctype: str, extra: dict | None = None):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Access-Control-Allow-Origin", "*")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                u = urlparse(self.path)
                p = u.path.strip("/").split("/")
                q = parse_qs(u.query)
                if p == ["cameras"]:
                    info = [{"name": c.name, "width": WIDTH, "height": HEIGHT, "fov": FOV,
                             "location": [round(c.transform.location.x, 1), round(-c.transform.location.y, 1), MOUNT_H],
                             "yaw": round(c.transform.rotation.yaw, 1)} for c in cams.cams.values()]
                    return self._send(200, json.dumps(info).encode(), "application/json")
                if len(p) == 2 and p[0] == "frame":
                    after = int(q["after"][0]) if "after" in q else None
                    f = cams.frame(p[1], after)
                    if f is None:
                        return self._send(404, b"no new frame", "text/plain")
                    jpg, frame, sim_time, truth, skipped = f
                    return self._send(200, jpg, "image/jpeg", {
                        "X-Frame": str(frame), "X-Sim-Time": f"{sim_time:.2f}", "X-Skipped": str(skipped),
                        "X-Truth": json.dumps(truth, separators=(",", ":")) if truth is not None else "null"})
                if p == ["status"]:
                    age = time.monotonic() - cams._overview_at if cams._overview_at else None
                    body = {"overview_age_s": round(age, 1) if age is not None else None, "cameras": len(cams.cams)}
                    return self._send(200, json.dumps(body).encode(), "application/json")
                if p == ["overview.jpg"]:
                    o = cams.overview_jpeg()
                    return self._send(200, o[1], "image/jpeg") if o else self._send(404, b"no frame", "text/plain")
                if len(p) == 2 and p[0] == "stream" and p[1].endswith(".mjpg"):
                    name = p[1][:-5]
                    self.send_response(200)
                    self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    last = -1
                    try:
                        while True:
                            f = cams.overview_jpeg() if name == "overview" else cams.frame(name, None)
                            if f and f[0 if name == "overview" else 1] != last:
                                last, jpg = (f[0], f[1]) if name == "overview" else (f[1], f[0])
                                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                                 + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n")
                            time.sleep(0.05)
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                        return
                return self._send(404, b"not found", "text/plain")

        return H

    def close(self) -> None:
        self.server.shutdown()
        try:
            self.overview.stop()
            self.overview.destroy()
        except Exception:  # noqa: BLE001
            pass
        for c in self.cams.values():
            for s in (c.rgb, c.seg):
                try:
                    s.stop()
                    s.destroy()
                except Exception:  # noqa: BLE001
                    pass
