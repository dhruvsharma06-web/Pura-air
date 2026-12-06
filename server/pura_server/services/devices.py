"""Device management for signed-in users: snapshots, claim, share, members, controls, history."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from pura_server import aqi as aqi_mod
from pura_server.controls import build_controls
from pura_server.errors import conflict, forbidden, invalid, not_found, rate_limited
from pura_server.models import ClaimIn, ControlsIn, DevicePatchIn
from pura_server.security import lookup_hash, new_share_code, normalize_code, verify_secret
from pura_server.services.container import Services
from pura_server.store.base import AlreadyClaimed, DeviceRec
from pura_server.timeutil import iso

ONLINE_WITHIN_S = 120
SHARE_TTL = timedelta(minutes=10)
MAX_ACTIVE_CODES = 3
MAX_OUTSTANDING_CODES_NOTE = "codes are single use and expire in 10 minutes"
HISTORY_RANGES = {"1h": (timedelta(hours=1), 60), "24h": (timedelta(hours=24), 300), "7d": (timedelta(days=7), 1800)}


def _r(v: float | None, nd: int = 1) -> float | None:
    return None if v is None else round(float(v), nd)


class DeviceService:
    def __init__(self, svc: Services) -> None:
        self.svc = svc

    # ------------------------------------------------------------ snapshot
    def snapshot(self, rec: DeviceRec, uid: str, live: dict[str, Any] | None) -> dict[str, Any]:
        now = self.svc.clock()
        online = rec.last_seen is not None and (now - rec.last_seen).total_seconds() <= ONLINE_WITHIN_S
        live = live or {}
        c = rec.controls
        return {
            "device_id": rec.id,
            "name": rec.name,
            "room": rec.room,
            "online": online,
            "last_seen": iso(rec.last_seen) if rec.last_seen else None,
            "role": "owner" if rec.owner_uid == uid else "member",
            "source": rec.source,
            "reading": live.get("reading"),
            "aqi": live.get("aqi"),
            "forecast": live.get("forecast"),
            "cause": live.get("cause"),
            "controls": {k: c.get(k) for k in ("mode", "fan", "mist", "reason", "updated_at", "updated_by")},
            "reported": self.svc.bridge.reported(rec.id),
        }

    async def _snap(self, rec: DeviceRec, uid: str) -> dict[str, Any]:
        live = await self.svc.io(self.svc.store.get_live, rec.id)
        return self.snapshot(rec, uid, live)

    async def _member_device(self, uid: str, device_id: str) -> DeviceRec:
        """Return the device if uid is a member; otherwise NOT_FOUND (no existence leak)."""
        rec = await self.svc.io(self.svc.store.get_device, device_id)
        if rec is None or uid not in rec.member_uids:
            raise not_found("Device not found")
        return rec

    async def _owner_device(self, uid: str, device_id: str) -> DeviceRec:
        rec = await self._member_device(uid, device_id)
        if rec.owner_uid != uid:
            raise forbidden()
        return rec

    # ------------------------------------------------------------ reads
    async def list_all(self, uid: str) -> list[dict[str, Any]]:
        recs = await self.svc.io(self.svc.store.list_devices_for, uid)
        return [await self._snap(r, uid) for r in recs]

    async def get(self, uid: str, device_id: str) -> dict[str, Any]:
        return await self._snap(await self._member_device(uid, device_id), uid)

    async def history(self, uid: str, device_id: str, rng: str) -> dict[str, Any]:
        if rng not in HISTORY_RANGES:
            raise invalid("range must be 1h, 24h or 7d", "range", "must be 1h, 24h or 7d")
        await self._member_device(uid, device_id)
        span, bucket = HISTORY_RANGES[rng]
        now = self.svc.clock()
        rows = await self.svc.io(self.svc.store.history_buckets, device_id, now - span, now, bucket)
        points = []
        for r in rows:
            a = aqi_mod.naqi(r["pm25"], r["pm10"])["value"] if r["pm25"] is not None and r["pm10"] is not None else None
            points.append(
                {
                    "ts": iso(r["ts"]),
                    "pm25": _r(r["pm25"]),
                    "pm10": _r(r["pm10"]),
                    "aqi": a,
                    "co2_ppm": _r(r["co2_ppm"], 0),
                    "temperature_c": _r(r["temperature_c"]),
                    "humidity_pct": _r(r["humidity_pct"]),
                }
            )
        return {"range": rng, "bucket_s": bucket, "points": points[-400:]}

    # ------------------------------------------------------------ claim / share / join
    def _guess_gate(self, ip: str) -> None:
        """Refuse further claim/join attempts from an IP (or globally) that keeps failing."""
        lim, limits = self.svc.limiter, self.svc.limits
        if (
            lim.available(f"guess-ip:{ip}", limits.join_fail_ip_per_min) < 1
            or lim.available("guess-global", limits.join_fail_global_per_min) < 1
        ):
            raise rate_limited(30)

    def _guess_failed(self, ip: str) -> None:
        lim, limits = self.svc.limiter, self.svc.limits
        lim.take(f"guess-ip:{ip}", limits.join_fail_ip_per_min)
        lim.take("guess-global", limits.join_fail_global_per_min)

    async def claim(self, uid: str, body: ClaimIn, ip: str = "unknown") -> dict[str, Any]:
        self._guess_gate(ip)
        secrets_ = await self.svc.io(self.svc.store.get_secrets, body.device_id)
        stored = secrets_.claim_hash if secrets_ else self.svc.dummy_hash
        ok = verify_secret(self.svc.pepper, normalize_code(body.claim_code), stored)
        if secrets_ is None or not ok:
            # Unknown device and wrong code look the same.
            self._guess_failed(ip)
            raise not_found("Device not found or claim code is incorrect")
        try:
            rec = await self.svc.io(self.svc.store.claim_device, body.device_id, uid, body.name, body.room)
        except AlreadyClaimed as exc:
            raise conflict("This device is already claimed") from exc
        except KeyError as exc:  # pragma: no cover
            raise not_found("Device not found or claim code is incorrect") from exc
        return await self._snap(rec, uid)

    async def share(self, uid: str, device_id: str) -> dict[str, Any]:
        await self._owner_device(uid, device_id)
        now = self.svc.clock()
        code = new_share_code()
        expires = now + SHARE_TTL
        async with self.svc.locks.hold(device_id):  # at most MAX_ACTIVE_CODES live codes; oldest is revoked
            await self.svc.io(
                self.svc.store.create_share_code,
                lookup_hash(self.svc.pepper, code),
                device_id,
                uid,
                expires,
                now,
                MAX_ACTIVE_CODES,
            )
        return {"code": code, "expires_at": iso(expires)}

    async def join(self, uid: str, code: str, ip: str = "unknown") -> dict[str, Any]:
        self._guess_gate(ip)
        now = self.svc.clock()
        device_id = await self.svc.io(
            self.svc.store.consume_share_code, lookup_hash(self.svc.pepper, code.upper()), now
        )
        if device_id is None:
            self._guess_failed(ip)
            raise not_found("Code is invalid, expired or already used")
        async with self.svc.locks.hold(device_id):  # release also holds this lock, so they cannot interleave
            rec = await self.svc.io(self.svc.store.get_device, device_id)
            if rec is None or rec.owner_uid is None:
                raise not_found("Code is invalid, expired or already used")
            if uid not in rec.member_uids:
                try:
                    rec = await self.svc.io(self.svc.store.add_member, device_id, uid)
                except KeyError as exc:
                    raise not_found("Code is invalid, expired or already used") from exc
        return await self._snap(rec, uid)

    # ------------------------------------------------------------ members / patch / delete
    async def members(self, uid: str, device_id: str) -> list[dict[str, str]]:
        rec = await self._owner_device(uid, device_id)
        return [{"uid": m, "role": "owner" if m == rec.owner_uid else "member"} for m in rec.member_uids]

    async def remove_member(self, uid: str, device_id: str, target: str) -> None:
        rec = await self._owner_device(uid, device_id)
        if target == rec.owner_uid:
            raise invalid("The owner cannot be removed; release the device instead", "uid")
        if target not in rec.member_uids:
            raise not_found("Member not found")
        await self.svc.io(self.svc.store.remove_member, device_id, target)

    async def patch(self, uid: str, device_id: str, body: DevicePatchIn) -> dict[str, Any]:
        await self._owner_device(uid, device_id)
        rec = await self.svc.io(self.svc.store.update_device, device_id, body.name, body.room)
        return await self._snap(rec, uid)

    async def delete(self, uid: str, device_id: str) -> None:
        rec = await self._member_device(uid, device_id)
        async with self.svc.locks.hold(device_id):
            if rec.owner_uid == uid:
                await self.svc.io(self.svc.store.release_device, device_id, self.svc.clock())
            else:
                await self.svc.io(self.svc.store.remove_member, device_id, uid)

    # ------------------------------------------------------------ controls
    async def set_controls(self, uid: str, device_id: str, body: ControlsIn) -> dict[str, Any]:
        await self._member_device(uid, device_id)
        async with self.svc.locks.hold(device_id):
            rec = await self.svc.io(self.svc.store.get_device, device_id)
            prev = rec.controls if rec else {}
            controls = build_controls(body.mode, prev, body.fan, body.mist, self.svc.clock(), "user")
            await self.svc.io(self.svc.store.set_controls, device_id, controls)
        await self.svc.bridge.push(device_id)
        return controls

    # ------------------------------------------------------------ alerts / events
    async def get_events(self, uid: str, limit: int) -> list[dict[str, Any]]:
        rows = await self.svc.io(self.svc.store.list_events, uid, limit)
        return [{**r, "ts": iso(r["ts"])} for r in rows]
