# Pura Air server

FastAPI, Python 3.11. Implements `CONTRACT.md` v1.0. Layers: routers -> services -> store -> adapters (AI, auth, notifier).

## Run (local mode, SQLite)
```
py -3.11 -m venv .venv && .venv\Scripts\pip install -r requirements.txt
copy .env.example .env            # set LOCAL_DEV_TOKEN (24+ chars), USE_MOCK_AI=true until ../ai exists
.venv\Scripts\python scripts\provision_device.py --id PA-001      # prints device key + claim code once
.venv\Scripts\python -m pura_server --port 8000     # binds 127.0.0.1
```
The local dev token is for testing only. In sqlite mode the launcher refuses to bind a non-loopback host unless `ALLOW_LAN=true`.
Behind a reverse proxy set `TRUSTED_PROXIES` (IPs/CIDRs); `X-Forwarded-For` is ignored otherwise.
Single worker only: rate limits and per-device ordering locks are in-process.
`scripts\reset_demo.py --yes` wipes the local DB and creates simulator demo devices (needs `ALLOW_SIMULATOR=true`).

## Modes
- `STORE=sqlite`: auth is `Authorization: Bearer <LOCAL_DEV_TOKEN>` (optional second user `LOCAL_DEV_TOKEN_2`/`LOCAL_DEV_UID_2`).
- `STORE=firestore`: Firebase ID tokens (revocation checked), Firestore store, FCM push hook. Anonymous Firebase sign-ins are rejected. Credentials from
  `FIREBASE_CREDENTIALS_PATH` or application default. Layout is documented at the top of `pura_server/store/firestore.py`.
  Clients must never read `device_secrets`, `server_private`, `share_codes`, or `devices/*/readings` (firebase rules).

## Hardware bridge (CONTRACT v2.0)
In firebase mode with `FIREBASE_DATABASE_URL` set, `RtdbBridge` polls `devices/{id}` every 5 s (counter change = proof of life,
server time for readings), writes `state/mode` and the SMART `forecast` node, and applies device-screen mode changes read from `state/mode`.
Local mode uses `NullBridge`. Modes: SMART (engine.decide), ECO (fan), POWER (fan+mist), MANUAL (user relays).
Note: SQLite migration 1 was edited in place for v2.0; delete any older local `pura_air.db`.

## AI
`USE_MOCK_AI=true` returns labelled mock output (`model_version: "mock"`). Otherwise `pura_ai.runtime.Engine.load(MODELS_DIR)`
is imported lazily from `../ai`. If it cannot load, readings are still stored and forecast/cause are null.

## Checks
```
.venv\Scripts\python -m pytest --cov=pura_server --cov-report=term-missing
.venv\Scripts\ruff check pura_server tests scripts
.venv\Scripts\mypy pura_server
```
Firestore contract tests run only when `FIRESTORE_EMULATOR_HOST` is set (`firebase emulators:exec --only firestore ...`, needs JDK 21+).
