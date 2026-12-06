# CONTRACT v2.0 (owner: lead agent; change only by request)

## Conventions
JSON UTF-8. Times: ISO 8601 UTC strings with `Z`, except device input which may send epoch ms.
PM in ug/m3, CO2 ppm, temperature C, humidity %RH. Unknown fields rejected on app endpoints,
ignored on device ingest (firmware may send extras). Max body 16 KB. Server port 8000, base `/api/v1`.

Two run modes, same shapes:
- LOCAL (default, `STORE=sqlite`): app -> REST + polling. Auth: `Authorization: Bearer <LOCAL_DEV_TOKEN>`.
- FIREBASE (`STORE=firestore`): server verifies Firebase ID tokens and mirrors to Firestore. App may read Firestore live; every write goes through this API.

## Error shape (every endpoint)
{"error":{"code":"INVALID_INPUT","message":"Readable text","details":[{"field":"pm25","reason":"out of range"}]}}
INVALID_INPUT 400 | UNAUTHORIZED 401 | FORBIDDEN 403 | NOT_FOUND 404 | CONFLICT 409 |
PAYLOAD_TOO_LARGE 413 | RATE_LIMITED 429 | UPSTREAM_UNAVAILABLE 503 | INTERNAL 500
A device the caller is not a member of returns NOT_FOUND (no existence leak).

## Device -> server
POST /api/v1/devices/{device_id}/readings   (alias: POST /ingest/{device_id} for existing firmware)
Header `X-Device-Key` (per-device key, stored hashed). device_id: ^[A-Za-z0-9_-]{3,40}$
Body: pm25 (0-1000, required), pm10 (0-2000, required), pm1?, temperature? (-20..70), humidity? (0-100),
      co2? (250-10000; 0 means sensor not ready -> null), mq135_raw? (0-4095, stored as gas_raw), timestamp? (epoch ms, default server time), sequence? (int)
Timestamp more than 10 min in future, or older than 24 h -> INVALID_INPUT.
Duplicate (same device + timestamp + sequence) -> 202 with "duplicate": true, nothing stored.
202: {"status":"accepted","duplicate":false,"controls":{"mode":"SMART","fan":true,"mist":false}}
The device applies `controls` from this reply.

Warm-up: if pm1, pm25 and pm10 are all exactly 0 the PMS7003 is still warming up: reply 202 with "warming_up": true, update last_seen, store nothing.

## Real device bridge (firmware 2.0.0, unchanged) - FIREBASE mode only
Hardware: ESP32 x2, PMS7003 (PM1/2.5/10), SCD40 (CO2, temperature, humidity), MQ135 raw ADC, fan relay, mist relay.
Realtime Database, every 5 s the device writes devices/{id}/sensors {co2,temperature,humidity,pm1,pm25,pm10,mq135_raw,counter,timestamp},
devices/{id}/state (same + fan,mist,mode), devices/{id}/status {online,lastSeen,firmware}.
`timestamp`, `lastSeen`, `last_updated` are millis() since boot, NOT epoch: the bridge uses server time, and uses `counter` change (reset allowed) as proof of life. status.online is never trusted.
The mode is shared both ways at devices/{id}/state/mode (ECO|POWER|SMART). The bridge writes it when the app changes the mode; the device polls it every 3 s and switches. A change on the device's screen is written there by the device, and the bridge adopts it (updated_by "device"). In SMART the device reads devices/{id}/forecast {fan,mist,...} every 5 s.
MANUAL from the app = bridge writes state/mode "SMART" and puts the user's fan/mist in the forecast node (written before the mode).
Bridge maps readings into the same service as HTTP ingest. Local interface `DeviceBridge` with RtdbBridge and NullBridge.

