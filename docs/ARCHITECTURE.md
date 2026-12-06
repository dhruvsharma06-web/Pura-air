# Architecture

## Components

| Part | Folder | Job |
|---|---|---|
| App | `app/` | Flutter UI. Three backends: `demo` (in-app simulator), `api` (local server, bearer token), `firebase` (same server, Firebase sign-in) |
| Server | `server/pura_server/` | FastAPI. Routers, then services, then store. Auth, rate limits, ingest, controls, events, push |
| AI | `ai/pura_ai/` | AQI, forecast, cause, SMART rules. Imported by the server as a library |
| Rules | `firebase/` | Firestore and Realtime Database rules, with emulator tests |
| Tools | `tools/local/run.py` | Starts server, AI and three simulated rooms |

The contract between app and server is `CONTRACT.md`. Fixtures for it are in `fixtures/`.

## Data flow

1. A device (or the simulator) sends a reading about every 5 seconds.
2. The server checks the device key, rate limit and field ranges, then stores the reading.
3. The server loads the last 180 minutes of readings and calls `Engine.infer`. This returns AQI, forecast and cause.
4. In SMART mode the server calls `engine.decide` to choose fan and mist. In other modes the mode sets them.
5. The server saves the snapshot and returns the controls in the reply to the device.
6. The app reads snapshots (`GET /api/v1/devices`) and history.
7. If AQI or forecast crosses the owner's alert level, or a device goes offline, an event is written and a push hook is called.

A device is "online" if it was seen in the last 120 seconds.

## Real-device bridge

Real hardware is an ESP32 pair with a PMS7003 (PM), SCD40 (CO2, temperature, humidity) and MQ135 (raw gas). It writes to the Firebase Realtime Database, not to the server.

In firebase mode with `FIREBASE_DATABASE_URL` set, `RtdbBridge` (`services/rtdb_bridge.py`) polls `devices/{id}` every 5 seconds:

- It uses a change in `counter` as proof of life. The device `timestamp` is time since boot, so the bridge uses server time. `status.online` is not trusted.
- It maps readings into the same ingest service as HTTP.
- It writes `state/mode` (shared with the device both ways) and a `forecast` node that the device reads in SMART mode.
- MANUAL from the app is sent as mode SMART with the user's fan and mist in the forecast node, because the firmware has no MANUAL.
- A mode change on the device screen is read back as `updated_by: device`.

In local mode the server uses `NullBridge`. The bridge has been tested with fakes only. No real device has been connected.

## Why SQLite now, Firestore later

- SQLite needs no account, no network and no cost. It lets every teammate run the whole system on one laptop and run tests fast.
- Firestore gives per-user sign-in, rules, and hosted storage. It needs a Firebase project, which is not created yet.
- Both sit behind one `Store` interface (`store/base.py`). A shared contract test (`tests/test_store_contract.py`) checks both. The Firestore part runs only with the emulator.
- SQLite local mode uses one static dev token. The server refuses a non-loopback bind unless `ALLOW_LAN=true`. Firestore mode checks Firebase ID tokens and rejects anonymous sign-ins.
- Rate limits and ordering locks live in one process, so run a single worker.

## AI pipeline (`ai/pura_ai`)

- `aqi.py`: Indian CPCB AQI from PM2.5 and PM10, 0 to 500. Applied to the latest reading ("instant"), not a 24 hour mean.
- `runtime.py`, `Engine.infer`:
  1. Put readings on a 1-minute grid. Drop impossible values. All-zero particles are treated as a sensor warming up.
  2. If the newest reading is more than 10 minutes old, or data is too thin, return AQI only.
  3. Build features (`features.py`), the same code as in training.
  4. Forecast: LightGBM models for 10, 30 and 60 minutes, at the 10th, 50th and 90th percentile, plus a calibration step to widen the range. Output is PM2.5 and AQI per horizon, a trend, and minutes until the alert level.
  5. Cause: only runs if PM2.5 is clearly rising. Otherwise it says "normal" ("nothing to explain"). When rising, a LightGBM classifier gives probabilities for normal, cooking, smoke, dust. A label is only shown if its probability passes a per-label threshold and beats "normal". Otherwise `uncertain: true`.
  6. The explanation text only states things that are visible in the readings (PM2.5 rise, CO2 rise, and so on).
- The shipped cause thresholds are 0.81 for cooking and 1.1 for smoke and dust. A threshold above 1 means smoke and dust are never named. They show as "Not sure yet". This is on purpose: the models were not good enough on unseen homes to name them.
- The label `outdoor` is in the contract but the model does not predict it.
- A sequence network (`train_seq.py`) is blended with LightGBM. Weights are in `fc_meta.json`, the network is `airnet.onnx`, and the engine refuses to start if the weights say it is needed but the file is missing.
- If `Engine.load` fails, the server still stores readings and forecast and cause are null. `USE_MOCK_AI=true` uses labelled fixtures instead.
- Training and numbers: see [MODEL_CARD.md](MODEL_CARD.md).

## From reading to control decision

SMART mode, `decide()` in `runtime.py`. Fan and mist are on/off relays.

1. Fan on if PM2.5 is at least 35.
2. Fan also starts early if the forecast (10 or 30 min) is at least 40 and the trend is rising.
3. Once on, the fan stays on until PM2.5 is at most 20 and the forecast is at most 25 (hysteresis).
4. Minimum run time is 10 minutes and minimum off time is 3 minutes, so relays do not chatter. These do not apply when PM2.5 is 60 or more.
5. Mist is allowed only if PM2.5 is under 45 (mist droplets read as particles). It turns on below 40% humidity and off above 50%.
6. No PM reading: fan on, mist off.
7. The result carries a short `reason` that the app shows.

ECO is fan on, mist off. POWER is fan and mist on. MANUAL is the user's choice. A manual change in the app sets mode MANUAL.

These thresholds are simple rules chosen by the team. They are not a medical standard.

## Failure behaviour

| Failure | What happens |
|---|---|
| Device offline (more than 120 s) | Snapshot shows `online: false`. An "offline" event is raised if the user enabled it |
| Stale or sparse readings | Forecast and cause are null. The app shows what it has |
| AI cannot load or times out (`AI_TIMEOUT_S`, default 3 s) | Reading and AQI are kept. Forecast and cause are null |
| Cause not confident | `uncertain: true`, UI shows "Not sure yet" |
| No PM reading in SMART mode | Fan on, mist off |
| Server down | App shows an error state. The device keeps its last mode |
| Push fails | Logged, never raised. The in-app event still exists |
| Bad request | 4xx with a JSON error body and no stack trace |
| Data older than 30 days | Removed by the retention job |
| Wrong device clock | Readings outside the window are ignored by the AI |

Not tested: what the real firmware does when the server stops answering for a long time.
