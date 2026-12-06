r"""Start the whole local system: server, real AI, three simulated Mumbai rooms.

    server\.venv\Scripts\python tools\local\run.py [--fresh] [--mock]

Real device (local server + real AI, readings from the device's Firebase Realtime Database):

    server\.venv\Scripts\python tools\local\run.py --real --key-file KEY_FILE --database-url URL --device-id ID [--name N] [--room R]

Nothing about the real device is stored in this repo: the key file path, database URL and device id are
arguments (or env FIREBASE_CREDENTIALS_PATH / FIREBASE_DATABASE_URL / PURA_REAL_DEVICE_ID). Only the device's
`controls` and `forecast` nodes are written to Firebase. Its data lives in a separate local file (server/pura_air_real.db).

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
import urllib.error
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


def backfill_args(hours: int) -> list[str]:
    """Always backfill: the AI needs ~15 of the last 20 minutes filled. Speed 100 = 100 readings/min,
    under the server's 120/min ingest limit (a faster speed only gets 429s)."""
    print(f"Backfilling {hours} h of history. Forecast and cause appear once it finishes (about 2 min for 3 h).", flush=True)
    return ["--backfill-hours", str(hours), "--backfill-step", "60", "--speed", "100"]


def sim_rejected(log: Path, start: int, sim: subprocess.Popen, wait_s: float = 20) -> bool:
    """True when the simulator's first readings get 401 (its device is not on the server).
    Only reads the simulator log: it never posts a test reading, so no fake data is stored."""
    deadline = time.time() + wait_s
    while time.time() < deadline:
        with open(log, "rb") as f:
            f.seek(start)
            new_text = f.read().decode("utf-8", "replace")
        if "rejected the reading (401)" in new_text:
            return True
        if "backfilled" in new_text or "posted" in new_text or sim.poll() is not None:
            return False
        time.sleep(1)
    return False


def firebase(key_file: str) -> None:
    """Server on real Firebase with one simulated room. You claim it in the app."""
    if not Path(key_file).is_file():
        sys.exit(f"no key file at {key_file}")
    full = {**os.environ, "STORE": "firestore", "FIREBASE_CREDENTIALS_PATH": key_file, "SQLITE_PATH": str(SERVER / "pura_air_cloud.db"),
            "ALLOW_SIMULATOR": "true", "USE_MOCK_AI": "false", "MODELS_DIR": str(AI / "models"), "AI_TIMEOUT_S": "6"}
    keys_file, did = SERVER / ".sim_keys_firebase.json", "PA-DEMO-1"
    new = not keys_file.exists()
    if new:
        p = subprocess.run([PY, "scripts/provision_device.py", "--id", did, "--simulator"], check=False, cwd=SERVER, env=full, capture_output=True, text=True)
        key, claim = re.search(r"device_key:\s*(\S+)", p.stdout), re.search(r"claim_code:\s*(\S+)", p.stdout)
        if p.returncode or not key or not claim:
            sys.exit(f"could not create {did}: {p.stderr.strip()[-300:]}")
        keys_file.write_text(json.dumps({"id": did, "key": key.group(1), "claim": claim.group(1)}))
    k = json.loads(keys_file.read_text())
    procs = []
    try:
        with open(SERVER / "server_firebase.log", "a") as f:
            procs.append(subprocess.Popen([PY, "-m", "pura_server", "--port", "8000"], cwd=SERVER, env=full, stdout=f, stderr=subprocess.STDOUT))
        for _ in range(60):
            if procs[0].poll() is not None:
                sys.exit("server stopped, see server/server_firebase.log")
            try:
                print(json.loads(urllib.request.urlopen(BASE + "/ready", timeout=3).read()), flush=True)
                break
            except OSError:
                time.sleep(1)
        else:
            sys.exit("server did not start, see server/server_firebase.log")
        cmd = [PY, "scripts/simulate_device.py", "--device-id", did, "--seed", "11", "--date", "2026-11-22"]
        cmd += backfill_args(12 if new else 3)
        sim_log = SERVER / "sim_firebase.log"
        start = sim_log.stat().st_size if sim_log.exists() else 0
        with open(sim_log, "a") as f:
            procs.append(subprocess.Popen(cmd, cwd=SERVER, env={**full, "PURA_DEVICE_KEY": k["key"]}, stdout=f, stderr=subprocess.STDOUT))
        if not new and sim_rejected(sim_log, start, procs[-1]):
            sys.exit(f"{did} is not in your Firebase project (the server answers 401). "
                     f"Delete {keys_file} and run again to create it.")
        print(f"Running. In the app: Devices, Add, ID {did}, claim code in server/.sim_keys_firebase.json", flush=True)
        while all(p.poll() is None for p in procs):
            time.sleep(2)
        print("a process stopped")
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


