"""Firestore store (firebase-admin / google-cloud-firestore).

Layout
  devices/{id}                    name, room, owner_uid, member_uids[], source, created_at, last_seen,
                                  offline_notified, controls{}            (client readable by members)
  devices/{id}/live/current       snapshot parts of the latest reading     (client readable by members)
  devices/{id}/history/{minute}   per-minute sums/counts                   (client readable by members)
  devices/{id}/readings/{ts}_{seq} raw readings, server only (dedupe key = doc id)
  device_secrets/{id}             key_hash, claim_hash                     (never client readable)
  server_private/pepper           hashing pepper                           (never client readable)
  share_codes/{hash}              device_id, created_by, expires_at        (server only)
  users/{uid}                     alerts{}, push_tokens[]
  users/{uid}/events/{id}         in-app events
  users/{uid}/alert_state/{dev}   hysteresis / cooldown state
"""

from __future__ import annotations

import secrets
from datetime import datetime
from typing import Any

from google.api_core import exceptions as gexc
from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

from pura_server.store.base import (
    DEFAULT_NAME,
    DEFAULT_ROOM,
    AlreadyClaimed,
    AlreadyExists,
    DeviceRec,
    DeviceSecrets,
    Store,
    default_controls,
)
from pura_server.timeutil import from_ms, to_ms

_FIELDS = ("pm25", "pm10", "co2_ppm", "temperature_c", "humidity_pct")
_READING_COLS = ("pm1", "pm25", "pm10", "temperature_c", "humidity_pct", "co2_ppm", "gas_raw")


