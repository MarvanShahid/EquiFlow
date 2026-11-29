"""End-to-end validation of the CARLA vision path and the SUMO-side priority, one scenario per call.

usage: python validate.py <scenario> <seconds> [ambulance approaches, comma separated] [--no-restart]

For every frame the detector processes (sampled from its /stats), the same CARLA frame and its ground truth are
fetched from the bridge, and SUMO's state (lamps, counts, priority) is read from the backend at that moment."""
import json
import sys
import time
import urllib.request
from collections import Counter, defaultdict

import cv2
import numpy as np

BACK, BRIDGE, DET = "http://127.0.0.1:8000", "http://127.0.0.1:8814", "http://127.0.0.1:8815"
scenario, seconds = sys.argv[1], float(sys.argv[2])
ambs = [a for a in (sys.argv[3].split(",") if len(sys.argv) > 3 and not sys.argv[3].startswith("--") else []) if a]
restart = "--no-restart" not in sys.argv


def get(url, timeout=5):
    return urllib.request.urlopen(url, timeout=timeout)


def js(url):
    return json.load(get(url))


def post(path, body):
    req = urllib.request.Request(BACK + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=30))


def iou(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    i = w * h
    return i / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i)


def match(dets, truth):
    pairs = sorted(((iou(d["box"], t["box"]), i, j) for i, d in enumerate(dets) for j, t in enumerate(truth)), reverse=True)
    ud, ut, out = set(), set(), []
    for v, i, j in pairs:
        if v < 0.5 or i in ud or j in ut:
            continue
        ud.add(i)
        ut.add(j)
        out.append((i, j, v))
    return out


# ---------------------------------------------------------------- run
if restart:
    st = post("/api/sumo/start", {"network": "cross_signal", "scenario": scenario, "controller": "equiflow",
                                  "base": "marl", "speed": 0.5, "carla": True})
    print(f"started {scenario}: {st['state']}")
    t0 = time.time()
    while True:  # wait until the bridge mirrors the run (SUMO advances only then)
        try:
            f = js(BACK + "/api/sumo/frame")
        except Exception:  # noqa: BLE001 - no frame yet while the run starts
            f = None
        if f and f.get("run_id") == st["run_id"] and f.get("t", 0) > 2:
            break
        if time.time() - t0 > 180:
            raise SystemExit("run did not start")
        time.sleep(1)
cams = [c["name"] for c in js(BRIDGE + "/cameras")]
print("cameras:", cams)

# ------------------------------------------------- 1. provenance: annotated image == raw CARLA frame
print("\n[1] annotated feed vs raw CARLA frame (median absolute pixel difference, 0-255)")
prov = {}
for cam in cams:
    ann = cv2.imdecode(np.frombuffer(get(f"{DET}/annotated/{cam}.jpg").read(), np.uint8), cv2.IMREAD_GRAYSCALE)
    lf = js(DET + "/stats")["cameras"][cam]["latest"]["frame"]
    best = (999, None)
    for after in range(lf - 4, lf + 2):
        try:
            r = get(f"{BRIDGE}/frame/{cam}?after={after}")
        except Exception:  # noqa: BLE001
            continue
        raw = cv2.imdecode(np.frombuffer(r.read(), np.uint8), cv2.IMREAD_GRAYSCALE)
        raw = cv2.resize(raw, (ann.shape[1], ann.shape[0]))
        d = float(np.mean(np.abs(raw.astype(int) - ann.astype(int))[40:] > 30) * 100)   # % of pixels, below the header
        best = min(best, (d, int(r.headers["X-Frame"])))
    other = cams[(cams.index(cam) + 1) % len(cams)]
    raw_o = cv2.imdecode(np.frombuffer(get(f"{BRIDGE}/frame/{other}").read(), np.uint8), cv2.IMREAD_GRAYSCALE)
    raw_o = cv2.resize(raw_o, (ann.shape[1], ann.shape[0]))
    d_other = float(np.mean(np.abs(raw_o.astype(int) - ann.astype(int))[40:] > 30) * 100)
    prov[cam] = (best[0], d_other)
    print(f"  {cam:5}: vs its own CARLA frame {best[0]:.1f}% (frame {best[1]})  |  vs the {other} camera's frame {d_other:.1f}%")

