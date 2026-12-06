"""One contract suite, run against SqliteStore and (when the emulator is available) FirestoreStore."""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from pura_server.store.base import AlreadyClaimed, AlreadyExists, Store
from pura_server.store.sqlite import MIGRATIONS, SqliteStore

T0 = datetime(2026, 12, 2, 17, 0, 0, tzinfo=UTC)


@pytest.fixture(params=["sqlite", "hybrid", pytest.param("firestore", marks=pytest.mark.firestore)])
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Store]:
    if request.param == "sqlite":
        s: Store = SqliteStore(str(tmp_path / "s.db"))
        yield s
        s.close()
        return
    if request.param == "hybrid":
        from pura_server.store.hybrid import HybridStore

        h: Store = HybridStore(SqliteStore(str(tmp_path / "cloud.db")), SqliteStore(str(tmp_path / "hot.db")))
        yield h
        h.close()
        return
    from google.auth.credentials import AnonymousCredentials
    from google.cloud import firestore

    from pura_server.store.firestore import FirestoreStore

    client = firestore.Client(project="demo-pura", credentials=AnonymousCredentials())
    fs = FirestoreStore(client)
    yield fs
    # emulator is shared: use unique ids per test (see `did`) instead of wiping


@pytest.fixture
def did() -> str:
    return "D" + uuid.uuid4().hex[:8]


def reading(ts: datetime, pm25: float = 30.0, seq: int | None = None, **kw: Any) -> dict[str, Any]:
    return {"ts": ts, "pm25": pm25, "pm10": pm25 * 1.5, "sequence": seq, "fan": True, "mist": False, **kw}


def mk(store: Store, did: str, uid: str | None = None) -> None:
    store.create_device(did, "kh", "ch", "device", T0)
    if uid:
        store.claim_device(did, uid, "Bedroom", "bedroom")


def test_create_get_and_duplicate(store: Store, did: str) -> None:
    rec = store.create_device(did, "kh", "ch", "device", T0)
    assert rec.owner_uid is None and rec.member_uids == [] and rec.controls["mode"] == "SMART"
    got = store.get_device(did)
    assert got is not None and got.id == did and got.source == "device"
    assert store.get_device("nope-nope") is None
    sec = store.get_secrets(did)
    assert sec is not None and (sec.key_hash, sec.claim_hash) == ("kh", "ch")
    assert store.get_secrets("nope-nope") is None
    with pytest.raises(AlreadyExists):
        store.create_device(did, "x", "y", "device", T0)


def test_claim_is_atomic_and_listing(store: Store, did: str) -> None:
    mk(store, did)
    rec = store.claim_device(did, "u1", "Bedroom", "bedroom")
    assert rec.owner_uid == "u1" and rec.member_uids == ["u1"] and rec.name == "Bedroom"
    with pytest.raises(AlreadyClaimed):
        store.claim_device(did, "u2", "X", "other")
    with pytest.raises(KeyError):
        store.claim_device("missing-dev", "u2", "X", "other")
    assert [d.id for d in store.list_devices_for("u1")] == [did]
    assert store.list_devices_for(f"nobody-{did}") == []


def test_update_members_release(store: Store, did: str) -> None:
    mk(store, did, "u1")
    r = store.update_device(did, "Study", None)
    assert r.name == "Study" and r.room == "bedroom"
    r = store.update_device(did, None, "office")
    assert r.room == "office"
    r = store.add_member(did, "u2")
    assert set(r.member_uids) == {"u1", "u2"}
    r = store.add_member(did, "u2")  # idempotent
    assert r.member_uids.count("u2") == 1
    assert [d.id for d in store.list_devices_for("u2")] == [did]
    r = store.remove_member(did, "u2")
    assert r.member_uids == ["u1"]
    store.insert_reading(did, reading(T0), T0)
    store.set_live_if_newer(did, {"ts_ms": int(T0.timestamp() * 1000), "aqi": {}})
    store.create_share_code("hash1", did, "u1", T0 + timedelta(minutes=10), T0, 3)
    store.add_event("u1", {"id": "e1" + did, "ts": T0, "device_id": did, "type": "offline", "title": "t", "body": "b"})
    store.release_device(did, T0)
    rec = store.get_device(did)
    assert rec is not None and rec.owner_uid is None and rec.member_uids == [] and rec.last_seen is None
    assert rec.name == "Unclaimed"
    assert store.get_live(did) is None
    assert store.recent_readings(did, T0 - timedelta(days=1), T0 + timedelta(days=1)) == []
    assert store.consume_share_code("hash1", T0) is None
    assert store.list_events("u1", 50) == []
    store.claim_device(did, "u3", "New", "living")  # can be claimed again


