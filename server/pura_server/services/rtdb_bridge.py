"""Bridge to the real hardware (firmware 2.0.0) through Firebase Realtime Database. FIREBASE mode only.

Device writes (every 5 s)  devices/{id}/sensors {co2,temperature,humidity,pm1,pm25,pm10,mq135_raw,counter,timestamp}
Device reads               devices/{id}/controls/mode (ECO|POWER|SMART) and, in SMART, devices/{id}/forecast
Device-screen changes      devices/{id}/controls {mode, source: "device"}

Rules: `timestamp` is millis() since boot, so readings get server time. A change of `counter` (any change,
including a reset after reboot) is the proof of life. The first observation after a server start is only a
baseline. status.online is never trusted.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Protocol

from pydantic import ValidationError

from pura_server.models import ReadingIn
from pura_server.services.container import Services
from pura_server.services.ingest import IngestService
from pura_server.timeutil import to_ms

log = logging.getLogger("pura.bridge")
_UNSET = object()
_DEVICE_MODES = ("ECO", "POWER", "SMART")
_FIELD_MAP = {
    "pm25": "pm25",
    "pm10": "pm10",
    "pm1": "pm1",
    "temperature": "temperature",
    "humidity": "humidity",
    "co2": "co2",
    "mq135_raw": "mq135_raw",
}


class RtdbClient(Protocol):
    def get(self, path: str) -> Any: ...

    def update(self, path: str, values: dict[str, Any]) -> None: ...


class FirebaseRtdb:
    """Thin wrapper over firebase_admin.db (needs FIREBASE_DATABASE_URL at app init)."""

    def get(self, path: str) -> Any:
        from firebase_admin import db

        return db.reference(path).get()

    def update(self, path: str, values: dict[str, Any]) -> None:
        from firebase_admin import db

        db.reference(path).update(values)


def reading_from_sensors(sensors: dict[str, Any]) -> ReadingIn | None:
    """Map a sensors node to a reading. Invalid optional fields are dropped; invalid PM rejects the sample."""
    raw: dict[str, Any] = {dst: sensors[src] for src, dst in _FIELD_MAP.items() if sensors.get(src) is not None}
    counter = sensors.get("counter")
    if isinstance(counter, int) and not isinstance(counter, bool) and counter >= 0:
        raw["sequence"] = counter
    for _ in range(2):
        try:
            return ReadingIn.model_validate(raw)
        except ValidationError as exc:
            bad = {str(e["loc"][0]) for e in exc.errors() if e["loc"]}
            if bad & {"pm25", "pm10"}:
                return None
            for k in bad:
                raw.pop(k, None)
    return None


class RtdbBridge:
    def __init__(self, svc: Services, ingest: IngestService, rtdb: RtdbClient) -> None:
        self.svc = svc
        self.ingest = ingest
        self.rtdb = rtdb
        self._counter: dict[str, Any] = {}
        self._mode_written: dict[str, str] = {}

    async def _rtdb(self, fn: Any, *args: Any) -> Any:
        return await asyncio.to_thread(fn, *args)

    # ------------------------------------------------------------ device -> server
    async def poll_once(self) -> int:
        ids = await self.svc.io(self.svc.store.list_device_ids, "device")
        n = 0
        for device_id in ids:
            try:
                n += await self._poll_device(device_id)
            except Exception as exc:
                log.warning("bridge poll failed", extra={"device_id": device_id, "error": type(exc).__name__})
        return n

    async def _poll_device(self, device_id: str) -> int:
        node = await self._rtdb(self.rtdb.get, f"devices/{device_id}")
        if not isinstance(node, dict):
            return 0
        ctl = node.get("controls") or {}
        if isinstance(ctl, dict) and ctl.get("source") == "device" and ctl.get("mode") in _DEVICE_MODES:
            self._mode_written[device_id] = ctl["mode"]  # the device already shows this mode
            await self.ingest.apply_device_mode(device_id, ctl["mode"])
            await self._rtdb(self.rtdb.update, f"devices/{device_id}/controls", {"source": "server"})
        sensors = node.get("sensors")
        if not isinstance(sensors, dict) or sensors.get("counter") is None:
            return 0
        counter = sensors["counter"]
        prev = self._counter.get(device_id, _UNSET)
        self._counter[device_id] = counter
        if prev is _UNSET or prev == counter:
            return 0  # baseline, or the device has not written since the last poll
        body = reading_from_sensors(sensors)
        if body is None:
            log.warning("bridge sample rejected", extra={"device_id": device_id})
            return 0
        result = await self.ingest.process(device_id, body)
        return 0 if result.get("duplicate") else 1

    # ------------------------------------------------------------ server -> device
    async def push(self, device_id: str) -> None:
        try:
            await self._push(device_id)
        except Exception as exc:
            log.warning("bridge push failed", extra={"device_id": device_id, "error": type(exc).__name__})

    async def _push(self, device_id: str) -> None:
        rec = await self.svc.io(self.svc.store.get_device, device_id)
        if rec is None or rec.source != "device":
            return
        c = rec.controls
        mode_out = "SMART" if c["mode"] in ("SMART", "MANUAL") else c["mode"]  # MANUAL = SMART + user's relays
        if self._mode_written.get(device_id) != mode_out:
            await self._rtdb(self.rtdb.update, f"devices/{device_id}/controls", {"mode": mode_out, "source": "server"})
            self._mode_written[device_id] = mode_out
        if mode_out != "SMART":
            return
        live = await self.svc.io(self.svc.store.get_live, device_id) or {}
        node: dict[str, Any] = {
            "fan": bool(c["fan"]),
            "mist": bool(c["mist"]),
            "calculated_at": to_ms(self.svc.clock()),  # epoch ms (assumption: firmware only checks it changes)
        }
        points = {p["horizon_min"]: p["aqi"] for p in ((live.get("forecast") or {}).get("points") or [])}
        current = (live.get("aqi") or {}).get("value")
        for key, h in (("aqi_10min", 10), ("aqi_30min", 30)):
            val = points.get(h, current)
            if val is not None:
                node[key] = int(val)
        await self._rtdb(self.rtdb.update, f"devices/{device_id}/forecast", node)