# ------------------------------------------------- 2. sampling loop
print(f"\n[2] sampling {seconds:.0f} s" + (f", ambulances from {ambs}" if ambs else ""))
seen = {c: -1 for c in cams}
rows = []                          # one per processed frame we caught
amb_log = []
sumo_samples = []
t_start = time.time()
next_amb = t_start + 10
amb_queue = list(ambs)
while time.time() - t_start < seconds:
    if amb_queue and time.time() >= next_amb:
        a = amb_queue.pop(0)
        try:
            post("/api/sumo/ambulance", {"tls": "C", "approach": a})
            amb_log.append((time.time() - t_start, a))
            print(f"  t+{time.time() - t_start:5.1f} s  ambulance dispatched from {a}")
        except Exception as e:  # noqa: BLE001
            print("  dispatch failed:", e)
        next_amb = time.time() + 45
    try:
        fr = js(BACK + "/api/sumo/frame")
    except Exception:  # noqa: BLE001
        time.sleep(0.2)
        continue
    j = next((x for x in fr["junctions"] if x["id"] == "C"), None)
    if j:
        sumo_samples.append({"t": time.time() - t_start, "sim": fr["t"], "lamps": dict(j["lamps"]), "mode": j["mode"],
                             "pre": j["active_preempt"], "veh": dict(j["vehicles"]), "amb": dict(j["ambulance"]),
                             "cams": {k: v for k, v in j["cameras"].items()}, "halting": fr["metrics"]["halting"]})
    stats = js(DET + "/stats")["cameras"]
    for cam in cams:
        lt = stats[cam]["latest"]
        f = lt.get("frame", -1)
        if f <= seen[cam]:
            continue
        seen[cam] = f
        truth = lt.get("truth")
        if truth is None:
            continue
        rows.append({"cam": cam, "frame": f, "dets": lt["detections"], "truth": truth,
                     "lamp": j["lamps"].get(cam) if j else None, "sumo_veh": j["vehicles"].get(cam) if j else None,
                     "mode": j["mode"] if j else None})
    time.sleep(0.12)

# ------------------------------------------------- 3. analysis
print(f"\n[3] {len(rows)} processed frames checked against CARLA ground truth")
min_side = 0  # the detector's own visibility rule is applied by its 'occluded' flag
agg = defaultdict(Counter)
tracks = defaultdict(list)            # (cam, sumo id) -> sequence of track ids matched over frames
amb_frames = []
fpk = Counter()
fp_examples = []
for row in rows:
    vis = [t for t in row["truth"] if not t["occluded"]]
    m = match(row["dets"], vis)
    for key in ("all", f"cam:{row['cam']}", f"lamp:{row['lamp']}"):
        a = agg[key]
        a["frames"] += 1
        a["tp"] += len(m)
        a["fp"] += len(row["dets"]) - len(m)
        a["fn"] += len(vis) - len(m)
        a["dets"] += len(row["dets"])
        a["vis"] += len(vis)
    matched_d = {i for i, _, _ in m}
    for i, d in enumerate(row["dets"]):
        if i in matched_d:
            continue
        best = max((iou(d["box"], t["box"]) for t in row["truth"]), default=0.0)
        hid = next((t for t in row["truth"] if t["occluded"] and iou(d["box"], t["box"]) >= 0.5), None)
        kind = ("occluded vehicle" if hid else "real vehicle, box IoU 0.1-0.5" if best >= 0.1 else "no vehicle there")
        fpk[(row["cam"], kind)] += 1
        fpk[("all", kind)] += 1
        if kind == "no vehicle there":
            fp_examples.append((row["cam"], row["frame"], d["cls"], d["box"]))
    for i, jj, _ in m:
        tracks[(row["cam"], vis[jj]["id"])].append(row["dets"][i]["id"])
        if vis[jj]["type"] == "ambulance":
            amb_frames.append((row["cam"], row["frame"], row["dets"][i]["p"], row["dets"][i]["state"]))
    for t in vis:
        if t["type"] == "ambulance" and not any(vis[jj] is t for _, jj, _ in m):
            amb_frames.append((row["cam"], row["frame"], None, "missed"))


def pr(a):
    p = a["tp"] / max(1, a["tp"] + a["fp"])
    r = a["tp"] / max(1, a["tp"] + a["fn"])
    return f"frames {a['frames']:4}  P {p:.2f}  R {r:.2f}  dets/frame {a['dets'] / max(1, a['frames']):.1f}  visible/frame {a['vis'] / max(1, a['frames']):.1f}"