def test_missing_device_mutations(store: Store) -> None:
    with pytest.raises(KeyError):
        store.update_device("nope-nope", "n", None)
    with pytest.raises(KeyError):
        store.add_member("nope-nope", "u")
    with pytest.raises(KeyError):
        store.remove_member("nope-nope", "u")


def test_controls_roundtrip(store: Store, did: str) -> None:
    mk(store, did, "u1")
    c = {
        "mode": "MANUAL",
        "fan": True,
        "mist": True,
        "reason": "r",
        "updated_at": "2026-12-02T17:00:00Z",
        "updated_by": "user",
    }
    store.set_controls(did, c)
    rec = store.get_device(did)
    assert rec is not None and rec.controls == c


def test_readings_dedupe_order_and_last_seen(store: Store, did: str) -> None:
    mk(store, did, "u1")
    assert store.insert_reading(did, reading(T0, seq=1), T0)
    assert not store.insert_reading(did, reading(T0, seq=1), T0)  # duplicate
    assert store.insert_reading(did, reading(T0, seq=2), T0)  # same ts, new sequence
    assert store.insert_reading(did, reading(T0), T0)  # no sequence
    assert not store.insert_reading(did, reading(T0), T0)
    assert store.insert_reading(did, reading(T0 - timedelta(minutes=5), 20.0), T0 + timedelta(seconds=5))
    rows = store.recent_readings(did, T0 - timedelta(hours=1), T0)
    assert [r["pm25"] for r in rows][0] == 20.0 and len(rows) == 4
    assert rows[0]["fan"] is True and rows[0]["mist"] is False
    assert store.recent_readings(did, T0 - timedelta(minutes=1), T0 - timedelta(seconds=1)) == []
    rec = store.get_device(did)
    assert rec is not None and rec.last_seen == T0 + timedelta(seconds=5)
    # last_seen never moves backwards
    store.insert_reading(did, reading(T0 - timedelta(minutes=9)), T0 - timedelta(minutes=9))
    rec = store.get_device(did)
    assert rec is not None and rec.last_seen == T0 + timedelta(seconds=5)


def test_history_buckets_mean(store: Store, did: str) -> None:
    mk(store, did, "u1")
    t = T0.replace(minute=0)
    for i, (p, co2) in enumerate([(10.0, 400.0), (20.0, None), (60.0, 600.0)]):
        store.insert_reading(did, reading(t + timedelta(minutes=i), p, co2_ppm=co2), t)
    store.insert_reading(did, reading(t + timedelta(minutes=10), 100.0), t)
    b = store.history_buckets(did, t - timedelta(hours=1), t + timedelta(hours=1), 300)
    assert len(b) == 2
    assert b[0]["ts"] == t and b[0]["pm25"] == pytest.approx(30.0) and b[0]["co2_ppm"] == pytest.approx(500.0)
    assert b[1]["pm25"] == pytest.approx(100.0) and b[1]["co2_ppm"] is None
    assert store.history_buckets(did, t + timedelta(hours=2), t + timedelta(hours=3), 300) == []


