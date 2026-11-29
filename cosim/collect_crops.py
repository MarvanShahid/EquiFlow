"""Collect labelled vehicle crops from the CARLA approach cameras, for training and testing the ambulance classifier
on CARLA's vehicles (its ambulance is a North American model the Pakistani training data does not contain).

Labels need no hand work: every frame from the bridge carries the true box of each SUMO vehicle in view (from
CARLA's instance segmentation) and its SUMO type, so a crop is "ambulance" when the SUMO vehicle is an ambulance and
"other_vehicle" otherwise. Crops are cut like the live pipeline cuts them (box + 12 % padding). Only vehicles the
scorer counts as visible are kept (not occluded, at least 20 px), and only every Nth frame of each vehicle in each
camera, so a vehicle does not fill the set with near-identical crops.

    python cosim/collect_crops.py --tag s11 --minutes 8 --dispatch          # while a carla=true run is going

Output: Projects/crops_carla/raw/<tag>/{ambulance,other_vehicle}/<tag>_<camera>_<frame>_<sumo id>.jpg and
manifest.csv. Which tags and cameras go to train / val / test is decided later (cosim/build_carla_split.py), so
the split can be by run and by camera, never by frame.
"""
from __future__ import annotations

import argparse
import csv
import json
import threading
import time
import urllib.request
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PAD = 0.12            # backend/app/config.py VisionCfg.pad
MIN_SIDE = 20


def get(url: str, timeout: float = 5.0):
    return urllib.request.urlopen(url, timeout=timeout)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag", required=True, help="run name, e.g. the seed: s11")
    ap.add_argument("--minutes", type=float, default=8.0)
    ap.add_argument("--bridge", default="http://127.0.0.1:8814")
    ap.add_argument("--backend", default="http://127.0.0.1:8000")
    ap.add_argument("--every-amb", type=int, default=3, help="keep every Nth frame of an ambulance per camera")
    ap.add_argument("--every-other", type=int, default=12, help="keep every Nth frame of other vehicles per camera")
    ap.add_argument("--dispatch", action="store_true", help="send an ambulance from each approach in turn")
    ap.add_argument("--dispatch-every", type=float, default=20.0, help="seconds between ambulances")
    args = ap.parse_args()

    out = ROOT / "Projects" / "crops_carla" / "raw" / args.tag
    for c in ("ambulance", "other_vehicle"):
        (out / c).mkdir(parents=True, exist_ok=True)
    cams = [c["name"] for c in json.load(get(args.bridge + "/cameras"))]
    manifest = open(out / "manifest.csv", "a", newline="", encoding="utf-8")
    w = csv.writer(manifest)
    if manifest.tell() == 0:
        w.writerow(["file", "label", "tag", "camera", "frame", "sim_time", "sumo_id", "sumo_type", "x1", "y1", "x2", "y2"])
    lock = threading.Lock()
    seen: dict[tuple[str, str], int] = {}
    counts = {"ambulance": 0, "other_vehicle": 0}
    stop = time.time() + args.minutes * 60

    def camera_loop(cam: str) -> None:
        last = -1
        while time.time() < stop:
            try:
                r = get(f"{args.bridge}/frame/{cam}?after={last}")
            except Exception:  # noqa: BLE001 - 404 = no new frame yet
                time.sleep(0.02)
                continue
            frame_no = int(r.headers["X-Frame"])
            if last >= 0 and frame_no < last:      # CARLA restarted: frame numbers start again
                last = -1
                continue
            last = frame_no
            truth = json.loads(r.headers.get("X-Truth", "null")) or []
            img = None
            for t in truth:
                x1, y1, x2, y2 = t["box"]
                if t["occluded"] or min(x2 - x1, y2 - y1) < MIN_SIDE:
                    continue
                amb = t["type"] == "ambulance"
                key = (cam, t["id"])
                with lock:
                    n = seen.get(key, 0)
                    seen[key] = n + 1
                if n % (args.every_amb if amb else args.every_other):
                    continue
                if img is None:
                    img = cv2.imdecode(np.frombuffer(r.read(), np.uint8), cv2.IMREAD_COLOR)
                H, W = img.shape[:2]
                cx, cy, bw, bh = (x1 + x2) / 2, (y1 + y2) / 2, x2 - x1, y2 - y1
                a = int(max(0, cx - bw / 2 * (1 + PAD)))
                b = int(max(0, cy - bh / 2 * (1 + PAD)))
                e = int(min(W, cx + bw / 2 * (1 + PAD)))
                d = int(min(H, cy + bh / 2 * (1 + PAD)))
                crop = img[b:d, a:e]
                if crop.size == 0:
                    continue
                label = "ambulance" if amb else "other_vehicle"
                name = f"{args.tag}_{cam}_{frame_no}_{t['id']}.jpg".replace("/", "_")
                cv2.imwrite(str(out / label / name), crop, [cv2.IMWRITE_JPEG_QUALITY, 92])
                with lock:
                    counts[label] += 1
                    w.writerow([f"{label}/{name}", label, args.tag, cam, frame_no, r.headers.get("X-Sim-Time"),
                                t["id"], t["type"], round(x1), round(y1), round(x2), round(y2)])

    threads = [threading.Thread(target=camera_loop, args=(c,), daemon=True) for c in cams]
    for t in threads:
        t.start()
    k = 0
    next_amb = time.time() + 3
    while time.time() < stop:
        if args.dispatch and time.time() >= next_amb:
            appr = ["North", "East", "South", "West"][k % 4]
            k += 1
            try:
                req = urllib.request.Request(args.backend + "/api/sumo/ambulance",
                                             json.dumps({"approach": appr}).encode(), {"Content-Type": "application/json"})
                urllib.request.urlopen(req, timeout=10)
            except Exception as e:  # noqa: BLE001
                print("dispatch failed:", e)
            next_amb = time.time() + args.dispatch_every
        time.sleep(1.0)
        with lock:
            print(f"\r{args.tag}: ambulance {counts['ambulance']}  other {counts['other_vehicle']}", end="", flush=True)
    for t in threads:
        t.join(timeout=5)
    manifest.close()
    print(f"\n{args.tag}: {counts} -> {out}")


if __name__ == "__main__":
    main()
