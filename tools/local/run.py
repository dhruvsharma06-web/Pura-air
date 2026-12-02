"""Start the whole local system: server, real AI, three simulated Mumbai rooms.

    server\.venv\Scripts\python tools\local\run.py [--fresh] [--mock]

Secrets are random, made on first run, and kept in server/.env (git-ignored).
Simulated rooms are marked as simulators everywhere in the app.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER, AI = ROOT / "server", ROOT / "ai"
PY = SERVER / ".venv" / "Scripts" / "python.exe"
ROOMS = [("PA-SIM-1", "Bedroom", "bedroom", 11), ("PA-SIM-2", "Kitchen", "kitchen", 23), ("PA-SIM-3", "Living room", "living", 37)]
BASE = "http://127.0.0.1:8000"


def env_file(mock: bool) -> dict[str, str]:
    p = SERVER / ".env"
    vals = dict(l.split("=", 1) for l in p.read_text().splitlines() if "=" in l and not l.startswith("#")) if p.exists() else {}
    vals.setdefault("LOCAL_DEV_TOKEN", secrets.token_urlsafe(32))
    vals.update(STORE="sqlite", SQLITE_PATH=str(SERVER / "pura_air.db"), LOCAL_DEV_UID="local-dev-user", ALLOW_SIMULATOR="true",
                USE_MOCK_AI="true" if mock else "false", CORS_ORIGINS="http://127.0.0.1:4700", MODELS_DIR=str(AI / "models"))
    p.write_text("\n".join(f"{k}={v}" for k, v in vals.items()) + "\n")
    return vals


def call(method: str, path: str, token: str, body: dict | None = None):
    rq = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body else None,
                                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(rq, timeout=20) as r:
        return json.loads(r.read() or b"null")


def main() -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--fresh", action="store_true"); ap.add_argument("--mock", action="store_true"); a = ap.parse_args()
    env = env_file(a.mock); token = env["LOCAL_DEV_TOKEN"]
    keys_file = SERVER / ".sim_keys.json"
    full = {**os.environ, **env}
    if a.fresh:
        for s in ("", "-wal", "-shm"): Path(env["SQLITE_PATH"] + s).unlink(missing_ok=True)
        keys_file.unlink(missing_ok=True)
    new = not keys_file.exists()
    if new:
        keys = {}
        for did, *_ in ROOMS:
            p = subprocess.run([PY, "scripts/provision_device.py", "--id", did, "--simulator"], cwd=SERVER, env=full, capture_output=True, text=True)
            key, claim = re.search(r"device_key:\s*(\S+)", p.stdout), re.search(r"claim_code:\s*(\S+)", p.stdout)
            if p.returncode or not key or not claim:
                sys.exit(f"could not create {did}: {p.stderr.strip()[:200]} (try --fresh)")
            keys[did] = {"key": key.group(1), "claim": claim.group(1)}
        keys_file.write_text(json.dumps(keys))
    keys = json.loads(keys_file.read_text())
    procs: list[subprocess.Popen] = []

    def start(cmd: list, log: str, env: dict) -> None:
        with open(SERVER / log, "a") as f:
            procs.append(subprocess.Popen(cmd, cwd=SERVER, env=env, stdout=f, stderr=subprocess.STDOUT))

    try:
        start([PY, "-m", "pura_server", "--port", "8000"], "server.log", full)
        for _ in range(60):
            if procs[0].poll() is not None:
                sys.exit("server stopped, see server/server.log")
            try:
                print(json.loads(urllib.request.urlopen(BASE + "/ready", timeout=3).read()), flush=True)
                break
            except OSError:
                time.sleep(1)
        else:
            sys.exit("server did not start, see server/server.log")
        if new:
            for did, name, room, _ in ROOMS:
                call("POST", "/api/v1/devices/claim", token, {"device_id": did, "claim_code": keys[did]["claim"], "name": name, "room": room})
        for did, _, _, seed in ROOMS:
            cmd = [PY, "scripts/simulate_device.py", "--device-id", did, "--seed", str(seed), "--date", "2026-11-22"]
            if new:
                cmd += ["--backfill-hours", "23", "--backfill-step", "60", "--speed", "100000"]
            start(cmd, f"sim_{did}.log", {**full, "PURA_DEVICE_KEY": keys[did]["key"]})
        print("Running. Stop with Ctrl+C.", flush=True)
        while all(p.poll() is None for p in procs):
            time.sleep(2)
        print("a process stopped:", [p.args[1:3] for p in procs if p.poll() is not None])
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    main()
