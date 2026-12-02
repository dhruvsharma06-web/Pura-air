# Pura Air

Pura Air shows the air in your room, warns you before it gets bad, and tells you the likely cause. It also drives a purifier (fan and mist relays) so the device reacts first.

The project has four parts: a Flutter app (`app/`), a FastAPI server (`server/`), an AI package (`ai/`), and Firebase rules (`firebase/`). The place of use is Mumbai homes.

## Screenshots

Files will be added by the lead.

| Home (light) | Home (dark) | Forecast | Control |
|---|---|---|---|
| ![Home light](docs/img/home_light.png) | ![Home dark](docs/img/home_dark.png) | ![Forecast](docs/img/forecast.png) | ![Control](docs/img/control.png) |

## Features

- Live air for each room: PM2.5, PM10, CO2, temperature, humidity, and an Indian AQI (CPCB bands, applied to the latest reading).
- PM2.5 forecast for 10, 30 and 60 minutes, with a low and high range, and the minutes until your alert level is reached.
- Likely cause: cooking, smoke, dust, or "Not sure yet". The model says "not sure" when it is not confident.
- Control modes: Smart, Eco, Power, Manual. Fan and mist are on/off relays.
- History for 1 hour, 24 hours and 7 days.
- Devices: claim with a code, rename, share with a 10-minute code, remove.
- Alerts and an events list. Push is wired in code (see the status table).
- Light and dark themes.

## How it works

```mermaid
flowchart LR
  D[Device or simulator] -->|reading every 5 s| S[FastAPI server]
  S --> A[pura_ai: AQI, forecast, cause, SMART rules]
  S <--> DB[(SQLite local / Firestore later)]
  S -->|controls in reply| D
  App[Flutter app] -->|HTTPS or local HTTP, bearer token| S
  RT[(Realtime Database)] <-->|bridge, firebase mode only| S
  ESP[Real ESP32 device] <--> RT
```

Details are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). The API is in [CONTRACT.md](CONTRACT.md).

## Quick start (Windows)

You need Python 3.11, and Flutter for the app.

### 1. Demo app (no server)

The default mode is `demo`. It runs a simulator inside the app. Rooms are labelled as simulated.

```
cd app
flutter run
```

Demo rooms: Bedroom, Kitchen, Living room, and Workshop (always smoky). Open the Devices tab to start a cooking, smoke or dust event.

### 2. App with the local server (API mode)

Start the server, the real AI, and three simulated rooms:

```
cd server
py -3.11 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
cd ..
server\.venv\Scripts\python tools\local\run.py
```

Use `--fresh` to reset the local database. Use `--mock` to use fixture AI. The script writes a random `LOCAL_DEV_TOKEN` into `server/.env` (git-ignored). Copy that value for the next step.

Run the app on a phone over USB:

```
adb reverse tcp:8000 tcp:8000
cd app
flutter run --dart-define=BACKEND=api --dart-define=API_URL=http://127.0.0.1:8000 --dart-define=LOCAL_DEV_TOKEN=<value from server/.env>
```

On an Android emulator the default `API_URL` (`http://10.0.2.2:8000`) works without `adb reverse`.

### 3. Firebase mode

Needs your own Firebase project. Follow [firebase/SETUP.md](firebase/SETUP.md). Real devices also need [firebase/FIRMWARE_CHANGE.md](firebase/FIRMWARE_CHANGE.md).

## Tests

```
server\.venv\Scripts\python -m pytest server           # server (run from server/ for its config)
python -m pytest ai/tests                              # AI (model tests skip if ai/models is missing)
cd app && flutter test                                 # app
cd firebase && npm install && npm test                 # rules (needs Java)
```

CI (`.github/workflows/ci.yml`) runs the same checks plus ruff, mypy, `dart analyze` and a secret scan. We have not shown here that CI is green on a hosted runner.

## Status

| Part | Status |
|---|---|
| App on demo simulator | Real, works |
| App to local server, simulated rooms | Real code, simulated data |
| Forecast and cause models | Real models, trained on DALTON homes (see [docs/MODEL_CARD.md](docs/MODEL_CARD.md)) |
| Real ESP32 device connected | Not done. The bridge is written and tested with fakes only |
| Firebase project | Not created. Rules are tested in the emulator only |
| Alerts push on a phone | Not tested on a phone |
| iOS | Not built |
| HTTPS deployment | Not done. Local HTTP only |

See [docs/SECURITY.md](docs/SECURITY.md) for the security checklist and [docs/DEMO.md](docs/DEMO.md) for the demo script.

## Data and licences

- DALTON indoor air data (India): AGPL-3.0, non-commercial research. Raw data is not committed (`ai/data/` is git-ignored).
- OpenAQ (outdoor PM) and Open-Meteo (weather): used to make simulated Mumbai rooms.
- Phosphor icons: MIT. Instrument Sans font: SIL OFL.

Licence terms must be re-checked before any commercial use. DALTON in particular is non-commercial, and models trained on it need a legal review first.