def test_live_only_replaced_by_newer(store: Store, did: str) -> None:
    mk(store, did, "u1")
    assert store.get_live(did) is None
    assert store.set_live_if_newer(did, {"ts_ms": 2000, "reading": {"pm25": 2}})
    assert not store.set_live_if_newer(did, {"ts_ms": 1000, "reading": {"pm25": 1}})
    assert not store.set_live_if_newer(did, {"ts_ms": 2000, "reading": {"pm25": 9}})
    live = store.get_live(did)
    assert live is not None and live["reading"]["pm25"] == 2
    assert store.set_live_if_newer(did, {"ts_ms": 3000, "reading": {"pm25": 3}})


def test_share_code_single_use_and_expiry(store: Store, did: str) -> None:
    mk(store, did, "u1")
    h = "h" + did
    store.create_share_code(h, did, "u1", T0 + timedelta(minutes=10), T0, 3)
    assert store.consume_share_code(h, T0 + timedelta(minutes=1)) == did
    assert store.consume_share_code(h, T0 + timedelta(minutes=1)) is None
    h2 = "x" + did
    store.create_share_code(h2, did, "u1", T0 + timedelta(minutes=10), T0, 3)
    assert store.consume_share_code(h2, T0 + timedelta(minutes=10)) is None  # expired (boundary)
    assert store.consume_share_code(h2, T0) is None  # and now gone
    assert store.consume_share_code("never-existed", T0) is None


def test_alert_prefs_tokens_state_events(store: Store, did: str) -> None:
    uid = "user-" + did
    assert store.get_alert_prefs(uid) is None
    prefs = {"enabled": True, "aqi_threshold": 120, "forecast_warnings": False, "offline": True}
    store.set_alert_prefs(uid, prefs)
    assert store.get_alert_prefs(uid) == prefs
    assert store.get_push_tokens(uid) == []
    store.set_push_tokens(uid, ["t1", "t2"])
    assert store.get_push_tokens(uid) == ["t1", "t2"]
    assert store.get_alert_prefs(uid) == prefs  # independent
    assert store.get_alert_state(uid, did) == {}
    store.set_alert_state(uid, did, {"aqi_armed": False})
    assert store.get_alert_state(uid, did) == {"aqi_armed": False}
    for i in range(3):
        store.add_event(
            uid,
            {
                "id": f"{did}{i}",
                "ts": T0 + timedelta(minutes=i),
                "device_id": did,
                "type": "aqi_high",
                "title": "t",
                "body": "b",
            },
        )
    evs = store.list_events(uid, 2)
    assert [e["id"] for e in evs] == [f"{did}2", f"{did}1"]
    assert evs[0]["ts"] == T0 + timedelta(minutes=2)
    assert store.list_events(f"nobody-{did}", 10) == []


def test_offline_detection_and_flag(store: Store, did: str) -> None:
    mk(store, did, "u1")
    assert store.find_newly_offline(T0) == []  # never seen
    store.insert_reading(did, reading(T0), T0)
    assert store.find_newly_offline(T0 - timedelta(seconds=1)) == []
    assert did in [d.id for d in store.find_newly_offline(T0 + timedelta(seconds=121))]
    store.set_offline_notified(did, True)
    assert did not in [d.id for d in store.find_newly_offline(T0 + timedelta(hours=1))]
    store.insert_reading(did, reading(T0 + timedelta(minutes=1)), T0 + timedelta(minutes=1))  # clears flag
    rec = store.get_device(did)
    assert rec is not None and rec.offline_notified is False


def test_unclaimed_device_never_flagged_offline(store: Store, did: str) -> None:
    mk(store, did)
    store.insert_reading(did, reading(T0), T0)
    assert did not in [d.id for d in store.find_newly_offline(T0 + timedelta(hours=1))]


