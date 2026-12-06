"""Bridge to the real hardware (firmware 2.0.0) through Firebase Realtime Database. FIREBASE mode only.

Device writes (every 5 s)  devices/{id}/sensors {co2,temperature,humidity,pm1,pm25,pm10,mq135_raw,counter,timestamp}
                           devices/{id}/state {fan, mist, ...} (the relays as the device runs them)
Mode (both ways)           devices/{id}/state/mode (ECO|POWER|SMART). The device polls it every 3 s and switches;
                           a change on the device's own screen is written there too. It is the one shared mode.
Device reads in SMART      devices/{id}/forecast {fan, mist} (polled every 5 s)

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
from pura_server.timeutil import iso, to_ms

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


def _mode_out(mode: str) -> str:
    """The device mode for a server mode. MANUAL = SMART with the user's own fan/mist in the forecast node."""
    return "SMART" if mode in ("SMART", "MANUAL") else mode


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
        self._mode_written: dict[str, str] = {}  # last state/mode we wrote or adopted, per device
        self._mode_gen: dict[str, int] = {}  # bumped around each of our mode writes (poll race guard)
        self._forecast_written: set[str] = set()
        self._reported: dict[str, dict[str, Any]] = {}

    def reported(self, device_id: str) -> dict[str, Any] | None:
        return self._reported.get(device_id)

    def _note_state(self, device_id: str, state: Any) -> None:
        """Remember the relays the device itself reports (devices/{id}/state). Only trusted while the device
        is alive (its counter moved), so this is never fresher than the latest reading."""
        if not isinstance(state, dict):
            return
        fan, mist = state.get("fan"), state.get("mist")
        if not isinstance(fan, bool) or not isinstance(mist, bool):
            return
        mode = state.get("mode")
        self._reported[device_id] = {
            "fan": fan,
            "mist": mist,
            "mode": mode if mode in _DEVICE_MODES else None,
            "at": iso(self.svc.clock()),
        }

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
        gen = self._mode_gen.get(device_id, 0)
        node = await self._rtdb(self.rtdb.get, f"devices/{device_id}")
        if not isinstance(node, dict):
            return 0
        state = node.get("state")
        mode = state.get("mode") if isinstance(state, dict) else None
        if (
            mode in _DEVICE_MODES
            and self._mode_gen.get(device_id, 0) == gen  # no write of ours overlapped this read
            and mode != self._mode_written.get(device_id)
        ):
            # Changed on the device's screen or by another app: follow it, never fight it.
            self._mode_written[device_id] = mode
            rec = await self.svc.io(self.svc.store.get_device, device_id)
            if rec is not None and _mode_out(rec.controls["mode"]) != mode:
                await self.ingest.apply_device_mode(device_id, mode)
        sensors = node.get("sensors")
        if not isinstance(sensors, dict) or sensors.get("counter") is None:
            return 0
        counter = sensors["counter"]
        prev = self._counter.get(device_id, _UNSET)
        self._counter[device_id] = counter
        if prev is _UNSET or prev == counter:
            return 0  # baseline, or the device has not written since the last poll
        self._note_state(device_id, node.get("state"))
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
        mode_out = _mode_out(c["mode"])
        # In SMART the firmware drives the relays from forecast/fan and forecast/mist (polled every 5 s), so write
        # those first: the moment the device enters SMART it already finds the right values.
        if mode_out == "SMART":
            live = await self.svc.io(self.svc.store.get_live, device_id) or {}
            await self._rtdb(self.rtdb.update, f"devices/{device_id}/forecast", self._forecast_node(c, live))
            self._forecast_written.add(device_id)
        if self._mode_written.get(device_id) != mode_out:
            # The firmware polls state/mode every 3 s and switches to it (ESP1 "sync mode with app via state/mode").
            self._bump(device_id)
            try:
                await self._rtdb(self.rtdb.update, f"devices/{device_id}/state", {"mode": mode_out})
                self._mode_written[device_id] = mode_out
            finally:
                self._bump(device_id)

    def _bump(self, device_id: str) -> None:
        self._mode_gen[device_id] = self._mode_gen.get(device_id, 0) + 1

    def _forecast_node(self, c: dict[str, Any], live: dict[str, Any]) -> dict[str, Any]:
        """forecast payload: fan/mist for the device, the rest for apps (format v "p3a-1", see the RTDB contract)."""
        node: dict[str, Any] = {
            "fan": bool(c["fan"]),
            "mist": bool(c["mist"]),
            "calculated_at": to_ms(self.svc.clock()),
            "reason": (c.get("reason") or "")[:120],
            "v": "p3a-1",
        }
        fc = live.get("forecast") or {}
        pts = {p["horizon_min"]: p for p in (fc.get("points") or [])}
        current = (live.get("aqi") or {}).get("value")
        for key, h in (("aqi_10min", 10), ("aqi_30min", 30)):
            val = (pts.get(h) or {}).get("aqi", current)
            if val is not None:
                node[key] = int(val)

        def pm(h: int, field: str) -> int | None:
            v = (pts.get(h) or {}).get(field)
            return None if v is None else int(round(v))

        # RTDB drops nulls; readers treat a missing field as null.
        node["fc"] = (
            {
                k: v
                for k, v in {
                    "p10_10": pm(10, "pm25_low"),
                    "p50_10": pm(10, "pm25"),
                    "p50_30": pm(30, "pm25"),
                    "p90_30": pm(30, "pm25_high"),
                    "p50_60": pm(60, "pm25"),
                }.items()
                if v is not None
            }
            if pts
            else None
        )
        cause = live.get("cause") or {}
        named = cause.get("label") if cause and not cause.get("uncertain") and cause.get("label") != "normal" else None
        node["cause"] = named
        return node

    async def close(self) -> None:
        """Fail safe on shutdown (RTDB contract 5): the firmware has no staleness check, so leave fan and mist off
        rather than a stale decision that could keep the mist running."""
        for device_id in list(self._forecast_written):
            try:
                await self._rtdb(
                    self.rtdb.update,
                    f"devices/{device_id}/forecast",
                    {"fan": False, "mist": False, "calculated_at": to_ms(self.svc.clock()), "reason": "server stopped"},
                )
            except Exception as exc:
                log.warning("bridge close failed", extra={"device_id": device_id, "error": type(exc).__name__})
