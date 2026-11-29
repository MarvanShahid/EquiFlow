"""Watch J1: lamps, counts, queues, and any vehicle moving past the stop line while its lamp is red."""
import json
import time
import urllib.request

base = "http://127.0.0.1:8000"
for _ in range(60):
    try:
        urllib.request.urlopen(base + "/api/signals/J1", timeout=3)
        break
    except Exception:  # noqa: BLE001
        time.sleep(2)

violations, samples, prev = 0, 0, {}
t_end = time.time() + 40
while time.time() < t_end:
    s = json.load(urllib.request.urlopen(base + "/api/signals/J1", timeout=5))
    for a, pos in (s.get("positions") or {}).items():
        lamp = "red" if s["output"]["flashing"] else s["lamps"][a]
        for p in pos or []:
            key = (a, p["id"], p["type"])
            # a red-light runner: was behind the line last sample and is past it now while the lamp is red
            if lamp == "red" and key in prev and prev[key] <= 0.88 < p["s"]:
                violations += 1
            prev[key] = p["s"]
    samples += 1
    if samples % 8 == 1:
        print(" | ".join(f"{a[0]} {s['lamps'][a][:3]} v{s['vehicles'][a]:>2} q{s['queues'][a]}" for a in s["lamps"]))
    time.sleep(0.5)
print("samples", samples, "red-light runners", violations)