## Snapshot (the core object)
{
 "device_id":"PA-001","name":"Bedroom","room":"bedroom","online":true,"last_seen":"2026-12-02T17:00:00Z",
 "role":"owner|member","source":"device|simulator",
 "reading":{"ts":"...","pm1":12.0,"pm25":34.2,"pm10":60.1,"temperature_c":28.4,"humidity_pct":63.0,"co2_ppm":720,"gas_raw":1840},
 "aqi":{"value":57,"category":"Satisfactory","dominant":"pm25","scale":"IN-NAQI","basis":"instant"},
 "forecast":{"generated_at":"...","model_version":"fc-1.0.0","trained_on":"text","trend":"rising|steady|falling",
   "threshold":{"aqi":150,"eta_min":14},   // minutes until the 50th percentile path crosses the owner's alert AQI; eta_min null when not expected within 60 min; 0 when already above
   "points":[{"horizon_min":10,"pm25":36.1,"pm25_low":30.0,"pm25_high":43.2,"aqi":60}, {30...}, {60...}]},
 "cause":{"label":"cooking","confidence":0.81,"uncertain":false,"model_version":"cz-1.0.0",
   "probabilities":{"normal":0.05,"cooking":0.81,"smoke":0.08,"dust":0.03,"outdoor":0.03},"explanation":"PM2.5 and CO2 rose together in 6 min"},
 "controls":{"mode":"SMART|ECO|POWER|MANUAL","fan":true,"mist":false,"reason":"PM2.5 is rising","updated_at":"...","updated_by":"auto|user|device"},
 "reported":{"fan":false,"mist":false,"mode":"SMART|ECO|POWER|null","at":"..."}
}
Any of reading, aqi, forecast, cause may be null (not enough data).
`controls` is what was asked for; `reported` is what the hardware itself says its relays are doing (from devices/{id}/state,
read by the bridge, refreshed with each reading). `reported` is null for simulators and HTTP devices, and until the bridge
has seen the device alive since the server started. The app trusts it only while `online`. Sub-fields pm1,temperature_c,humidity_pct,co2_ppm,gas_raw may be null.
online = last_seen within 120 s. cause labels: normal, cooking, smoke, dust, outdoor.
Hardware truth: fan and mist are on/off relays. ECO = fan on, mist off. POWER = fan on, mist on. SMART = engine.decide chooses. MANUAL = the user chooses fan and mist.
uncertain=true when confidence < threshold in the model file; the UI then shows "Not sure yet".
AQI: India CPCB breakpoints, sub-index max of pm25/pm10, continuous interpolation (no gaps), capped 0-500.
Categories: Good 0-50, Satisfactory 51-100, Moderate 101-200, Poor 201-300, Very Poor 301-400, Severe 401-500.
CPCB defines AQI on 24 h means; we apply the bands to the latest reading and say basis "instant".

## App endpoints (auth required)
GET    /api/v1/devices                      -> {"devices":[Snapshot]}
GET    /api/v1/devices/{id}                 -> Snapshot
GET    /api/v1/devices/{id}/history?range=1h|24h|7d -> {"range":"24h","bucket_s":300,"points":[{"ts","pm25","pm10","aqi","co2_ppm","temperature_c","humidity_pct"}]}  (max 400 points; mean per bucket; empty list is valid)
PUT    /api/v1/devices/{id}/controls        {"mode","fan"?,"mist"?} -> controls object. fan and mist are required for MANUAL and ignored for other modes.
POST   /api/v1/devices/claim                {"device_id","claim_code","name","room"} -> 201 Snapshot (claim code is printed on device / hashed on server; CONFLICT if owned)
POST   /api/v1/devices/{id}/share           (owner) -> 201 {"code":"8 chars","expires_at"} (10 min, single use, CSPRNG)
POST   /api/v1/devices/join                 {"code"} -> 201 Snapshot
GET    /api/v1/devices/{id}/members         (owner) -> {"members":[{"uid","role"}]}
DELETE /api/v1/devices/{id}/members/{uid}   (owner) -> 204
PATCH  /api/v1/devices/{id}                 (owner) {"name"?,"room"?} -> Snapshot
DELETE /api/v1/devices/{id}                 -> 204 (owner: releases device, members removed; member: leaves)
GET/PUT /api/v1/me/alerts                   {"enabled":true,"aqi_threshold":150,"forecast_warnings":true,"offline":true}
GET    /api/v1/me/events?limit=50           -> {"events":[{"id","ts","device_id","type":"aqi_high|forecast_high|offline|control","title","body"}]}
GET /health {"ok":true}   GET /ready {"ok":true,"store":"sqlite","models":{"forecast":"fc-1.0.0","cause":"cz-1.0.0"}}
rooms: bedroom, living, kitchen, office, other. name 1-40 chars.
Claim, join: 5 attempts/min/user. Ingest 120/min/device. Other 120/min/user.

## AI adapter (server imports package `pura_ai` from ai/)
from pura_ai.runtime import Engine
Engine.load(models_dir) ; engine.version -> {"forecast":..., "cause":...}
engine.infer(history: list[dict], now: datetime) -> {"aqi":{...},"forecast":{...}|None,"cause":{...}|None}
  history = last 180 min readings, oldest first, keys ts(datetime UTC), pm1,pm25,pm10,temperature_c,humidity_pct,co2_ppm,gas_raw,fan(bool),mist(bool).
engine.decide(snapshot_parts: dict, previous: dict) -> {"fan","mist","reason"}   (pure rules, SMART mode only)
pura_ai.aqi.naqi(pm25, pm10) -> {"value","category","dominant"}
USE_MOCK_AI=true makes the server use fixtures instead. Mock output sets model_version "mock".

## Changelog
v1.0 2026-12-02 initial
v2.0 2026-12-02 BREAKING: real hardware: fan bool, modes SMART/ECO/POWER/MANUAL, gas_raw, forecast.threshold, RTDB bridge, warm-up rule
v2.1 2026-12-03 additive: push-token endpoints. PUT /api/v1/me/push-token {"token":1-512 chars,"platform":"android"} -> 204 (max 10 tokens per user, newest kept); DELETE /api/v1/me/push-token {"token"?} -> 204 (no body removes all tokens of the caller)
