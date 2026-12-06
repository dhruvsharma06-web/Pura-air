"""Cloud accounts, local telemetry.

Readings arrive every 5 seconds. Writing each one to Firestore, and reading three
hours back for every forecast, would spend a free project's daily quota in
minutes. So the fast stream lives in the server's own SQLite file, and Firestore
keeps what must be shared and survive: devices, owners, members, controls, share
codes, alert settings, push tokens and events. The latest snapshot is copied to
Firestore at most once a minute.

One server process only: the device cache is authoritative for what it writes.
"""

from __future__ import annotations

import contextlib
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Any

from pura_server.store.base import AlreadyExists, DeviceRec, DeviceSecrets, Store

log = logging.getLogger("pura.store")

REFRESH_S = 600.0  # picks up devices provisioned by another process
MISS_S = 60.0  # an unknown id costs one cloud read per minute at most
MISS_MAX = 2000
RETRY_S = 60.0  # after a failed refresh
PING_S = 30.0
SECRET_S = 300.0
PREFS_S = 300.0
MIRROR_S = 60.0


class HybridStore(Store):
    def __init__(self, cloud: Store, hot: Store, clock: Callable[[], float] = time.monotonic) -> None:
        self.cloud, self.hot, self._clock = cloud, hot, clock
        self.name = f"{cloud.name}+{hot.name}"
        self._lock = threading.RLock()
        self._devs: dict[str, DeviceRec] = {}
        self._load_lock = threading.Lock()
        self._loaded = False
        self._due_at = float("-inf")  # next refresh; pushed out after success (10 min) or failure (60 s)
        self._gen: dict[str, int] = {}  # bumped on every write so a slow refresh cannot undo it
        self._dev_locks: dict[str, threading.Lock] = {}
        self._cloud_ok_until = float("-inf")
        self._miss: OrderedDict[str, float] = OrderedDict()
        self._secrets: dict[str, tuple[float, DeviceSecrets]] = {}
        self._prefs: dict[str, tuple[float, dict[str, Any] | None]] = {}
        self._mirrored: dict[str, float] = {}

    # ------------------------------------------------------------ plumbing
    def ping(self) -> None:
        self.hot.ping()
        now = self._clock()
        if now >= self._cloud_ok_until:  # the cloud answer is reused briefly: /ready is polled often
            self.cloud.ping()
            self._cloud_ok_until = now + PING_S

    def close(self) -> None:
        self.hot.close()
        self.cloud.close()

    def get_or_create_pepper(self) -> bytes:
        return self.cloud.get_or_create_pepper()

    def _dlock(self, device_id: str) -> threading.Lock:
        with self._lock:
            return self._dev_locks.setdefault(device_id, threading.Lock())

    def _known_locally(self, rec: DeviceRec) -> None:
        if self.hot.get_device(rec.id) is None:
            # Local rows never authenticate anyone: the real hashes stay in the cloud.
            with contextlib.suppress(AlreadyExists):
                self.hot.create_device(rec.id, "-", "-", rec.source, rec.created_at)

    def _keep(self, rec: DeviceRec) -> DeviceRec:
        """Cache a record we just wrote (or read on demand) and make sure the local file knows the device."""
        self._known_locally(rec)
        with self._lock:
            self._gen[rec.id] = self._gen.get(rec.id, 0) + 1
            self._devs[rec.id] = rec
            self._miss.pop(rec.id, None)
        return rec

    def _load(self) -> None:
        if self._clock() < self._due_at:
            return
        first = not self._loaded
        # Only one refresh at a time; others keep using the cache instead of queueing behind the cloud.
        if not self._load_lock.acquire(blocking=first):
            return
        try:
            now = self._clock()
            if now < self._due_at:
                return
            with self._lock:
                before = dict(self._gen)
            try:
                ids = self.cloud.list_device_ids()
                fresh = {i: r for i in ids if (r := self.cloud.get_device(i)) is not None}
                for r in fresh.values():
                    self._known_locally(r)
            except Exception as exc:
                if first:
                    raise
                log.warning("device refresh failed", extra={"error": type(exc).__name__})
                self._due_at = self._clock() + RETRY_S
                return
            with self._lock:
                # A device written while we were reading is newer than our copy: leave it alone.
                for i, rec in fresh.items():
                    if self._gen.get(i, 0) != before.get(i, 0):
                        continue
                    old = self._devs.get(i)
                    # A reason-only change is kept in memory, so prefer it when nothing else moved.
                    if old is not None and _same_outputs(old.controls, rec.controls):
                        rec = replace(rec, controls=old.controls)
                    self._devs[i] = rec
                    self._miss.pop(i, None)
                for gone in set(self._devs) - set(ids):
                    if self._gen.get(gone, 0) == before.get(gone, 0):
                        del self._devs[gone]
                self._loaded = True
                self._due_at = now + REFRESH_S
        finally:
            self._load_lock.release()

    def _find(self, device_id: str) -> DeviceRec | None:
        self._load()
        with self._lock:
            rec = self._devs.get(device_id)
            if rec is not None:
                return rec
            now = self._clock()
            if self._miss.get(device_id, -1e9) + MISS_S > now:
                return None
            before = self._gen.get(device_id, 0)
        found = self.cloud.get_device(device_id)
        with self._lock:
            if self._gen.get(device_id, 0) != before:  # written meanwhile: the cache is newer
                return self._devs.get(device_id)
            if found is None:
                self._miss[device_id] = now
                self._miss.move_to_end(device_id)
                while len(self._miss) > MISS_MAX:
                    self._miss.popitem(last=False)  # forget the oldest, not everything
                return None
        return self._keep(found)

    def _out(self, rec: DeviceRec) -> DeviceRec:
        """A copy with the live fields from the local file."""
        h = self.hot.get_device(rec.id)
        # A device that has not reported since the switch keeps the cloud's last_seen.
        seen = h.last_seen if h is not None and h.last_seen is not None else rec.last_seen
        return replace(
            rec,
            member_uids=list(rec.member_uids),
            controls=dict(rec.controls),
            last_seen=seen,
            offline_notified=h.offline_notified if h else rec.offline_notified,
        )

    # ------------------------------------------------------------- devices
    def create_device(self, device_id: str, key_hash: str, claim_hash: str, source: str, now: datetime) -> DeviceRec:
        with self._dlock(device_id):
            rec = self.cloud.create_device(device_id, key_hash, claim_hash, source, now)
            return self._out(self._keep(rec))

    def get_device(self, device_id: str) -> DeviceRec | None:
        rec = self._find(device_id)
        return self._out(rec) if rec else None

    def get_secrets(self, device_id: str) -> DeviceSecrets | None:
        with self._lock:
            hit = self._secrets.get(device_id)
            if hit and hit[0] + SECRET_S > self._clock():
                return hit[1]
        if self._find(device_id) is None:
            return None
        sec = self.cloud.get_secrets(device_id)
        if sec is not None:
            with self._lock:
                self._secrets[device_id] = (self._clock(), sec)
        return sec

    def list_devices_for(self, uid: str) -> list[DeviceRec]:
        self._load()
        with self._lock:
            mine = [r for r in self._devs.values() if uid in r.member_uids]
        return [self._out(r) for r in sorted(mine, key=lambda r: (r.created_at, r.id))]

    def list_device_ids(self, source: str | None = None) -> list[str]:
        self._load()
        with self._lock:
            return sorted(i for i, r in self._devs.items() if source is None or r.source == source)

    def claim_device(self, device_id: str, uid: str, name: str, room: str) -> DeviceRec:
        with self._dlock(device_id):
            return self._out(self._keep(self.cloud.claim_device(device_id, uid, name, room)))

    def update_device(self, device_id: str, name: str | None, room: str | None) -> DeviceRec:
        with self._dlock(device_id):
            return self._out(self._keep(self.cloud.update_device(device_id, name, room)))

    def release_device(self, device_id: str, now: datetime) -> None:
        with self._dlock(device_id):
            # Local data first: a failure later must never leave the old owner's
            # readings where the next owner can see them.
            if self.hot.get_device(device_id) is not None:
                self.hot.release_device(device_id, now)
            with self._lock:
                self._mirrored.pop(device_id, None)
                self._gen[device_id] = self._gen.get(device_id, 0) + 1  # a refresh in flight is now stale
                old = self._devs.get(device_id)
                if old is not None:  # never show the old owner's last_seen, even if the cloud step fails
                    self._devs[device_id] = replace(old, last_seen=None, offline_notified=False)
            self.cloud.release_device(device_id, now)
            rec = self.cloud.get_device(device_id)
            if rec is not None:
                self._keep(rec)

    def add_member(self, device_id: str, uid: str) -> DeviceRec:
        with self._dlock(device_id):
            return self._out(self._keep(self.cloud.add_member(device_id, uid)))

    def remove_member(self, device_id: str, uid: str) -> DeviceRec:
        with self._dlock(device_id):
            return self._out(self._keep(self.cloud.remove_member(device_id, uid)))

    def set_controls(self, device_id: str, controls: dict[str, Any]) -> None:
        with self._dlock(device_id):
            rec = self._find(device_id)
            # The reason text follows every reading; only real changes go to the cloud.
            if rec is None or not _same_outputs(rec.controls, controls):
                self.cloud.set_controls(device_id, controls)
            if rec is not None:
                with self._lock:
                    self._gen[device_id] = self._gen.get(device_id, 0) + 1
                    self._devs[device_id] = replace(rec, controls=dict(controls))

    # ----------------------------------------------------------- telemetry
    def touch_last_seen(self, device_id: str, seen_at: datetime) -> None:
        self.hot.touch_last_seen(device_id, seen_at)

    def insert_reading(self, device_id: str, reading: dict[str, Any], seen_at: datetime) -> bool:
        return self.hot.insert_reading(device_id, reading, seen_at)

    def recent_readings(self, device_id: str, since: datetime, until: datetime) -> list[dict[str, Any]]:
        return self.hot.recent_readings(device_id, since, until)

    def history_buckets(self, device_id: str, since: datetime, until: datetime, bucket_s: int) -> list[dict[str, Any]]:
        return self.hot.history_buckets(device_id, since, until, bucket_s)

    def get_live(self, device_id: str) -> dict[str, Any] | None:
        return self.hot.get_live(device_id)

    def set_live_if_newer(self, device_id: str, live: dict[str, Any]) -> bool:
        if not self.hot.set_live_if_newer(device_id, live):
            return False
        with self._lock:
            now = self._clock()
            due = self._mirrored.get(device_id, -1e9) + MIRROR_S <= now
            if due:
                self._mirrored[device_id] = now
        if due:
            try:
                self.cloud.set_live_if_newer(device_id, live)
            except Exception as exc:  # the copy is a convenience: never lose a reading for it
                log.warning("live copy failed", extra={"error": type(exc).__name__})
        return True

    # ------------------------------------------------------------- sharing
    def create_share_code(
        self, code_hash: str, device_id: str, created_by: str, expires_at: datetime, now: datetime, max_active: int
    ) -> None:
        self.cloud.create_share_code(code_hash, device_id, created_by, expires_at, now, max_active)

    def consume_share_code(self, code_hash: str, now: datetime) -> str | None:
        return self.cloud.consume_share_code(code_hash, now)

    # --------------------------------------------------------------- users
    def get_alert_prefs(self, uid: str) -> dict[str, Any] | None:
        with self._lock:
            hit = self._prefs.get(uid)
            if hit and hit[0] + PREFS_S > self._clock():
                return dict(hit[1]) if hit[1] is not None else None
        prefs = self.cloud.get_alert_prefs(uid)
        with self._lock:
            self._prefs[uid] = (self._clock(), prefs)
        return dict(prefs) if prefs is not None else None

    def set_alert_prefs(self, uid: str, prefs: dict[str, Any]) -> None:
        self.cloud.set_alert_prefs(uid, prefs)
        with self._lock:
            self._prefs[uid] = (self._clock(), dict(prefs))

    def get_push_tokens(self, uid: str) -> list[str]:
        return self.cloud.get_push_tokens(uid)

    def set_push_tokens(self, uid: str, tokens: list[str]) -> None:
        self.cloud.set_push_tokens(uid, tokens)

    def get_alert_state(self, uid: str, device_id: str) -> dict[str, Any]:
        return self.hot.get_alert_state(uid, device_id)

    def set_alert_state(self, uid: str, device_id: str, state: dict[str, Any]) -> None:
        self.hot.set_alert_state(uid, device_id, state)

    def add_event(self, uid: str, event: dict[str, Any]) -> None:
        self.cloud.add_event(uid, event)

    def list_events(self, uid: str, limit: int) -> list[dict[str, Any]]:
        return self.cloud.list_events(uid, limit)

    # ---------------------------------------------------------------- jobs
    def find_newly_offline(self, cutoff: datetime) -> list[DeviceRec]:
        self._load()
        with self._lock:
            owned = [r for r in self._devs.values() if r.owner_uid is not None]
        full = [self._out(r) for r in owned]
        return [r for r in full if r.last_seen is not None and r.last_seen < cutoff and not r.offline_notified]

    def set_offline_notified(self, device_id: str, value: bool) -> None:
        self.hot.set_offline_notified(device_id, value)

    def purge_before(self, cutoff: datetime, now: datetime) -> dict[str, int]:
        a, b = self.hot.purge_before(cutoff, now), self.cloud.purge_before(cutoff, now)
        return {k: a.get(k, 0) + b.get(k, 0) for k in {*a, *b}}


def _same_outputs(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return all(a.get(k) == b.get(k) for k in ("mode", "fan", "mist", "updated_at", "updated_by"))