def real(key_file: str, database_url: str, device_id: str, name: str, room: str, mock: bool) -> None:
    """Local server + real AI, bridged to one real device through its Firebase Realtime Database."""
    key = Path(key_file).resolve()
    if not key.is_file():
        sys.exit(f"no key file at {key_file}")
    if key.is_relative_to(ROOT):
        sys.exit("keep the Firebase key file outside the repo folder (the repo is public)")
    env = env_file(mock); token = env["LOCAL_DEV_TOKEN"]
    full = {**os.environ, **env, "SQLITE_PATH": str(SERVER / "pura_air_real.db"), "ALLOW_SIMULATOR": "false",
            "FIREBASE_CREDENTIALS_PATH": str(key), "FIREBASE_DATABASE_URL": database_url}
    procs: list[subprocess.Popen] = []
    try:
        with open(SERVER / "server_real.log", "a") as f:
            procs.append(subprocess.Popen([PY, "-m", "pura_server", "--port", "8000"], cwd=SERVER, env=full, stdout=f, stderr=subprocess.STDOUT))
        for _ in range(60):
            if procs[0].poll() is not None:
                sys.exit("server stopped, see server/server_real.log")
            try:
                print(json.loads(urllib.request.urlopen(BASE + "/ready", timeout=3).read()), flush=True)
                break
            except OSError:
                time.sleep(1)
        else:
            sys.exit("server did not start, see server/server_real.log")
        mine = [d["device_id"] for d in call("GET", "/api/v1/devices", token)["devices"]]
        if device_id not in mine:
            p = subprocess.run([PY, "scripts/provision_device.py", "--id", device_id], check=False, cwd=SERVER, env=full,
                               capture_output=True, text=True)
            claim = re.search(r"claim_code:\s*(\S+)", p.stdout)
            if p.returncode or not claim:
                sys.exit(f"could not add {device_id}: {p.stderr.strip()[-300:]} "
                         "(if it exists but is not in your list, delete server/pura_air_real.db and run again)")
            call("POST", "/api/v1/devices/claim", token, {"device_id": device_id, "claim_code": claim.group(1), "name": name, "room": room})
            print(f"Added {device_id} to your devices as {name!r}.", flush=True)
        print(f"Running with real device {device_id}. Forecast and cause appear after about 15 min of readings. Stop with Ctrl+C.",
              flush=True)
        while all(p.poll() is None for p in procs):
            time.sleep(2)
        print("the server stopped, see server/server_real.log")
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


def main() -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--fresh", action="store_true"); ap.add_argument("--mock", action="store_true")
    ap.add_argument("--firebase", metavar="KEY_FILE", help="use your Firebase project; path to the service account key (kept outside the repo)")
    ap.add_argument("--real", action="store_true", help="real device mode (needs --key-file, --database-url, --device-id)")
    ap.add_argument("--key-file", default=os.environ.get("FIREBASE_CREDENTIALS_PATH"),
                    help="service account key of the device's Firebase project, kept outside the repo")
    ap.add_argument("--database-url", default=os.environ.get("FIREBASE_DATABASE_URL"), help="the device's Realtime Database URL")
    ap.add_argument("--device-id", default=os.environ.get("PURA_REAL_DEVICE_ID"), help="the id under devices/ in that database")
    ap.add_argument("--name", default="Purifier", help="name shown in the app (you can rename it there)")
    ap.add_argument("--room", default="living", choices=["bedroom", "living", "kitchen", "office", "other"])
    a = ap.parse_args()
    if a.firebase:
        return firebase(a.firebase)
    if a.real:
        if not (a.key_file and a.database_url and a.device_id):
            sys.exit("real device mode needs --key-file, --database-url and --device-id (or their env variables)")
        return real(a.key_file, a.database_url, a.device_id, a.name, a.room, a.mock)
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
            p = subprocess.run([PY, "scripts/provision_device.py", "--id", did, "--simulator"], check=False, cwd=SERVER, env=full, capture_output=True, text=True)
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
            cmd += backfill_args(23 if new else 3)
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
