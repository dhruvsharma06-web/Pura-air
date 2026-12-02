"""Check the main journey against the running local system (tools/local/run.py).

Reads real responses only. Exit code 0 means every check passed.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = "http://127.0.0.1:8000"
TOKEN = next(l.split("=", 1)[1].strip() for l in (ROOT / "server" / ".env").read_text().splitlines() if l.startswith("LOCAL_DEV_TOKEN="))
KEYS = json.loads((ROOT / "server" / ".sim_keys.json").read_text())
DEV = "PA-SIM-1"
bad = 0


def call(method, path, body=None, token=TOKEN, headers=None):
    h = {"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {}), **(headers or {})}
    rq = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers=h)
    try:
        with urllib.request.urlopen(rq, timeout=20) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"null")


def check(name, ok, detail=""):
    global bad
    bad += not ok
    print(("pass " if ok else "FAIL ") + name, detail, flush=True)


s, ready = call("GET", "/ready")
check("server ready with trained models", s == 200 and ready["models"]["forecast"] not in (None, "mock"), ready.get("models"))
s, d = call("GET", "/api/v1/devices")
dev = {x["device_id"]: x for x in d["devices"]}
check("three rooms, all marked simulator", len(dev) >= 3 and all(x["source"] == "simulator" for x in dev.values()))
snap = dev[DEV]
check("reading is fresh", snap["online"])
f = snap["forecast"]
check("forecast has 10/30/60 with ordered range", bool(f) and [p["horizon_min"] for p in f["points"]] == [10, 30, 60] and all(p["pm25_low"] <= p["pm25"] <= p["pm25_high"] for p in f["points"]), f and f["trend"])
check("cause present and sums to 1", bool(snap["cause"]) and abs(sum(snap["cause"]["probabilities"].values()) - 1) < .02, snap["cause"] and snap["cause"]["label"])
s, _ = call("GET", "/api/v1/devices", token=None)
check("no token is refused", s == 401)
s, _ = call("GET", "/api/v1/devices", token="x" * 40)
check("wrong token is refused", s == 401)
s, _ = call("GET", "/api/v1/devices/PA-NOPE")
check("unknown device is 404", s == 404)
s, _ = call("POST", f"/api/v1/devices/{DEV}/readings", {"pm25": 10, "pm10": 20}, token=None, headers={"X-Device-Key": "wrong"})
check("wrong device key is refused", s == 401)
s, _ = call("POST", f"/api/v1/devices/{DEV}/readings", {"pm25": -5, "pm10": 20}, token=None, headers={"X-Device-Key": KEYS[DEV]["key"]})
check("bad reading is rejected", s == 400)
s, c = call("PUT", f"/api/v1/devices/{DEV}/controls", {"mode": "MANUAL", "fan": False, "mist": True})
check("manual control accepted", s == 200 and c["mode"] == "MANUAL" and c["mist"] is True and c["fan"] is False)
time.sleep(12)
s, r = call("POST", f"/api/v1/devices/{DEV}/readings", {"pm25": 30, "pm10": 45, "pm1": 18, "temperature": 28, "humidity": 60, "co2": 700}, token=None, headers={"X-Device-Key": KEYS[DEV]["key"]})
check("device receives the manual choice", s == 202 and r["controls"] == {"mode": "MANUAL", "fan": False, "mist": True}, r.get("controls"))
s, c = call("PUT", f"/api/v1/devices/{DEV}/controls", {"mode": "SMART"})
check("back to smart", s == 200 and c["mode"] == "SMART")
s, h = call("GET", f"/api/v1/devices/{DEV}/history?range=24h")
check("history has points, oldest first", s == 200 and len(h["points"]) > 10 and h["points"][0]["ts"] < h["points"][-1]["ts"], len(h["points"]))
s, e = call("GET", "/api/v1/me/events?limit=5")
check("events listed", s == 200 and len(e["events"]) > 0)
s, code = call("POST", f"/api/v1/devices/{DEV}/share")
check("share code made", s == 201 and len(code["code"]) == 8)
t = [0.0]
for _ in range(10):
    a = time.time(); call("GET", f"/api/v1/devices/{DEV}"); t.append(time.time() - a)
check("snapshot answers under 250 ms", sorted(t[1:])[5] < .25, f"{sorted(t[1:])[5] * 1000:.0f} ms median")
print("ALL PASSED" if not bad else f"{bad} FAILED")
sys.exit(bool(bad))
