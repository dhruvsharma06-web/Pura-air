"""Device ingest: auth, store, AI, snapshot, AUTO control, events. One writer per device."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from pura_server import aqi as aqi_mod
from pura_server.controls import build_controls
from pura_server.errors import ApiError, invalid, rate_limited, unauthorized
from pura_server.models import AqiOut, ReadingIn
from pura_server.security import verify_secret
from pura_server.services.container import Services
from pura_server.services.events import EventService
from pura_server.store.base import DeviceRec
from pura_server.timeutil import from_ms, iso, to_ms

log = logging.getLogger("pura.ingest")

HISTORY_WINDOW = timedelta(minutes=180)
MAX_FUTURE = timedelta(minutes=10)
MAX_AGE = timedelta(hours=24)
_BAD_CREDENTIALS = "Invalid device credentials"


def reading_json(r: dict[str, Any]) -> dict[str, Any]:
    return {
        "ts": iso(r["ts"]),
        "pm1": r.get("pm1"),
        "pm25": r["pm25"],
        "pm10": r["pm10"],
        "temperature_c": r.get("temperature_c"),
        "humidity_pct": r.get("humidity_pct"),
        "co2_ppm": r.get("co2_ppm"),
        "gas_raw": r.get("gas_raw"),
    }


def controls_reply(c: dict[str, Any]) -> dict[str, Any]:
    return {"mode": c["mode"], "fan": c["fan"], "mist": c["mist"]}


def is_warming_up(body: ReadingIn) -> bool:
    """PMS7003 reports exactly 0 for PM1, PM2.5 and PM10 while it warms up."""
    return body.pm1 == 0 and body.pm25 == 0 and body.pm10 == 0


class IngestService:
    def __init__(self, svc: Services, events: EventService) -> None:
        self.svc = svc
        self.events = events

    async def _authenticate(self, device_id: str, key: str | None, ip: str) -> DeviceRec:
        lim, limits = self.svc.limiter, self.svc.limits
        # Verify first so a valid device is never locked out by someone else's failures.
        # Failures are counted per (ip, device) and only affect that pair.
        fail_key = f"ingest-fail:{ip}:{device_id}"
        ip_key = f"ingest-fail-ip:{ip}"
        # Guessing many different ids from one address would cost a cloud read each.
        if lim.available(ip_key, limits.ingest_fail_ip_per_min) < 1.0:
            _, retry = lim.take(ip_key, limits.ingest_fail_ip_per_min)
            raise rate_limited(retry)
        secrets_ = await self.svc.io(self.svc.store.get_secrets, device_id)
        stored = secrets_.key_hash if secrets_ else self.svc.dummy_hash
        ok = verify_secret(self.svc.pepper, key or "", stored)
        rec = await self.svc.io(self.svc.store.get_device, device_id) if (secrets_ and ok) else None
        if rec is None or (rec.source == "simulator" and not self.svc.settings.allow_simulator):
            allowed, retry = lim.take(fail_key, limits.ingest_fail_per_min)
            ip_allowed, ip_retry = lim.take(ip_key, limits.ingest_fail_ip_per_min)
            if not allowed or not ip_allowed:
                raise rate_limited(retry if not allowed else ip_retry)
            # Same answer for unknown device, wrong key and disabled simulator.
            raise ApiError(401, "UNAUTHORIZED", _BAD_CREDENTIALS)
        allowed, retry = lim.take(f"ingest:{device_id}", limits.ingest_per_min)
        if not allowed:
            raise rate_limited(retry)
        return rec

    def _timestamp(self, body: ReadingIn, now: datetime) -> datetime:
        if body.timestamp is None:
            return now
        ts = from_ms(int(body.timestamp))
        if ts > now + MAX_FUTURE:
            raise invalid("timestamp is too far in the future", "timestamp", "more than 10 minutes ahead")
        if ts < now - MAX_AGE:
            raise invalid("timestamp is too old", "timestamp", "older than 24 hours")
        return ts

    async def ingest(self, device_id: str, key: str | None, body: ReadingIn, ip: str) -> dict[str, Any]:
        """HTTP path: authenticate the device key, then process."""
        await self._authenticate(device_id, key, ip)
        return await self.process(device_id, body)

    async def process(self, device_id: str, body: ReadingIn) -> dict[str, Any]:
        """Trusted path shared by HTTP ingest and the RTDB bridge."""
        now = self.svc.clock()
        ts = self._timestamp(body, now)
        pending: list[tuple[str, dict[str, Any]]] = []
        async with self.svc.locks.hold(device_id):
            result = await self._locked(device_id, body, ts, now, pending)
        self.events.push_later(pending)
        if not result.get("duplicate"):
            await self.svc.bridge.push(device_id)
        return result

    async def _alert_threshold(self, rec: DeviceRec) -> int:
        if rec.owner_uid is None:
            return 150
        return int((await self.events.prefs(rec.owner_uid))["aqi_threshold"])

    async def _locked(
        self,
        device_id: str,
        body: ReadingIn,
        ts: datetime,
        now: datetime,
        pending: list[tuple[str, dict[str, Any]]],
    ) -> dict[str, Any]:
        store = self.svc.store
        rec = await self.svc.io(store.get_device, device_id)
        if rec is None:  # pragma: no cover
            raise unauthorized(_BAD_CREDENTIALS)
        controls = rec.controls
        if is_warming_up(body):
            await self.svc.io(store.touch_last_seen, device_id, now)
            return {"status": "accepted", "duplicate": False, "warming_up": True, "controls": controls_reply(controls)}
        reading = {
            "ts": ts,
            "pm1": body.pm1,
            "pm25": body.pm25,
            "pm10": body.pm10,
            "temperature_c": body.temperature,
            "humidity_pct": body.humidity,
            "co2_ppm": None if body.co2 in (None, 0) else body.co2,
            "gas_raw": body.mq135_raw,
            "sequence": body.sequence,
            "fan": controls["fan"],
            "mist": controls["mist"],
        }
        if not await self.svc.io(store.insert_reading, device_id, reading, now):
            return {"status": "accepted", "duplicate": True, "controls": controls_reply(controls)}

        live = await self.svc.io(store.get_live, device_id)
        if live is not None and live["ts_ms"] >= to_ms(ts):
            # Late or out-of-order: kept in history, never replaces the snapshot or touches controls.
            return {"status": "accepted", "duplicate": False, "controls": controls_reply(controls)}

        # The snapshot key never runs ahead of the server clock, so a reading dated a few minutes
        # early cannot make every honest later one look late. Ties among early ones keep their order.
        key = to_ms(min(ts, now))
        if live is not None and key <= live["ts_ms"]:
            key = live["ts_ms"] + 1
        try:
            controls = await self._decide(rec, body, reading, ts, now, controls, pending, key)
        except Exception:
            # The reading is already stored and a retry would count as a duplicate: never fail it now.
            log.exception("post-commit step failed", extra={"device_id": device_id})
        return {"status": "accepted", "duplicate": False, "controls": controls_reply(controls)}

    async def _decide(
        self,
        rec: DeviceRec,
        body: ReadingIn,
        reading: dict[str, Any],
        ts: datetime,
        now: datetime,
        controls: dict[str, Any],
        pending: list[tuple[str, dict[str, Any]]],
        key: int,
    ) -> dict[str, Any]:
        store, device_id = self.svc.store, rec.id
        history = await self.svc.io(store.recent_readings, device_id, ts - HISTORY_WINDOW, ts)
        alert = await self._alert_threshold(rec)
        ai_out = await self.svc.ai.infer(history, ts, alert)
        aqi = (ai_out or {}).get("aqi") or AqiOut(**aqi_mod.naqi(body.pm25, body.pm10)).model_dump()
        parts = {
            "reading": reading_json(reading),
            "aqi": aqi,
            "forecast": (ai_out or {}).get("forecast"),
            "cause": (ai_out or {}).get("cause"),
        }
        await self.svc.io(store.set_live_if_newer, device_id, {"ts_ms": key, **parts})

        if controls["mode"] == "SMART":
            controls = await self._auto(rec, parts, now, pending)
        pending.extend(await self.events.on_reading(rec, aqi, parts["forecast"], now))
        return controls

    async def _auto(
        self, rec: DeviceRec, parts: dict[str, Any], now: datetime, pending: list[tuple[str, dict[str, Any]]]
    ) -> dict[str, Any]:
        prev = rec.controls
        decision = await self.svc.ai.decide(parts, prev)
        if decision is None:
            return prev
        if decision["fan"] == prev["fan"] and decision["mist"] == prev["mist"]:
            # Same outputs: keep the time of the last real change, but never show an old reason.
            if decision["reason"] and decision["reason"] != prev.get("reason"):
                fresh = {**prev, "reason": decision["reason"]}
                await self.svc.io(self.svc.store.set_controls, rec.id, fresh)
                return fresh
            return prev
        new = build_controls(
            "SMART",
            prev,
            decision["fan"],
            decision["mist"],
            now,
            "auto",
            decision["reason"] or "Adjusted automatically",
        )
        new["fan"], new["mist"] = decision["fan"], decision["mist"]
        await self.svc.io(self.svc.store.set_controls, rec.id, new)
        pending.extend(await self.events.on_auto_control(rec, prev, new, now))
        return new

    async def apply_device_mode(self, device_id: str, mode: str) -> bool:
        """The user changed the mode on the device screen. Returns True when stored controls changed."""
        now = self.svc.clock()
        async with self.svc.locks.hold(device_id):
            rec = await self.svc.io(self.svc.store.get_device, device_id)
            if rec is None or mode not in ("SMART", "ECO", "POWER"):
                return False
            new = build_controls(mode, rec.controls, None, None, now, "device", "Changed on the device")
            same = all(new[k] == rec.controls.get(k) for k in ("mode", "fan", "mist"))
            if same:
                return False
            await self.svc.io(self.svc.store.set_controls, device_id, new)
        await self.svc.bridge.push(device_id)
        return True
