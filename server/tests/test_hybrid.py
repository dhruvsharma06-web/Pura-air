"""What the hybrid store adds: quota protection and no leaks between owners."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from pura_server.store import hybrid
from pura_server.store.hybrid import HybridStore
from pura_server.store.sqlite import SqliteStore

T0 = datetime(2026, 12, 2, 17, 0, 0, tzinfo=UTC)


class Counting:
    """Counts every call that would cost Firestore quota."""

    def __init__(self, inner: SqliteStore) -> None:
        self.inner, self.calls = inner, {}  # type: ignore[var-annotated]
        self.name = "cloud"

    def __getattr__(self, k: str) -> Any:
        f = getattr(self.inner, k)
        if not callable(f):
            return f

        def wrap(*a: Any, **kw: Any) -> Any:
            self.calls[k] = self.calls.get(k, 0) + 1
            return f(*a, **kw)

        return wrap


class Clock:
    t = 0.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def kit(tmp_path: Path) -> Any:
    cloud, clock = Counting(SqliteStore(str(tmp_path / "c.db"))), Clock()
    s = HybridStore(cloud, SqliteStore(str(tmp_path / "h.db")), clock)  # type: ignore[arg-type]
    s.create_device("PA-1", "k", "c", "device", T0)
    s.claim_device("PA-1", "alice", "Bedroom", "bedroom")
    yield s, cloud, clock
    s.close()


def feed(s: HybridStore, i: int) -> None:
    ts = T0 + timedelta(seconds=5 * i)
    s.get_secrets("PA-1")
    s.get_device("PA-1")
    s.insert_reading("PA-1", {"ts": ts, "pm25": 20.0, "pm10": 30.0, "sequence": i, "fan": True, "mist": False}, ts)
    s.recent_readings("PA-1", ts - timedelta(hours=3), ts)
    s.get_alert_prefs("alice")
    s.set_live_if_newer("PA-1", {"ts_ms": int(ts.timestamp() * 1000), "reading": {}})
    rec = s.get_device("PA-1")
    assert rec is not None
    s.set_controls("PA-1", {**rec.controls, "reason": f"PM2.5 is {i}"})
    s.list_devices_for("alice")


def test_an_hour_of_readings_costs_little_quota(kit: Any) -> None:
    s, cloud, clock = kit
    s.list_devices_for("alice")
    cloud.calls.clear()
    for i in range(720):  # one hour at 5 s
        clock.t += 5
        feed(s, i)
    assert sum(cloud.calls.values()) < 150, cloud.calls
    assert cloud.calls["set_live_if_newer"] <= 61
    assert "insert_reading" not in cloud.calls and "recent_readings" not in cloud.calls
    assert "set_controls" not in cloud.calls  # only the reason text changed


def test_real_control_change_reaches_the_cloud(kit: Any) -> None:
    s, cloud, _ = kit
    rec = s.get_device("PA-1")
    s.set_controls("PA-1", {**rec.controls, "mode": "ECO", "fan": True})
    assert cloud.inner.get_device("PA-1").controls["mode"] == "ECO"


def test_unknown_ids_cannot_burn_quota(kit: Any) -> None:
    s, cloud, _ = kit
    s.list_device_ids()
    cloud.calls.clear()
    for _ in range(200):
        assert s.get_device("NOPE-1") is None and s.get_secrets("NOPE-1") is None
    assert cloud.calls.get("get_device", 0) == 1 and "get_secrets" not in cloud.calls


def test_next_owner_sees_nothing(kit: Any) -> None:
    s, _, _ = kit
    feed(s, 1)
    s.release_device("PA-1", T0)
    assert s.get_live("PA-1") is None and s.recent_readings("PA-1", T0 - timedelta(1), T0 + timedelta(1)) == []
    assert s.list_devices_for("alice") == []
    s.claim_device("PA-1", "bob", "Hall", "living")
    assert s.history_buckets("PA-1", T0 - timedelta(1), T0 + timedelta(1), 60) == []


def test_failed_cloud_release_still_wipes_telemetry(kit: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    s, cloud, _ = kit
    feed(s, 1)

    def boom(*_: Any) -> None:
        raise RuntimeError

    monkeypatch.setattr(cloud.inner, "release_device", boom)
    with pytest.raises(RuntimeError):
        s.release_device("PA-1", T0)
    assert s.recent_readings("PA-1", T0 - timedelta(1), T0 + timedelta(1)) == []


def test_removed_member_loses_access_at_once(kit: Any) -> None:
    s, _, _ = kit
    s.add_member("PA-1", "bob")
    assert len(s.list_devices_for("bob")) == 1
    s.remove_member("PA-1", "bob")
    assert s.list_devices_for("bob") == []


def test_mirror_failure_does_not_lose_the_reading(kit: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    s, cloud, _ = kit

    def boom(*_: Any) -> None:
        raise RuntimeError

    monkeypatch.setattr(cloud.inner, "set_live_if_newer", boom)
    assert s.set_live_if_newer("PA-1", {"ts_ms": 5, "reading": {}}) is True and s.get_live("PA-1") is not None


def test_device_made_by_another_process_appears(kit: Any) -> None:
    s, cloud, clock = kit
    s.list_device_ids()
    cloud.inner.create_device("PA-2", "k", "c", "device", T0)
    assert s.get_device("PA-2") is not None  # found on demand
    cloud.inner.create_device("PA-3", "k", "c", "device", T0)
    clock.t += hybrid.REFRESH_S + 1
    assert "PA-3" in s.list_device_ids()


def test_restart_keeps_history(tmp_path: Path) -> None:
    c, h = str(tmp_path / "c.db"), str(tmp_path / "h.db")
    s = HybridStore(SqliteStore(c), SqliteStore(h))
    s.create_device("PA-1", "k", "c", "device", T0)
    s.claim_device("PA-1", "alice", "B", "bedroom")
    feed(s, 1)
    s.close()
    s2 = HybridStore(SqliteStore(c), SqliteStore(h))
    assert len(s2.recent_readings("PA-1", T0, T0 + timedelta(1))) == 1 and s2.list_devices_for("alice")[0].last_seen
    s2.close()


def test_refresh_failure_keeps_cache_and_backs_off(kit: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    s, cloud, clock = kit
    s.list_device_ids()
    clock.t += hybrid.REFRESH_S + 1
    n = {"c": 0}

    def boom() -> Any:
        n["c"] += 1
        raise RuntimeError("quota")

    monkeypatch.setattr(cloud.inner, "list_device_ids", boom)
    for _ in range(5):
        assert s.get_device("PA-1") is not None and s.get_secrets("PA-1") is not None
    assert n["c"] == 1  # one try, then quiet until the retry deadline
    clock.t += hybrid.RETRY_S + 1
    s.get_device("PA-1")
    assert n["c"] == 2


def test_first_load_failure_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cloud = SqliteStore(str(tmp_path / "c.db"))
    s = HybridStore(cloud, SqliteStore(str(tmp_path / "h.db")))
    monkeypatch.setattr(cloud, "list_device_ids", lambda *_: (_ for _ in ()).throw(RuntimeError("x")))
    with pytest.raises(RuntimeError):
        s.get_device("PA-1")
    s.close()


def test_slow_refresh_does_not_block_or_undo_a_write(kit: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    s, cloud, clock = kit
    s.list_device_ids()
    clock.t += hybrid.REFRESH_S + 1
    real = cloud.inner.list_device_ids
    seen: dict[str, Any] = {}

    def slow(*a: Any) -> Any:
        ids = real(*a)  # snapshot taken before the rename below
        # Mid-refresh: other requests proceed (lock is free) and a write lands.
        assert s._lock.acquire(blocking=False)
        s._lock.release()
        seen["rec"] = s.update_device("PA-1", "Renamed", None)
        return ids

    monkeypatch.setattr(cloud.inner, "list_device_ids", slow)
    s.list_device_ids()
    assert s.get_device("PA-1").name == "Renamed"


def test_release_during_refresh_is_not_resurrected(kit: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    s, cloud, clock = kit
    s.list_device_ids()
    clock.t += hybrid.REFRESH_S + 1
    real = cloud.inner.get_device
    done: dict[str, bool] = {}

    def stale_get(i: str) -> Any:
        rec = real(i)  # still owned by alice
        if not done:
            done["x"] = True
            s.release_device("PA-1", T0)
        return rec

    monkeypatch.setattr(cloud.inner, "get_device", stale_get)
    s.list_device_ids()
    assert s.get_device("PA-1").owner_uid is None and s.list_devices_for("alice") == []


def test_unknown_id_memory_drops_oldest_not_all(kit: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    s, cloud, _ = kit
    monkeypatch.setattr(hybrid, "MISS_MAX", 3)
    s.list_device_ids()
    for i in range(4):
        assert s.get_device(f"X-{i}") is None
    cloud.calls.clear()
    assert s.get_device("X-3") is None and s.get_device("X-2") is None and s.get_device("X-1") is None
    assert "get_device" not in cloud.calls  # recent ones still remembered
    assert s.get_device("X-0") is None and cloud.calls["get_device"] == 1  # oldest was evicted


def test_ping_checks_cloud_but_only_every_30s(kit: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    s, cloud, clock = kit
    cloud.calls.clear()
    for _ in range(10):
        s.ping()
    assert cloud.calls["ping"] == 1
    clock.t += hybrid.PING_S + 1
    monkeypatch.setattr(cloud.inner, "ping", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    with pytest.raises(RuntimeError):
        s.ping()


def test_cloud_last_seen_shown_until_first_local_reading(tmp_path: Path) -> None:
    cloud_db = SqliteStore(str(tmp_path / "c.db"))
    cloud_db.create_device("PA-1", "k", "c", "device", T0)
    cloud_db.claim_device("PA-1", "alice", "B", "bedroom")
    cloud_db.touch_last_seen("PA-1", T0 + timedelta(seconds=30))
    s = HybridStore(cloud_db, SqliteStore(str(tmp_path / "h.db")))
    assert s.get_device("PA-1").last_seen == T0 + timedelta(seconds=30)
    s.touch_last_seen("PA-1", T0 + timedelta(seconds=90))
    assert s.get_device("PA-1").last_seen == T0 + timedelta(seconds=90)
    s.release_device("PA-1", T0 + timedelta(seconds=100))
    assert s.get_device("PA-1").last_seen is None  # the next owner never inherits it
    s.close()
