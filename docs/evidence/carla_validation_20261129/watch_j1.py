"""Watch the camera junction J1 for a while: measure every green from its lamps, count priority runs and faults."""
import json
import sys
import time
import urllib.request

SECONDS = float(sys.argv[1]) if len(sys.argv) > 1 else 600
base = "http://127.0.0.1:8000"


def get(path):
    return json.load(urllib.request.urlopen(base + path, timeout=5))


t_end = time.time() + SECONDS
greens, cur, since = [], None, None
start_faults = get("/api/signals/J1")["output"]["faults_total"]
while time.time() < t_end:
    s = get("/api/signals/J1")
    g = [a for a, l in s["lamps"].items() if l == "green"]
    g = g[0] if g else None
    now = time.time()
    if g != cur:
        if cur is not None and since is not None:
            greens.append((cur, round(now - since, 2)))
        cur, since = g, now
    time.sleep(0.1)
s = get("/api/signals/J1")
ev = [e for e in get("/api/events?limit=500") if e.get("intersection_id") == "J1"]
pre = [e for e in ev if e["type"] == "preempt_ended"]
print(f"greens measured: {len(greens)}, shortest {min(d for _, d in greens) if greens else '-'} s")
print(f"priority runs ended: {len(pre)} | switches: {sum(e['type'] == 'preempt_switched' for e in ev)}")
print(f"signal faults during the watch: {s['output']['faults_total'] - start_faults} | flashing now: {s['output']['flashing']}")
print("shortest greens:", sorted(greens, key=lambda x: x[1])[:5])