def test_purge_retention(store: Store, did: str) -> None:
    mk(store, did, "u1")
    uid = "purge-" + did
    old, new = T0 - timedelta(days=40), T0 - timedelta(days=1)
    store.insert_reading(did, reading(old), old)
    store.insert_reading(did, reading(new), new)
    store.add_event(uid, {"id": "o" + did, "ts": old, "device_id": did, "type": "offline", "title": "t", "body": "b"})
    store.add_event(uid, {"id": "n" + did, "ts": new, "device_id": did, "type": "offline", "title": "t", "body": "b"})
    store.create_share_code("old" + did, did, "u1", T0 - timedelta(days=2), T0 - timedelta(days=3), 3)
    out = store.purge_before(T0 - timedelta(days=30), T0)
    assert out["readings"] >= 1 and out["events"] >= 1 and out["share_codes"] >= 1
    rows = store.recent_readings(did, T0 - timedelta(days=60), T0)
    assert [r["ts"] for r in rows] == [new]
    assert [e["id"] for e in store.list_events(uid, 10)] == ["n" + did]


def test_ping_and_pepper_stable(store: Store) -> None:
    store.ping()
    p = store.get_or_create_pepper()
    assert len(p) == 32 and store.get_or_create_pepper() == p


# ----------------------------------------------------------------- sqlite specifics
def test_sqlite_pragmas_migrations_and_constraints(tmp_path: Path) -> None:
    path = str(tmp_path / "x.db")
    s = SqliteStore(path)
    assert s.schema_version() == MIGRATIONS[-1][0]
    assert s._q("PRAGMA journal_mode")[0][0] == "wal"
    assert s._q("PRAGMA foreign_keys")[0][0] == 1
    s.create_device("DEV-1", "k", "c", "device", T0)
    s.close()
    s2 = SqliteStore(path)  # re-open: migrations are idempotent, data persists
    assert s2.schema_version() == MIGRATIONS[-1][0]
    assert s2.get_device("DEV-1") is not None
    with pytest.raises(sqlite3.IntegrityError):
        s2._conn.execute("INSERT INTO readings(device_id, ts_ms, pm25, pm10) VALUES ('DEV-1', 1, 5000, 1)")
    with pytest.raises(sqlite3.IntegrityError):
        s2._conn.execute("INSERT INTO readings(device_id, ts_ms, pm25, pm10) VALUES ('NOPE', 1, 5, 1)")
    with pytest.raises(sqlite3.IntegrityError):
        s2._conn.execute("UPDATE devices SET room='garage' WHERE id='DEV-1'")
    s2.close()


def test_sqlite_transaction_rolls_back(tmp_path: Path) -> None:
    s = SqliteStore(str(tmp_path / "r.db"))
    s.create_device("DEV-1", "k", "c", "device", T0)
    with pytest.raises(RuntimeError), s._tx() as c:
        c.execute("UPDATE devices SET name='changed' WHERE id='DEV-1'")
        raise RuntimeError
    rec = s.get_device("DEV-1")
    assert rec is not None and rec.name == "Unclaimed"
    s.close()


def test_share_code_cap_revokes_oldest_and_drops_expired(store: Store, did: str) -> None:
    mk(store, did, "u1")
    for i in range(5):
        now = T0 + timedelta(minutes=i)
        store.create_share_code(f"c{i}{did}", did, "u1", now + timedelta(minutes=10), now, 3)
    now = T0 + timedelta(minutes=5)
    got = [store.consume_share_code(f"c{i}{did}", now) for i in range(5)]
    assert got == [None, None, did, did, did]  # only the newest 3 survive
    store.create_share_code(f"e{did}", did, "u1", T0 + timedelta(minutes=20), T0 + timedelta(minutes=10), 3)
    store.create_share_code(f"f{did}", did, "u1", T0 + timedelta(minutes=40), T0 + timedelta(minutes=30), 3)
    assert store.consume_share_code(f"e{did}", T0 + timedelta(minutes=31)) is None  # expired code was dropped


def test_add_member_requires_owned_device(store: Store, did: str) -> None:
    mk(store, did)  # unclaimed
    with pytest.raises(KeyError):
        store.add_member(did, "u2")
    store.claim_device(did, "u1", "Bedroom", "bedroom")
    store.release_device(did, T0)
    with pytest.raises(KeyError):
        store.add_member(did, "u2")