class FirestoreStore(Store):
    name = "firestore"

    def __init__(self, client: firestore.Client) -> None:
        self.db = client

    # ------------------------------------------------------------ plumbing
    def ping(self) -> None:
        self.db.collection("server_private").document("pepper").get()

    def close(self) -> None:
        self.db.close()  # type: ignore[no-untyped-call]

    def get_or_create_pepper(self) -> bytes:
        ref = self.db.collection("server_private").document("pepper")

        @firestore.transactional
        def _tx(tx: Any) -> bytes:
            snap = ref.get(transaction=tx)
            if snap.exists:
                return bytes.fromhex(snap.get("value"))
            val = secrets.token_bytes(32)
            tx.set(ref, {"value": val.hex()})
            return val

        return _tx(self.db.transaction())  # type: ignore[no-any-return]

    def _dev(self, device_id: str) -> Any:
        return self.db.collection("devices").document(device_id)

    @staticmethod
    def _rec(doc_id: str, d: dict[str, Any]) -> DeviceRec:
        return DeviceRec(
            id=doc_id,
            name=d["name"],
            room=d["room"],
            owner_uid=d.get("owner_uid"),
            member_uids=list(d.get("member_uids", [])),
            source=d["source"],
            created_at=d["created_at"],
            last_seen=d.get("last_seen"),
            offline_notified=bool(d.get("offline_notified", False)),
            controls=dict(d["controls"]),
        )

    def _delete_collection(self, coll: Any) -> int:
        n = 0
        while True:
            docs = list(coll.limit(300).stream())
            if not docs:
                return n
            batch = self.db.batch()
            for doc in docs:
                batch.delete(doc.reference)
            batch.commit()
            n += len(docs)

    # ------------------------------------------------------------ devices
    def create_device(self, device_id: str, key_hash: str, claim_hash: str, source: str, now: datetime) -> DeviceRec:
        data: dict[str, Any] = {
            "name": DEFAULT_NAME,
            "room": DEFAULT_ROOM,
            "owner_uid": None,
            "member_uids": [],
            "source": source,
            "created_at": now,
            "last_seen": None,
            "offline_notified": False,
            "controls": default_controls(now),
        }
        batch = self.db.batch()
        batch.create(self._dev(device_id), data)
        batch.create(
            self.db.collection("device_secrets").document(device_id), {"key_hash": key_hash, "claim_hash": claim_hash}
        )
        try:
            batch.commit()
        except gexc.AlreadyExists as exc:
            raise AlreadyExists(device_id) from exc
        return self._rec(device_id, data)

    def get_device(self, device_id: str) -> DeviceRec | None:
        snap = self._dev(device_id).get()
        return self._rec(snap.id, snap.to_dict() or {}) if snap.exists else None

    def get_secrets(self, device_id: str) -> DeviceSecrets | None:
        snap = self.db.collection("device_secrets").document(device_id).get()
        if not snap.exists:
            return None
        d = snap.to_dict() or {}
        return DeviceSecrets(d["key_hash"], d["claim_hash"])

    def list_devices_for(self, uid: str) -> list[DeviceRec]:
        docs = self.db.collection("devices").where(filter=FieldFilter("member_uids", "array_contains", uid)).stream()
        recs = [self._rec(d.id, d.to_dict() or {}) for d in docs]
        return sorted(recs, key=lambda r: (r.created_at, r.id))

    def claim_device(self, device_id: str, uid: str, name: str, room: str) -> DeviceRec:
        ref = self._dev(device_id)

        @firestore.transactional
        def _tx(tx: Any) -> DeviceRec:
            snap = ref.get(transaction=tx)
            if not snap.exists:
                raise KeyError(device_id)
            d = snap.to_dict() or {}
            if d.get("owner_uid"):
                raise AlreadyClaimed(device_id)
            d.update(owner_uid=uid, name=name, room=room, member_uids=[uid])
            tx.update(ref, {"owner_uid": uid, "name": name, "room": room, "member_uids": [uid]})
            return self._rec(device_id, d)

        return _tx(self.db.transaction())  # type: ignore[no-any-return]

    def _update(self, device_id: str, fields: dict[str, Any]) -> DeviceRec:
        ref = self._dev(device_id)
        try:
            ref.update(fields)
        except gexc.NotFound as exc:
            raise KeyError(device_id) from exc
        rec = self.get_device(device_id)
        if rec is None:  # pragma: no cover
            raise KeyError(device_id)
        return rec

    def update_device(self, device_id: str, name: str | None, room: str | None) -> DeviceRec:
        fields = {k: v for k, v in (("name", name), ("room", room)) if v is not None}
        return self._update(device_id, fields)

    def release_device(self, device_id: str, now: datetime) -> None:
        ref = self._dev(device_id)
        for sub in ("readings", "history", "live"):
            self._delete_collection(ref.collection(sub))
        for doc in self.db.collection("share_codes").where(filter=FieldFilter("device_id", "==", device_id)).stream():
            doc.reference.delete()
        for udoc in self.db.collection("users").list_documents():
            for ev in udoc.collection("events").where(filter=FieldFilter("device_id", "==", device_id)).stream():
                ev.reference.delete()
            udoc.collection("alert_state").document(device_id).delete()
        ref.update(
            {
                "owner_uid": None,
                "member_uids": [],
                "name": DEFAULT_NAME,
                "room": DEFAULT_ROOM,
                "last_seen": None,
                "offline_notified": False,
                "controls": default_controls(now),
            }
        )

    def add_member(self, device_id: str, uid: str) -> DeviceRec:
        ref = self._dev(device_id)

        @firestore.transactional
        def _tx(tx: Any) -> DeviceRec:
            snap = ref.get(transaction=tx)
            d = (snap.to_dict() or {}) if snap.exists else {}
            if not d.get("owner_uid"):  # missing or released: a concurrent release must win
                raise KeyError(device_id)
            members = list(d.get("member_uids", []))
            if uid not in members:
                members.append(uid)
                tx.update(ref, {"member_uids": members})
            d["member_uids"] = members
            return self._rec(device_id, d)

        return _tx(self.db.transaction())  # type: ignore[no-any-return]

    def remove_member(self, device_id: str, uid: str) -> DeviceRec:
        return self._update(device_id, {"member_uids": firestore.ArrayRemove([uid])})

    def set_controls(self, device_id: str, controls: dict[str, Any]) -> None:
        self._dev(device_id).update({"controls": controls})

    # ------------------------------------------------------------ readings
    def insert_reading(self, device_id: str, reading: dict[str, Any], seen_at: datetime) -> bool:
        ref = self._dev(device_id)
        seq = reading.get("sequence")
        ts_ms = to_ms(reading["ts"])
        doc = ref.collection("readings").document(f"{ts_ms}_{-1 if seq is None else int(seq)}")
        row: dict[str, Any] = {k: reading.get(k) for k in _READING_COLS}
        row.update(
            ts_ms=ts_ms,
            ts=reading["ts"],
            fan=bool(reading.get("fan")),
            mist=bool(reading.get("mist")),
        )
        minute = ts_ms // 60000
        hist: dict[str, Any] = {"minute": minute, "ts_ms": minute * 60000, "n": firestore.Increment(1)}
        for f in _FIELDS:
            v = reading.get(f)
            if v is not None:
                hist[f"{f}_sum"] = firestore.Increment(float(v))
                hist[f"{f}_n"] = firestore.Increment(1)
        batch = self.db.batch()
        batch.create(doc, row)  # fails if (ts, sequence) already stored
        batch.set(ref.collection("history").document(str(minute)), hist, merge=True)
        batch.update(ref, {"offline_notified": False})
        try:
            batch.commit()
        except gexc.AlreadyExists:
            return False
        self._bump_last_seen(device_id, seen_at)
        return True

    def touch_last_seen(self, device_id: str, seen_at: datetime) -> None:
        self._bump_last_seen(device_id, seen_at)
        self._dev(device_id).update({"offline_notified": False})

    def list_device_ids(self, source: str | None = None) -> list[str]:
        coll = self.db.collection("devices")
        q = coll.where(filter=FieldFilter("source", "==", source)) if source else coll
        return sorted(d.id for d in q.stream())

    def _bump_last_seen(self, device_id: str, seen_at: datetime) -> None:
        ref = self._dev(device_id)

        @firestore.transactional
        def _tx(tx: Any) -> None:
            snap = ref.get(transaction=tx)
            cur = snap.get("last_seen")
            if cur is None or cur < seen_at:
                tx.update(ref, {"last_seen": seen_at})

        _tx(self.db.transaction())

    def recent_readings(self, device_id: str, since: datetime, until: datetime) -> list[dict[str, Any]]:
        q = (
            self._dev(device_id)
            .collection("readings")
            .where(filter=FieldFilter("ts_ms", ">=", to_ms(since)))
            .where(filter=FieldFilter("ts_ms", "<=", to_ms(until)))
            .order_by("ts_ms")
        )
        out = []
        for d in q.stream():
            r = d.to_dict()
            out.append(
                {
                    "ts": from_ms(r["ts_ms"]),
                    **{k: r.get(k) for k in _READING_COLS},
                    "fan": bool(r.get("fan")),
                    "mist": bool(r.get("mist")),
                }
            )
        return out

    def history_buckets(self, device_id: str, since: datetime, until: datetime, bucket_s: int) -> list[dict[str, Any]]:
        q = (
            self._dev(device_id)
            .collection("history")
            .where(filter=FieldFilter("ts_ms", ">=", (to_ms(since) // 60000) * 60000))
            .where(filter=FieldFilter("ts_ms", "<=", to_ms(until)))
            .order_by("ts_ms")
        )
        b = bucket_s * 1000
        acc: dict[int, dict[str, float]] = {}
        for d in q.stream():
            h = d.to_dict()
            key = (h["ts_ms"] // b) * b
            slot = acc.setdefault(key, {})
            for f in _FIELDS:
                if h.get(f"{f}_n"):
                    slot[f"{f}_sum"] = slot.get(f"{f}_sum", 0.0) + h[f"{f}_sum"]
                    slot[f"{f}_n"] = slot.get(f"{f}_n", 0.0) + h[f"{f}_n"]
        return [
            {"ts": from_ms(k), **{f: (s[f"{f}_sum"] / s[f"{f}_n"] if s.get(f"{f}_n") else None) for f in _FIELDS}}
            for k, s in sorted(acc.items())
        ]

    def get_live(self, device_id: str) -> dict[str, Any] | None:
        snap = self._dev(device_id).collection("live").document("current").get()
        return dict(snap.to_dict()) if snap.exists else None

    def set_live_if_newer(self, device_id: str, live: dict[str, Any]) -> bool:
        ref = self._dev(device_id).collection("live").document("current")

        @firestore.transactional
        def _tx(tx: Any) -> bool:
            snap = ref.get(transaction=tx)
            if snap.exists and snap.get("ts_ms") >= live["ts_ms"]:
                return False
            tx.set(ref, live)
            return True

        return _tx(self.db.transaction())  # type: ignore[no-any-return]

    # ------------------------------------------------------------ sharing
    def create_share_code(
        self, code_hash: str, device_id: str, created_by: str, expires_at: datetime, now: datetime, max_active: int
    ) -> None:
        coll = self.db.collection("share_codes")
        docs = [
            (d.reference, d.to_dict() or {})
            for d in coll.where(filter=FieldFilter("device_id", "==", device_id)).stream()
        ]
        live = sorted((x for x in docs if x[1]["expires_at"] > now), key=lambda x: x[1]["expires_at"])
        stale = [x[0] for x in docs if x[1]["expires_at"] <= now] + [
            x[0] for x in live[: max(0, len(live) - (max_active - 1))]
        ]
        for ref in stale:
            ref.delete()
        self.db.collection("share_codes").document(code_hash).create(
            {"device_id": device_id, "created_by": created_by, "expires_at": expires_at}
        )

    def consume_share_code(self, code_hash: str, now: datetime) -> str | None:
        ref = self.db.collection("share_codes").document(code_hash)

        @firestore.transactional
        def _tx(tx: Any) -> str | None:
            snap = ref.get(transaction=tx)
            if not snap.exists:
                return None
            d = snap.to_dict() or {}
            tx.delete(ref)
            if d["expires_at"] <= now:
                return None
            return str(d["device_id"])

        return _tx(self.db.transaction())  # type: ignore[no-any-return]

    # ------------------------------------------------------------ users / alerts / events
    def _user(self, uid: str) -> Any:
        return self.db.collection("users").document(uid)

    def get_alert_prefs(self, uid: str) -> dict[str, Any] | None:
        snap = self._user(uid).get()
        alerts = (snap.to_dict() or {}).get("alerts") if snap.exists else None
        return dict(alerts) if alerts else None

    def set_alert_prefs(self, uid: str, prefs: dict[str, Any]) -> None:
        self._user(uid).set({"alerts": prefs}, merge=True)

    def get_push_tokens(self, uid: str) -> list[str]:
        snap = self._user(uid).get()
        return list((snap.to_dict() or {}).get("push_tokens") or []) if snap.exists else []

    def set_push_tokens(self, uid: str, tokens: list[str]) -> None:
        self._user(uid).set({"push_tokens": tokens}, merge=True)

    def get_alert_state(self, uid: str, device_id: str) -> dict[str, Any]:
        snap = self._user(uid).collection("alert_state").document(device_id).get()
        return dict(snap.to_dict()) if snap.exists else {}

    def set_alert_state(self, uid: str, device_id: str, state: dict[str, Any]) -> None:
        self._user(uid).collection("alert_state").document(device_id).set(state)

    def add_event(self, uid: str, event: dict[str, Any]) -> None:
        data = {k: event[k] for k in ("id", "ts", "device_id", "type", "title", "body")}
        data["ts_ms"] = to_ms(event["ts"])
        self._user(uid).collection("events").document(event["id"]).create(data)

    def list_events(self, uid: str, limit: int) -> list[dict[str, Any]]:
        q = self._user(uid).collection("events").order_by("ts_ms", direction=firestore.Query.DESCENDING).limit(limit)
        return [
            {k: (d.to_dict() or {})[k] for k in ("id", "ts", "device_id", "type", "title", "body")} for d in q.stream()
        ]

    # ------------------------------------------------------------ jobs
    def find_newly_offline(self, cutoff: datetime) -> list[DeviceRec]:
        q = self.db.collection("devices").where(filter=FieldFilter("last_seen", "<", cutoff))
        recs = [self._rec(d.id, d.to_dict() or {}) for d in q.stream()]
        return [r for r in recs if r.owner_uid and not r.offline_notified]

    def set_offline_notified(self, device_id: str, value: bool) -> None:
        self._dev(device_id).update({"offline_notified": value})

    def purge_before(self, cutoff: datetime, now: datetime) -> dict[str, int]:
        cut = to_ms(cutoff)
        r = e = 0
        for dev in self.db.collection("devices").list_documents():
            for sub in ("readings", "history"):
                n = self._delete_query(dev.collection(sub).where(filter=FieldFilter("ts_ms", "<", cut)))
                if sub == "readings":
                    r += n
        for udoc in self.db.collection("users").list_documents():
            e += self._delete_query(udoc.collection("events").where(filter=FieldFilter("ts_ms", "<", cut)))
        s = self._delete_query(self.db.collection("share_codes").where(filter=FieldFilter("expires_at", "<=", now)))
        return {"readings": r, "events": e, "share_codes": s}

    def _delete_query(self, query: Any) -> int:
        n = 0
        while True:
            docs = list(query.limit(300).stream())
            if not docs:
                return n
            batch = self.db.batch()
            for doc in docs:
                batch.delete(doc.reference)
            batch.commit()
            n += len(docs)
