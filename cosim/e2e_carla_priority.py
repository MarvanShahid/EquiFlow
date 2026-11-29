"""End-to-end test of the video-to-SUMO path: CARLA camera frames -> vision pipeline (cosim/detect.py
--drive-signals) -> POST /api/sumo/detections -> SUMO junction controller -> signal state in SUMO (and in CARLA).

Starts a CARLA-mirrored run with vision 'carla', sends ambulances from the four approaches in turn, and records for
each ambulance (ground truth from SUMO: its type, approach and speed):
  * whether the CARLA-camera pipeline confirmed it (an ambulance_detected event with source carla_camera),
  * whether its approach got a priority green while it was within 120 m of the stop line,
  * time from the confirmation to that green, and how long the ambulance stood still on the approach.
A confirmation on an approach with no SUMO ambulance within 120 m counts as a false trigger.

Needs: CARLA, cosim/bridge.py, the backend, and cosim/detect.py --drive-signals running.

    python cosim/e2e_carla_priority.py --name e2e_v6 --seed 21 --minutes 7
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APPROACHES = ["North", "East", "South", "West"]


def get(url: str, timeout: float = 5.0):
    return json.load(urllib.request.urlopen(url, timeout=timeout))


def post(url: str, body: dict, timeout: float = 30.0):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--name", required=True)
    ap.add_argument("--seed", type=int, default=21)
    ap.add_argument("--scenario", default="medium")
    ap.add_argument("--speed", type=float, default=0.5)
    ap.add_argument("--minutes", type=float, default=7.0)
    ap.add_argument("--ambulances", type=int, default=8)
    ap.add_argument("--every", type=float, default=40.0, help="wall seconds between ambulances")
    ap.add_argument("--backend", default="http://127.0.0.1:8000")
    ap.add_argument("--detector", default="http://127.0.0.1:8815")
    a = ap.parse_args()
    B = a.backend

    st = post(B + "/api/sumo/start", {"network": "cross_signal", "scenario": a.scenario, "controller": "equiflow",
                                      "base": "marl", "speed": a.speed, "seed": a.seed, "carla": True,
                                      "vision": "carla"})
    run_id = st["run_id"]
    t_wall0 = time.time()
    while True:
        try:
            f = get(B + "/api/sumo/frame")
            if f["run_id"] == run_id and f["t"] > 2:
                break
        except Exception:  # noqa: BLE001 - no frame while the run starts
            pass
        if time.time() - t_wall0 > 240:
            raise SystemExit("the run did not start (is the bridge running?)")
        time.sleep(1)
    det0 = get(a.detector + "/stats").get("signals", {})
    print(f"run {run_id} started; detector classifier: {get(a.detector + '/stats').get('classifier')}, signals {det0}")

    samples = []          # per SUMO step: sim time, lamps, mode, ambulances on approaches (truth) with speed
    ev_by_id: dict[int, dict] = {}   # the junction's events, from every frame (the global event API keeps only 500)
    sent = []
    t0 = time.time()
    next_amb = t0 + 10
    while time.time() - t0 < a.minutes * 60:
        if len(sent) < a.ambulances and time.time() >= next_amb:
            appr = APPROACHES[len(sent) % 4]
            post(B + "/api/sumo/ambulance", {"approach": appr})
            sent.append({"approach": appr, "wall": round(time.time() - t0, 1)})
            next_amb = time.time() + a.every
        try:
            f = get(B + "/api/sumo/frame")
        except Exception:  # noqa: BLE001
            time.sleep(0.3)
            continue
        for e in f.get("events") or []:
            if e.get("intersection_id") == "sumo/C":
                ev_by_id[e["id"]] = e
        if samples and samples[-1]["t"] == f["t"]:
            time.sleep(0.25)
            continue                      # same SUMO step as the last sample
        j = next((x for x in f["junctions"] if x["id"] == "C"), None)
        speed = {v[0]: v[5] for v in f["vehicles"]}
        if j:
            truth = {aid: [(d[0], round(d[5], 1), round(speed.get(d[0], 0.0), 2)) for d in dets if d[1] == 4]
                     for aid, dets in j["cameras"].items()}
            samples.append({"t": f["t"], "lamps": dict(j["lamps"]), "mode": j["mode"], "pre": j["active_preempt"],
                            "flag": dict(j["ambulance"]), "truth": truth})
        time.sleep(0.25)

    status = get(B + "/api/sumo/status")
    det = get(a.detector + "/stats")
    events = sorted(ev_by_id.values(), key=lambda e: e["id"])
    confirms = [e for e in events if e["type"] == "ambulance_detected"]

    # ---- per ambulance (SUMO ground truth)
    amb: dict[str, dict] = {}
    dt = [b["t"] - a_["t"] for a_, b in zip(samples, samples[1:])]
    step = sorted(dt)[len(dt) // 2] if dt else 0.5
    for s in samples:
        for aid, lst in s["truth"].items():
            for vid, dist, v in lst:
                r = amb.setdefault(vid, {"approach": aid, "first": s["t"], "last": s["t"], "stopped_s": 0.0,
                                         "green_at": None, "min_dist": dist, "min_speed": v, "red_seen": False,
                                         "lamps": []})
                r["min_speed"] = min(r["min_speed"], v)
                lamp = s["lamps"].get(aid)
                r["red_seen"] = r["red_seen"] or lamp == "red"
                if not r["lamps"] or r["lamps"][-1] != lamp:
                    r["lamps"].append(lamp)
                r["last"] = s["t"]
                r["min_dist"] = min(r["min_dist"], dist)
                if v < 0.5:
                    r["stopped_s"] += step
                if r["green_at"] is None and s["lamps"].get(aid) == "green" and s["pre"] and aid in s["pre"]:
                    r["green_at"] = s["t"]
    rows = []
    def frame_t(e: dict) -> float:     # SUMO time of the camera frame the confirmation was made on
        return e.get("sim_time", -1) - (e.get("lag_s") or 0.0)

    for vid, r in sorted(amb.items(), key=lambda kv: kv[1]["first"]):
        c = next((e for e in confirms if e.get("approach") == r["approach"]
                  and r["first"] - 1 <= frame_t(e) <= r["last"] + 1), None)
        rows.append({"vehicle": vid, "approach": r["approach"], "in_view_s": [r["first"], r["last"]],
                     "carla_confirmed_at": c["sim_time"] if c else None,
                     "lag_frame_to_decision_s": c.get("lag_s") if c else None,
                     "priority_green_at": r["green_at"],
                     "confirm_to_green_s": round(max(0.0, r["green_at"] - c["sim_time"]), 1) if c and r["green_at"] else None,
                     "stood_still_s": round(r["stopped_s"], 1), "min_speed_mps": r["min_speed"],
                     "faced_red": r["red_seen"], "lamp_sequence": r["lamps"], "passed": r["min_dist"] < 5})
    false = [e for e in confirms if not any(r["approach"] == e.get("approach")
                                            and r["first"] - 1 <= frame_t(e) <= r["last"] + 1
                                            for r in amb.values())]
    served = sum(1 for r in rows if r["carla_confirmed_at"] is not None and r["priority_green_at"] is not None)
    out = {"name": a.name, "seed": a.seed, "scenario": a.scenario, "speed": a.speed, "run_id": run_id,
           "classifier": det.get("classifier"), "ambulances_sent": sent, "ambulances_seen": len(rows),
           "confirmed_by_carla_cameras": sum(1 for r in rows if r["carla_confirmed_at"] is not None),
           "given_priority_after_carla_confirmation": served,
           "false_triggers": [{k: e.get(k) for k in ("approach", "track_id", "sim_time", "confidence")} for e in false],
           "per_ambulance": rows, "backend_carla_vision": status.get("carla_vision"),
           "detector_signals": det.get("signals"), "detector_overall": det.get("overall"),
           "events": [{k: e.get(k) for k in ("type", "approach", "sim_time", "source", "track_id", "confidence",
                                             "lag_s", "latency_s", "duration_s")} for e in events
                      if e["type"].startswith(("ambulance", "preempt"))]}
    dst = ROOT / "docs" / "evidence" / "carla_e2e_20261129"
    dst.mkdir(parents=True, exist_ok=True)
    (dst / f"{a.name}.json").write_text(json.dumps(out, indent=2))
    print(f"\n{a.name}: classifier {out['classifier']}, seed {a.seed}, {a.scenario}")
    print(f"ambulances in view {len(rows)}; confirmed by the CARLA cameras {out['confirmed_by_carla_cameras']}; "
          f"given priority after that confirmation {served}; false triggers {len(false)}")
    print("| vehicle | approach | lamps it met | CARLA confirmed (sim s) | lag | priority green | confirm-to-green | min speed | stood still |")
    for r in rows:
        print(f"| {r['vehicle']} | {r['approach']} | {'>'.join(r['lamp_sequence'])} | {r['carla_confirmed_at']} | "
              f"{r['lag_frame_to_decision_s']} | {r['priority_green_at']} | {r['confirm_to_green_s']} | "
              f"{r['min_speed_mps']} m/s | {r['stood_still_s']} s |")
    print(f"backend: {out['backend_carla_vision'] and {k: v for k, v in out['backend_carla_vision'].items() if k != 'lag_s'}}")
    print(f"detector signals: {out['detector_signals']}")
    print(f"saved {dst / (a.name + '.json')}")


if __name__ == "__main__":
    main()