for k in sorted(agg, key=lambda k: (k.split(":")[0] != "all", k)):
    print(f"  {k:12} {pr(agg[k])}")

print()
print("  unmatched detections (false positives) by cause:")
for (c, k), n in sorted(fpk.items()):
    print(f"    {c:5} {k:32} {n}")
print("  examples with no vehicle there (cam, frame, class, box):", fp_examples[:6])
sw = sum(sum(1 for x, y in zip(s, s[1:]) if x != y) for s in tracks.values())
n_tracked = sum(1 for s in tracks.values() if len(s) >= 3)
stable = sum(1 for s in tracks.values() if len(s) >= 3 and len(set(s)) == 1)
print(f"\n  ByteTrack: {len(tracks)} SUMO vehicles matched, {n_tracked} seen in 3+ sampled frames; "
      f"{stable} kept one track id throughout; {sw} id switches over {sum(len(s) for s in tracks.values())} matches")
ids_per_frame = [len({d['id'] for d in r['dets']}) == len(r['dets']) for r in rows]
print(f"  track ids unique within each frame: {all(ids_per_frame)}")

phases = Counter(s["lamps"].get("North") for s in sumo_samples)
print(f"\n  SUMO samples {len(sumo_samples)}; North lamp seen: {dict(phases)}; modes seen: {dict(Counter(s['mode'] for s in sumo_samples))}")
print(f"  halting vehicles (SUMO): min {min(s['halting'] for s in sumo_samples)} max {max(s['halting'] for s in sumo_samples)}")

# counts: SUMO's approach count (virtual camera range) vs CARLA visible vs detections, per camera
print("\n  counts per camera (mean over sampled frames): SUMO approach count | CARLA visible (truth) | pipeline detections")
for cam in cams:
    rs = [r for r in rows if r["cam"] == cam]
    if rs:
        sv = np.mean([r["sumo_veh"] or 0 for r in rs])
        vv = np.mean([len([t for t in r["truth"] if not t["occluded"]]) for r in rs])
        dd = np.mean([len(r["dets"]) for r in rs])
        print(f"    {cam:5}: {sv:5.1f} | {vv:5.1f} | {dd:5.1f}")

if ambs:
    print("\n[4] ambulance priority (SUMO side) and the CARLA vision path")
    for t_disp, a in amb_log:
        after = [s for s in sumo_samples if s["t"] >= t_disp]
        conf = next((s for s in after if any(d[1] == 4 and d[4] for d in s["cams"].get(a, []))), None)
        gone = next((s for s in after if conf and s["t"] > conf["t"] and not any(d[1] == 4 for d in s["cams"].get(a, []))), None)
        pre = next((s for s in after if s["pre"] and a in s["pre"]), None)        # SUMO: the phase name
        green = next((s for s in after if s["pre"] and a in s["pre"] and s["lamps"].get(a) == "green"), None)
        print(f"  from {a}: SUMO camera confirmed at sim {conf['sim'] if conf else '-'} s | priority for {a} at "
              f"{pre['sim'] if pre else '-'} s | {a} green at {green['sim'] if green else '-'} s"
              + (f" | confirmation to green {max(0.0, green['sim'] - conf['sim']):.1f} s" if conf and green else "")
              + (f" | ambulance past the stop line at {gone['sim']} s, lamp still {gone['lamps'].get(a)}" if gone else ""))
        if green:
            others = {k: v for k, v in green["lamps"].items() if k != a}
            print(f"     lamps when {a} went green: {green['lamps']}  (conflicting approaches red: "
                  f"{all(v == 'red' for k, v in others.items() if k in ('East', 'West') if a in ('North', 'South')) if a in ('North', 'South') else all(v == 'red' for k, v in others.items() if k in ('North', 'South'))})")
    seen_cams = Counter(c for c, *_ in amb_frames)
    det = [x for x in amb_frames if x[2] is not None]
    print(f"  CARLA cameras: ambulance visible in {len(amb_frames)} sampled frames {dict(seen_cams)}; detected (box) in "
          f"{len(det)}; classifier p mean {np.mean([x[2] for x in det]) if det else float('nan'):.2f}; "
          f"confirmed by the vote in {sum(1 for x in det if x[3] == 'ambulance')}")
print("\nprovenance summary:", {k: f"{v[0]:.1f} vs {v[1]:.1f}" for k, v in prov.items()})
