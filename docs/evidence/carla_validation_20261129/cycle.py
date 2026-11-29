"""Start a CARLA-mirrored run, restart it twice, and watch the bridge between and during runs."""
import json
import subprocess
import time
import urllib.request

LOG = r"C:\Users\Adeel\AppData\Local\Temp\claude\4371369b19ed3d09\47753fb7-77a6-4637-9864-7f66ac42452d\scratchpad\bridge.log"
BODY = json.dumps({"network": "cross_signal", "scenario": "high", "controller": "equiflow", "base": "marl",
                   "speed": 0.5, "carla": True}).encode()


def log_has(text):
    return text in open(LOG, encoding="utf8", errors="replace").read()


def status():
    try:
        return json.load(urllib.request.urlopen("http://127.0.0.1:8814/status", timeout=5))
    except Exception as e:  # noqa: BLE001
        return {"error": str(e)}


def carla_alive():
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq CarlaUE4-Win64-Shipping.exe"], capture_output=True, text=True).stdout
    return "CarlaUE4-Win64-Shipping" in out


def start():
    req = urllib.request.Request("http://127.0.0.1:8000/api/sumo/start", BODY, {"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=30))["state"]


t0 = time.time()
while not log_has("waiting for SUMO"):
    if time.time() - t0 > 240:
        raise SystemExit("bridge did not get ready")
    time.sleep(2)
print("bridge ready after", round(time.time() - t0), "s")

for n in range(3):
    print(f"run {n + 1}: start ->", start())
    joins = open(LOG, encoding="utf8", errors="replace").read().count("joined SUMO")
    t = time.time()
    while open(LOG, encoding="utf8", errors="replace").read().count("joined SUMO") <= joins - (1 if n == 0 else 0) - 0:
        if time.time() - t > 120:
            print("  bridge did not join")
            break
        time.sleep(1)
    time.sleep(40)                       # let it run
    checks = open(LOG, encoding="utf8", errors="replace").read().count("check:")
    print(f"  after 40 s: overview {status()} | CARLA alive {carla_alive()} | sync checks so far {checks}")
    if n < 2:
        # the gap between runs: stop the run and watch the idle bridge for 20 s
        urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8000/api/sumo/stop", b"", method="POST"), timeout=30)
        for k in range(4):
            time.sleep(5)
            print(f"  between runs +{5 * (k + 1)} s: overview {status()} | CARLA alive {carla_alive()}")
print("last bridge lines:")
lines = [x for x in open(LOG, encoding="utf8", errors="replace").read().splitlines() if "attempting to destroy" not in x]
print("\n".join(x[:200] for x in lines[-4:]))
