"""SQLite store: WAL, versioned migrations, constraints, explicit transactions."""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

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

MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
        CREATE TABLE meta (key TEXT PRIMARY KEY, value BLOB NOT NULL);
        CREATE TABLE devices (
            id TEXT PRIMARY KEY CHECK (length(id) BETWEEN 3 AND 40),
            name TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 40),
            room TEXT NOT NULL CHECK (room IN ('bedroom','living','kitchen','office','other')),
            owner_uid TEXT,
            source TEXT NOT NULL CHECK (source IN ('device','simulator')),
            created_ms INTEGER NOT NULL,
            last_seen_ms INTEGER,
            offline_notified INTEGER NOT NULL DEFAULT 0 CHECK (offline_notified IN (0,1)),
            controls_json TEXT NOT NULL,
            live_json TEXT,
            live_ts_ms INTEGER
        );
        CREATE INDEX idx_devices_owner ON devices(owner_uid);
        CREATE TABLE device_secrets (
            device_id TEXT PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
            key_hash TEXT NOT NULL,
            claim_hash TEXT NOT NULL
        );
        CREATE TABLE members (
            device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
            uid TEXT NOT NULL,
            added_ms INTEGER NOT NULL,
            PRIMARY KEY (device_id, uid)
        );
        CREATE INDEX idx_members_uid ON members(uid);
        CREATE TABLE readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
            ts_ms INTEGER NOT NULL,
            sequence INTEGER NOT NULL DEFAULT -1,
            pm1 REAL CHECK (pm1 IS NULL OR pm1 BETWEEN 0 AND 1000),
            pm25 REAL NOT NULL CHECK (pm25 BETWEEN 0 AND 1000),
            pm10 REAL NOT NULL CHECK (pm10 BETWEEN 0 AND 2000),
            temperature_c REAL CHECK (temperature_c IS NULL OR temperature_c BETWEEN -20 AND 70),
            humidity_pct REAL CHECK (humidity_pct IS NULL OR humidity_pct BETWEEN 0 AND 100),
            co2_ppm REAL CHECK (co2_ppm IS NULL OR co2_ppm BETWEEN 250 AND 10000),
            gas_raw REAL CHECK (gas_raw IS NULL OR gas_raw BETWEEN 0 AND 4095),
            fan INTEGER NOT NULL DEFAULT 0 CHECK (fan IN (0,1)),
            mist INTEGER NOT NULL DEFAULT 0 CHECK (mist IN (0,1)),
            UNIQUE (device_id, ts_ms, sequence)
        );
        CREATE INDEX idx_readings_dev_ts ON readings(device_id, ts_ms);
        CREATE INDEX idx_readings_ts ON readings(ts_ms);
        CREATE TABLE share_codes (
            code_hash TEXT PRIMARY KEY,
            device_id TEXT NOT NULL REFERENCES devices(id) ON DELETE CASCADE,
            created_by TEXT NOT NULL,
            expires_ms INTEGER NOT NULL
        );
        CREATE INDEX idx_share_expires ON share_codes(expires_ms);
        CREATE TABLE users (
            uid TEXT PRIMARY KEY,
            alerts_json TEXT,
            push_tokens_json TEXT NOT NULL DEFAULT '[]'
        );
        CREATE TABLE events (
            id TEXT PRIMARY KEY,
            uid TEXT NOT NULL,
            ts_ms INTEGER NOT NULL,
            device_id TEXT NOT NULL,
            type TEXT NOT NULL CHECK (type IN ('aqi_high','forecast_high','offline','control')),
            title TEXT NOT NULL,
            body TEXT NOT NULL
        );
        CREATE INDEX idx_events_uid_ts ON events(uid, ts_ms DESC);
        CREATE INDEX idx_events_ts ON events(ts_ms);
        CREATE TABLE alert_state (
            uid TEXT NOT NULL,
            device_id TEXT NOT NULL,
            state_json TEXT NOT NULL,
            PRIMARY KEY (uid, device_id)
        );
        """,
    ),
]

_READING_COLS = (
    "pm1",
    "pm25",
    "pm10",
    "temperature_c",
    "humidity_pct",
    "co2_ppm",
    "gas_raw",
)


_INSERT_READING = (  # column names are module constants, never user input
    "INSERT OR IGNORE INTO readings(device_id, ts_ms, sequence, "  # noqa: S608
    + ",".join(_READING_COLS)
    + ", fan, mist) VALUES (?,?,?,"
    + ",".join("?" * len(_READING_COLS))
    + ",?,?)"
)


class SqliteStore(Store):
    name = "sqlite"

    def __init__(self, path: str) -> None:
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.execute("PRAGMA synchronous = NORMAL")
        self._conn.execute("PRAGMA busy_timeout = 5000")
        self._migrate()

    # ------------------------------------------------------------ plumbing
    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")

    def _q(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def _migrate(self) -> None:
        with self._lock:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations "
                "(version INTEGER PRIMARY KEY, applied_ms INTEGER NOT NULL)"
            )
            done = {r[0] for r in self._conn.execute("SELECT version FROM schema_migrations")}
            for version, sql in MIGRATIONS:
                if version in done:
                    continue
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    for stmt in [s for s in sql.split(";") if s.strip()]:
                        self._conn.execute(stmt)
                    self._conn.execute(
                        "INSERT INTO schema_migrations(version, applied_ms) VALUES (?, strftime('%s','now')*1000)",
                        (version,),
                    )
                except BaseException:
                    self._conn.execute("ROLLBACK")
                    raise
                self._conn.execute("COMMIT")

    def schema_version(self) -> int:
        return int(self._q("SELECT MAX(version) FROM schema_migrations")[0][0])

    def ping(self) -> None:
        self._q("SELECT 1")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def get_or_create_pepper(self) -> bytes:
        with self._tx() as c:
            row = c.execute("SELECT value FROM meta WHERE key='pepper'").fetchone()
            if row:
                return bytes(row[0])
            pepper = secrets.token_bytes(32)
            c.execute("INSERT INTO meta(key, value) VALUES ('pepper', ?)", (pepper,))
            return pepper

    # ------------------------------------------------------------ devices
    def _rec(self, c: sqlite3.Connection, row: sqlite3.Row) -> DeviceRec:
        members = [
            r[0] for r in c.execute("SELECT uid FROM members WHERE device_id=? ORDER BY added_ms, uid", (row["id"],))
        ]
        return DeviceRec(
            id=row["id"],
            name=row["name"],
            room=row["room"],
            owner_uid=row["owner_uid"],
            member_uids=members,
            source=row["source"],
            created_at=from_ms(row["created_ms"]),
            last_seen=from_ms(row["last_seen_ms"]) if row["last_seen_ms"] is not None else None,
            offline_notified=bool(row["offline_notified"]),
            controls=json.loads(row["controls_json"]),
        )

    def _get(self, c: sqlite3.Connection, device_id: str) -> DeviceRec | None:
        row = c.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
        return self._rec(c, row) if row else None

    def create_device(self, device_id: str, key_hash: str, claim_hash: str, source: str, now: datetime) -> DeviceRec:
        with self._tx() as c:
            try:
                c.execute(
                    "INSERT INTO devices(id,name,room,source,created_ms,controls_json) VALUES (?,?,?,?,?,?)",
                    (device_id, DEFAULT_NAME, DEFAULT_ROOM, source, to_ms(now), json.dumps(default_controls(now))),
                )
            except sqlite3.IntegrityError as exc:
                raise AlreadyExists(device_id) from exc
            c.execute(
                "INSERT INTO device_secrets(device_id,key_hash,claim_hash) VALUES (?,?,?)",
                (device_id, key_hash, claim_hash),
            )
            rec = self._get(c, device_id)
            assert rec is not None
            return rec

    def get_device(self, device_id: str) -> DeviceRec | None:
        with self._lock:
            return self._get(self._conn, device_id)

    def get_secrets(self, device_id: str) -> DeviceSecrets | None:
        rows = self._q("SELECT key_hash, claim_hash FROM device_secrets WHERE device_id=?", (device_id,))
        return DeviceSecrets(rows[0][0], rows[0][1]) if rows else None

    def list_devices_for(self, uid: str) -> list[DeviceRec]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT d.* FROM devices d JOIN members m ON m.device_id=d.id WHERE m.uid=? "
                "ORDER BY d.created_ms, d.id",
                (uid,),
            ).fetchall()
            return [self._rec(self._conn, r) for r in rows]

    def claim_device(self, device_id: str, uid: str, name: str, room: str) -> DeviceRec:
        with self._tx() as c:
            cur = c.execute(
                "UPDATE devices SET owner_uid=?, name=?, room=? WHERE id=? AND owner_uid IS NULL",
                (uid, name, room, device_id),
            )
            if cur.rowcount == 0:
                if c.execute("SELECT 1 FROM devices WHERE id=?", (device_id,)).fetchone() is None:
                    raise KeyError(device_id)
                raise AlreadyClaimed(device_id)
            c.execute(
                "INSERT OR IGNORE INTO members(device_id,uid,added_ms) VALUES (?,?,strftime('%s','now')*1000)",
                (device_id, uid),
            )
            rec = self._get(c, device_id)
            assert rec is not None
            return rec

    def update_device(self, device_id: str, name: str | None, room: str | None) -> DeviceRec:
        with self._tx() as c:
            if name is not None:
                c.execute("UPDATE devices SET name=? WHERE id=?", (name, device_id))
            if room is not None:
                c.execute("UPDATE devices SET room=? WHERE id=?", (room, device_id))
            rec = self._get(c, device_id)
            if rec is None:
                raise KeyError(device_id)
            return rec

    def release_device(self, device_id: str, now: datetime) -> None:
        with self._tx() as c:
            c.execute("DELETE FROM members WHERE device_id=?", (device_id,))
            c.execute("DELETE FROM readings WHERE device_id=?", (device_id,))
            c.execute("DELETE FROM share_codes WHERE device_id=?", (device_id,))
            c.execute("DELETE FROM events WHERE device_id=?", (device_id,))
            c.execute("DELETE FROM alert_state WHERE device_id=?", (device_id,))
            c.execute(
                "UPDATE devices SET owner_uid=NULL, name=?, room=?, last_seen_ms=NULL, offline_notified=0, "
                "controls_json=?, live_json=NULL, live_ts_ms=NULL WHERE id=?",
                (DEFAULT_NAME, DEFAULT_ROOM, json.dumps(default_controls(now)), device_id),
            )

    def add_member(self, device_id: str, uid: str) -> DeviceRec:
        with self._tx() as c:
            if c.execute("SELECT 1 FROM devices WHERE id=? AND owner_uid IS NOT NULL", (device_id,)).fetchone() is None:
                raise KeyError(device_id)
            c.execute(
                "INSERT OR IGNORE INTO members(device_id,uid,added_ms) VALUES (?,?,?)",
                (device_id, uid, _now_ms()),
            )
            rec = self._get(c, device_id)
            assert rec is not None
            return rec

    def remove_member(self, device_id: str, uid: str) -> DeviceRec:
        with self._tx() as c:
            c.execute("DELETE FROM members WHERE device_id=? AND uid=?", (device_id, uid))
            rec = self._get(c, device_id)
            if rec is None:
                raise KeyError(device_id)
            return rec

    def set_controls(self, device_id: str, controls: dict[str, Any]) -> None:
        with self._tx() as c:
            c.execute("UPDATE devices SET controls_json=? WHERE id=?", (json.dumps(controls), device_id))

    # ------------------------------------------------------------ readings
    def touch_last_seen(self, device_id: str, seen_at: datetime) -> None:
        with self._tx() as c:
            c.execute(
                "UPDATE devices SET last_seen_ms=MAX(COALESCE(last_seen_ms,0), ?), offline_notified=0 WHERE id=?",
                (to_ms(seen_at), device_id),
            )

    def list_device_ids(self, source: str | None = None) -> list[str]:
        if source is None:
            rows = self._q("SELECT id FROM devices ORDER BY id")
        else:
            rows = self._q("SELECT id FROM devices WHERE source=? ORDER BY id", (source,))
        return [r[0] for r in rows]

    def insert_reading(self, device_id: str, reading: dict[str, Any], seen_at: datetime) -> bool:
        seq = reading.get("sequence")
        with self._tx() as c:
            cur = c.execute(
                _INSERT_READING,
                (
                    device_id,
                    to_ms(reading["ts"]),
                    -1 if seq is None else int(seq),
                    *[reading.get(k) for k in _READING_COLS],
                    1 if reading.get("fan") else 0,
                    1 if reading.get("mist") else 0,
                ),
            )
            if cur.rowcount == 0:
                return False
            c.execute(
                "UPDATE devices SET last_seen_ms=MAX(COALESCE(last_seen_ms,0), ?), offline_notified=0 WHERE id=?",
                (to_ms(seen_at), device_id),
            )
            return True

    def recent_readings(self, device_id: str, since: datetime, until: datetime) -> list[dict[str, Any]]:
        rows = self._q(
            "SELECT * FROM readings WHERE device_id=? AND ts_ms>=? AND ts_ms<=? ORDER BY ts_ms, id",
            (device_id, to_ms(since), to_ms(until)),
        )
        return [
            {
                "ts": from_ms(r["ts_ms"]),
                **{k: r[k] for k in _READING_COLS},
                "fan": bool(r["fan"]),
                "mist": bool(r["mist"]),
            }
            for r in rows
        ]

    def history_buckets(self, device_id: str, since: datetime, until: datetime, bucket_s: int) -> list[dict[str, Any]]:
        b = bucket_s * 1000
        rows = self._q(
            "SELECT (ts_ms / ?) * ? AS b, AVG(pm25) pm25, AVG(pm10) pm10, AVG(co2_ppm) co2_ppm, "
            "AVG(temperature_c) temperature_c, AVG(humidity_pct) humidity_pct "
            "FROM readings WHERE device_id=? AND ts_ms>=? AND ts_ms<=? GROUP BY b ORDER BY b",
            (b, b, device_id, to_ms(since), to_ms(until)),
        )
        return [
            {
                "ts": from_ms(r["b"]),
                "pm25": r["pm25"],
                "pm10": r["pm10"],
                "co2_ppm": r["co2_ppm"],
                "temperature_c": r["temperature_c"],
                "humidity_pct": r["humidity_pct"],
            }
            for r in rows
        ]

    def get_live(self, device_id: str) -> dict[str, Any] | None:
        rows = self._q("SELECT live_json FROM devices WHERE id=?", (device_id,))
        if not rows or rows[0][0] is None:
            return None
        live: dict[str, Any] = json.loads(rows[0][0])
        return live

    def set_live_if_newer(self, device_id: str, live: dict[str, Any]) -> bool:
        with self._tx() as c:
            cur = c.execute(
                "UPDATE devices SET live_json=?, live_ts_ms=? WHERE id=? AND (live_ts_ms IS NULL OR live_ts_ms < ?)",
                (json.dumps(live), live["ts_ms"], device_id, live["ts_ms"]),
            )
            return cur.rowcount == 1

    # ------------------------------------------------------------ sharing
    def create_share_code(
        self, code_hash: str, device_id: str, created_by: str, expires_at: datetime, now: datetime, max_active: int
    ) -> None:
        with self._tx() as c:
            c.execute("DELETE FROM share_codes WHERE device_id=? AND expires_ms<=?", (device_id, to_ms(now)))
            c.execute(
                "DELETE FROM share_codes WHERE code_hash IN (SELECT code_hash FROM share_codes WHERE device_id=? "
                "ORDER BY expires_ms DESC, rowid DESC LIMIT -1 OFFSET ?)",
                (device_id, max_active - 1),
            )
            c.execute(
                "INSERT INTO share_codes(code_hash, device_id, created_by, expires_ms) VALUES (?,?,?,?)",
                (code_hash, device_id, created_by, to_ms(expires_at)),
            )

    def consume_share_code(self, code_hash: str, now: datetime) -> str | None:
        with self._tx() as c:
            row = c.execute("SELECT device_id, expires_ms FROM share_codes WHERE code_hash=?", (code_hash,)).fetchone()
            if row is None:
                return None
            c.execute("DELETE FROM share_codes WHERE code_hash=?", (code_hash,))
            if row["expires_ms"] <= to_ms(now):
                return None
            return str(row["device_id"])

    # ------------------------------------------------------------ users / alerts / events
    def get_alert_prefs(self, uid: str) -> dict[str, Any] | None:
        rows = self._q("SELECT alerts_json FROM users WHERE uid=?", (uid,))
        if not rows or rows[0][0] is None:
            return None
        prefs: dict[str, Any] = json.loads(rows[0][0])
        return prefs

    def set_alert_prefs(self, uid: str, prefs: dict[str, Any]) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT INTO users(uid, alerts_json) VALUES (?,?) "
                "ON CONFLICT(uid) DO UPDATE SET alerts_json=excluded.alerts_json",
                (uid, json.dumps(prefs)),
            )

    def get_push_tokens(self, uid: str) -> list[str]:
        rows = self._q("SELECT push_tokens_json FROM users WHERE uid=?", (uid,))
        tokens: list[str] = json.loads(rows[0][0]) if rows else []
        return tokens

    def set_push_tokens(self, uid: str, tokens: list[str]) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT INTO users(uid, push_tokens_json) VALUES (?,?) "
                "ON CONFLICT(uid) DO UPDATE SET push_tokens_json=excluded.push_tokens_json",
                (uid, json.dumps(tokens)),
            )

    def get_alert_state(self, uid: str, device_id: str) -> dict[str, Any]:
        rows = self._q("SELECT state_json FROM alert_state WHERE uid=? AND device_id=?", (uid, device_id))
        state: dict[str, Any] = json.loads(rows[0][0]) if rows else {}
        return state

    def set_alert_state(self, uid: str, device_id: str, state: dict[str, Any]) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT INTO alert_state(uid, device_id, state_json) VALUES (?,?,?) "
                "ON CONFLICT(uid, device_id) DO UPDATE SET state_json=excluded.state_json",
                (uid, device_id, json.dumps(state)),
            )

    def add_event(self, uid: str, event: dict[str, Any]) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT INTO events(id, uid, ts_ms, device_id, type, title, body) VALUES (?,?,?,?,?,?,?)",
                (
                    event["id"],
                    uid,
                    to_ms(event["ts"]),
                    event["device_id"],
                    event["type"],
                    event["title"],
                    event["body"],
                ),
            )

    def list_events(self, uid: str, limit: int) -> list[dict[str, Any]]:
        rows = self._q("SELECT * FROM events WHERE uid=? ORDER BY ts_ms DESC, id DESC LIMIT ?", (uid, limit))
        return [
            {
                "id": r["id"],
                "ts": from_ms(r["ts_ms"]),
                "device_id": r["device_id"],
                "type": r["type"],
                "title": r["title"],
                "body": r["body"],
            }
            for r in rows
        ]

    # ------------------------------------------------------------ jobs
    def find_newly_offline(self, cutoff: datetime) -> list[DeviceRec]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM devices WHERE owner_uid IS NOT NULL AND offline_notified=0 "
                "AND last_seen_ms IS NOT NULL AND last_seen_ms < ?",
                (to_ms(cutoff),),
            ).fetchall()
            return [self._rec(self._conn, r) for r in rows]

    def set_offline_notified(self, device_id: str, value: bool) -> None:
        with self._tx() as c:
            c.execute("UPDATE devices SET offline_notified=? WHERE id=?", (1 if value else 0, device_id))

    def purge_before(self, cutoff: datetime, now: datetime) -> dict[str, int]:
        with self._tx() as c:
            r = c.execute("DELETE FROM readings WHERE ts_ms < ?", (to_ms(cutoff),)).rowcount
            e = c.execute("DELETE FROM events WHERE ts_ms < ?", (to_ms(cutoff),)).rowcount
            s = c.execute("DELETE FROM share_codes WHERE expires_ms <= ?", (to_ms(now),)).rowcount
            return {"readings": r, "events": e, "share_codes": s}


def _now_ms() -> int:
    import time

    return int(time.time() * 1000)
