"""In-app events and push: aqi_high, forecast_high, offline, control."""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta
from typing import Any

from pura_server.models import DEFAULT_ALERTS
from pura_server.services.container import Services
from pura_server.store.base import DeviceRec
from pura_server.timeutil import to_ms

log = logging.getLogger("pura.events")

COOLDOWN = timedelta(minutes=30)
OFFLINE_AFTER = timedelta(seconds=120)
HYSTERESIS = 0.10  # re-arm only after falling 10 % below the threshold


class EventService:
    def __init__(self, svc: Services) -> None:
        self.svc = svc

    async def prefs(self, uid: str) -> dict[str, Any]:
        saved = await self.svc.io(self.svc.store.get_alert_prefs, uid)
        return {**DEFAULT_ALERTS, **(saved or {})}

    async def _emit(self, uid: str, dev: DeviceRec, etype: str, title: str, body: str, now: datetime) -> dict[str, Any]:
        event = {
            "id": uuid.uuid4().hex,
            "ts": now,
            "device_id": dev.id,
            "type": etype,
            "title": title,
            "body": body,
        }
        await self.svc.io(self.svc.store.add_event, uid, event)
        return event

    async def _push(self, pending: list[tuple[str, dict[str, Any]]]) -> None:
        async def one(uid: str, event: dict[str, Any]) -> None:
            try:
                await asyncio.wait_for(self.svc.notifier.notify(uid, event), timeout=10)
            except Exception as exc:
                log.warning("notify failed", extra={"error": type(exc).__name__})

        await asyncio.gather(*(one(u, e) for u, e in pending))

    def push_later(self, pending: list[tuple[str, dict[str, Any]]]) -> None:
        if pending:
            self.svc.spawn(self._push(pending))

    # ------------------------------------------------------------ rules
    async def on_reading(
        self, dev: DeviceRec, aqi: dict[str, Any] | None, forecast: dict[str, Any] | None, now: datetime
    ) -> list[tuple[str, dict[str, Any]]]:
        """Evaluate threshold rules for every member. Only called for the newest reading."""
        pending: list[tuple[str, dict[str, Any]]] = []
        if aqi is None:
            return pending
        fc30 = None
        if forecast:
            fc30 = next((p for p in forecast["points"] if p["horizon_min"] == 30), None)
        for uid in dev.member_uids:
            prefs = await self.prefs(uid)
            if not prefs["enabled"]:
                continue
            thr = prefs["aqi_threshold"]
            rearm = thr * (1 - HYSTERESIS)
            state = await self.svc.io(self.svc.store.get_alert_state, uid, dev.id)
            new = dict(state)
            now_ms = to_ms(now)

            # --- current AQI crossing the threshold upward
            if aqi["value"] >= thr:
                if new.get("aqi_armed", True):
                    new["aqi_armed"] = False
                    if now_ms - new.get("aqi_last_ms", -(10**15)) >= COOLDOWN.total_seconds() * 1000:
                        new["aqi_last_ms"] = now_ms
                        ev = await self._emit(
                            uid,
                            dev,
                            "aqi_high",
                            f"{dev.name}: air quality is {aqi['category']}",
                            f"AQI is {aqi['value']} ({aqi['category']}), above your alert level of {thr}.",
                            now,
                        )
                        pending.append((uid, ev))
            elif aqi["value"] < rearm:
                new["aqi_armed"] = True

            # --- forecast crossing
            if prefs["forecast_warnings"] and fc30 is not None:
                if fc30["aqi"] >= thr and aqi["value"] < thr:
                    if new.get("fc_armed", True):
                        new["fc_armed"] = False
                        if now_ms - new.get("fc_last_ms", -(10**15)) >= COOLDOWN.total_seconds() * 1000:
                            new["fc_last_ms"] = now_ms
                            ev = await self._emit(
                                uid,
                                dev,
                                "forecast_high",
                                f"{dev.name}: air may get worse",
                                f"AQI is forecast to reach about {fc30['aqi']} in 30 minutes.",
                                now,
                            )
                            pending.append((uid, ev))
                elif fc30["aqi"] < rearm:
                    new["fc_armed"] = True

            if new != state:
                await self.svc.io(self.svc.store.set_alert_state, uid, dev.id, new)
        return pending

    async def on_auto_control(
        self, dev: DeviceRec, old: dict[str, Any], new: dict[str, Any], now: datetime
    ) -> list[tuple[str, dict[str, Any]]]:
        """Any automatic change of fan or mist."""
        if old.get("fan") == new["fan"] and old.get("mist") == new["mist"]:
            return []
        what = f"fan {'on' if new['fan'] else 'off'}, mist {'on' if new['mist'] else 'off'}"
        pending = []
        for uid in dev.member_uids:
            if not (await self.prefs(uid))["enabled"]:
                continue
            ev = await self._emit(
                uid,
                dev,
                "control",
                f"{dev.name}: {what}",
                f"Smart mode changed the purifier: {what}. {new.get('reason') or ''}".strip(),
                now,
            )
            pending.append((uid, ev))
        return pending

    async def check_offline(self) -> int:
        """Background job: flag devices silent for 120 s. Returns number of devices flagged."""
        now = self.svc.clock()
        devices = await self.svc.io(self.svc.store.find_newly_offline, now - OFFLINE_AFTER)
        flagged = 0
        for dev in devices:
            try:
                pending = []
                for uid in dev.member_uids:
                    prefs = await self.prefs(uid)
                    if prefs["enabled"] and prefs["offline"]:
                        ev = await self._emit(
                            uid,
                            dev,
                            "offline",
                            f"{dev.name} is offline",
                            "No data for over 2 minutes. Check power and Wi-Fi.",
                            now,
                        )
                        pending.append((uid, ev))
                # Flag only after the events exist: a failed emit is retried on the next run.
                await self.svc.io(self.svc.store.set_offline_notified, dev.id, True)
                self.push_later(pending)
                flagged += 1
            except Exception:
                log.exception("offline check failed", extra={"device_id": dev.id})
        return flagged
