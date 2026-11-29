"""Compare saved end-to-end runs (cosim/e2e_carla_priority.py) with one rule for all of them: a CARLA-camera
confirmation belongs to an ambulance when it is on that ambulance's approach and was made on a camera frame from
the time the ambulance was within 120 m of the stop line (frame time = decision time - measured lag, +-1 s).
A confirmation that belongs to no ambulance is a false trigger.

    python cosim/e2e_summary.py docs/evidence/carla_e2e_20261129/*.json
"""
import json
import sys
from pathlib import Path


def summary(path: Path) -> dict:
    d = json.loads(path.read_text())
    conf = [e for e in d["events"] if e["type"] == "ambulance_detected"]
    ft = lambda e: e["sim_time"] - (e.get("lag_s") or 0.0)  # noqa: E731
    amb = d["per_ambulance"]
    own = lambda e, r: e["approach"] == r["approach"] and r["in_view_s"][0] - 1 <= ft(e) <= r["in_view_s"][1] + 1  # noqa: E731
    confirmed = [r for r in amb if any(own(e, r) for e in conf)]
    false = [e for e in conf if not any(own(e, r) for r in amb)]
    prio = [r for r in confirmed if r["priority_green_at"] is not None]
    lags = [e["lag_s"] for e in conf if e.get("lag_s") is not None]
    return {"run": path.stem, "classifier": d["classifier"], "speed": d["speed"], "scenario": d["scenario"],
            "seed": d["seed"], "ambulances": len(amb), "confirmed": len(confirmed), "priority": len(prio),
            "false_triggers": len(false), "lag_s": (min(lags), max(lags)) if lags else None,
            "faced_red": sum(1 for r in amb if r.get("faced_red")),
            "stood_still_s": round(sum(r["stood_still_s"] for r in amb), 1),
            "suppressed_outbound": (d.get("detector_signals") or {}).get("suppressed_outbound")}


if __name__ == "__main__":
    print("| run | classifier | speed | ambulances | confirmed by CARLA cameras | given priority | false triggers | frame-to-decision lag | outbound suppressed |")
    print("|---|---|---|---|---|---|---|---|---|")
    for p in sys.argv[1:]:
        s = summary(Path(p))
        lag = f"{s['lag_s'][0]}-{s['lag_s'][1]} s" if s["lag_s"] else "-"
        print(f"| {s['run']} | {s['classifier']} | {s['speed']}x {s['scenario']} | {s['ambulances']} | {s['confirmed']} | "
              f"{s['priority']} | {s['false_triggers']} | {lag} | {s['suppressed_outbound'] if s['suppressed_outbound'] is not None else 'n/a'} |")
