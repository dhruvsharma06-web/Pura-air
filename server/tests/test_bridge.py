from __future__ import annotations

import copy
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from pura_server.main import create_app
from pura_server.services.bridge_base import NullBridge
from pura_server.services.rtdb_bridge import FirebaseRtdb, RtdbBridge, reading_from_sensors
from pura_server.store.sqlite import SqliteStore
from tests.conftest import T0, Env, make_settings


class FakeRtdb:
    """In-memory Realtime Database: nested dicts addressed by path."""

    def __init__(self) -> None:
        self.tree: dict[str, Any] = {}
        self.writes: list[tuple[str, dict[str, Any]]] = []
        self.fail_get: set[str] = set()
        self.fail_update = False

    def _node(self, path: str, create: bool = False) -> Any:
        cur: Any = self.tree
        for part in path.strip("/").split("/"):
            if not isinstance(cur, dict):
                return None
            if part not in cur:
                if not create:
                    return None
                cur[part] = {}
            cur = cur[part]
        return cur

    def get(self, path: str) -> Any:
        if path in self.fail_get:
            raise OSError("rtdb down")
        return copy.deepcopy(self._node(path))

    def update(self, path: str, values: dict[str, Any]) -> None:
        if self.fail_update:
            raise OSError("rtdb down")
        self.writes.append((path, dict(values)))
        self._node(path, create=True).update(values)

    # device side helpers
    def device_writes_sensors(self, did: str, counter: int, **vals: Any) -> None:
        base = {
            "pm25": 30.0,
            "pm10": 50.0,
            "pm1": 12.0,
            "temperature": 28.4,
            "humidity": 63.0,
            "co2": 720,
            "mq135_raw": 1840,
            "timestamp": 123456 + counter * 5000,
        }
        self._node(f"devices/{did}/sensors", create=True).update({**base, **vals, "counter": counter})


def make(make_env: Any, auth_a: dict[str, str]) -> tuple[Env, RtdbBridge, FakeRtdb, Any]:
    env: Env = make_env()
    svc = env.app.state.svc
    rt = FakeRtdb()
    bridge = RtdbBridge(svc, env.app.state.ingest_service, rt)
    svc.bridge = bridge
    dev = env.provision("PA-RT1")
    assert env.claim(dev, auth_a).status_code == 201
    return env, bridge, rt, dev


def poll(env: Env, bridge: RtdbBridge) -> int:
    env.clock.advance(seconds=5)
    return int(env.client.portal.call(bridge.poll_once))  # type: ignore[union-attr]


def snap(env: Env, auth: dict[str, str], did: str = "PA-RT1") -> dict[str, Any]:
    body: dict[str, Any] = env.client.get(f"/api/v1/devices/{did}", headers=auth).json()
    return body


def test_first_observation_is_baseline_then_counter_change_ingests(make_env: Any, auth_a: dict[str, str]) -> None:
    env, bridge, rt, _ = make(make_env, auth_a)
    assert poll(env, bridge) == 0  # no data yet
    rt.device_writes_sensors("PA-RT1", 100)
    assert poll(env, bridge) == 0  # baseline only: could be stale
    assert snap(env, auth_a)["reading"] is None
    rt.device_writes_sensors("PA-RT1", 101, pm25=41.0)
    assert poll(env, bridge) == 1
    s = snap(env, auth_a)
    r = s["reading"]
    assert r["pm25"] == 41.0 and r["co2_ppm"] == 720 and r["gas_raw"] == 1840 and r["pm1"] == 12.0
    assert r["ts"] == "2026-12-02T17:00:15Z"  # server time, not the device's millis since boot
    assert s["online"] is True and s["aqi"] is not None


def test_same_counter_is_not_new_and_reset_after_reboot_is_accepted(make_env: Any, auth_a: dict[str, str]) -> None:
    env, bridge, rt, _ = make(make_env, auth_a)
    rt.device_writes_sensors("PA-RT1", 500)
    poll(env, bridge)
    rt.device_writes_sensors("PA-RT1", 501)
    assert poll(env, bridge) == 1
    assert poll(env, bridge) == 0  # device silent: counter unchanged, even if status.online says true
    rt.device_writes_sensors("PA-RT1", 501)
    assert poll(env, bridge) == 0
    rt.device_writes_sensors("PA-RT1", 3, pm25=22.0)  # rebooted: counter restarted
    assert poll(env, bridge) == 1
    assert snap(env, auth_a)["reading"]["pm25"] == 22.0
    rows = env.store.recent_readings("PA-RT1", T0 - timedelta(hours=1), T0 + timedelta(hours=1))
    assert len(rows) == 2


def test_not_trusting_status_online(make_env: Any, auth_a: dict[str, str]) -> None:
    env, bridge, rt, _ = make(make_env, auth_a)
    rt.tree.setdefault("devices", {}).setdefault("PA-RT1", {})["status"] = {
        "online": True,
        "lastSeen": 99,
        "firmware": "2.0.0",
    }
    rt.device_writes_sensors("PA-RT1", 1)
    for _ in range(3):
        poll(env, bridge)
    assert snap(env, auth_a)["online"] is False and snap(env, auth_a)["last_seen"] is None


def test_warm_up_zero_pm_and_co2_zero(make_env: Any, auth_a: dict[str, str]) -> None:
    env, bridge, rt, _ = make(make_env, auth_a)
    rt.device_writes_sensors("PA-RT1", 1)
    poll(env, bridge)
    rt.device_writes_sensors("PA-RT1", 2, pm1=0, pm25=0, pm10=0, co2=0)
    assert poll(env, bridge) == 1  # processed as warm-up: alive, nothing stored
    s = snap(env, auth_a)
    assert s["online"] is True and s["reading"] is None
    rt.device_writes_sensors("PA-RT1", 3, co2=0)
    poll(env, bridge)
    assert snap(env, auth_a)["reading"]["co2_ppm"] is None


def test_bad_optional_fields_dropped_bad_pm_rejected(make_env: Any, auth_a: dict[str, str]) -> None:
    env, bridge, rt, _ = make(make_env, auth_a)
    rt.device_writes_sensors("PA-RT1", 1)
    poll(env, bridge)
    rt.device_writes_sensors("PA-RT1", 2, temperature=999, humidity="n/a")
    assert poll(env, bridge) == 1
    r = snap(env, auth_a)["reading"]
    assert r["temperature_c"] is None and r["humidity_pct"] is None and r["pm25"] == 30.0
    rt.device_writes_sensors("PA-RT1", 3, pm25=-5)
    assert poll(env, bridge) == 0
    assert reading_from_sensors({"pm25": "x", "pm10": 1}) is None
    assert reading_from_sensors({"pm25": 5, "pm10": 7, "counter": True}) is not None


def test_mode_mapping_pushed_to_device(make_env: Any, auth_a: dict[str, str]) -> None:
    env, bridge, rt, dev = make(make_env, auth_a)
    url = f"/api/v1/devices/{dev.id}/controls"
    put = lambda body: env.client.put(url, json=body, headers=auth_a)  # noqa: E731
    node = lambda: rt.tree["devices"]["PA-RT1"]  # noqa: E731

    put({"mode": "ECO"})
    assert node()["state"]["mode"] == "ECO" and "forecast" not in node() and "controls" not in node()
    put({"mode": "POWER"})
    assert node()["state"]["mode"] == "POWER"
    put({"mode": "MANUAL", "fan": True, "mist": False})
    assert node()["state"]["mode"] == "SMART"  # MANUAL is SMART + user's relays
    fc = node()["forecast"]
    assert fc["fan"] is True and fc["mist"] is False and isinstance(fc["calculated_at"], int)
    put({"mode": "MANUAL", "fan": False, "mist": True})
    assert node()["forecast"]["fan"] is False and node()["forecast"]["mist"] is True
    put({"mode": "SMART"})
    assert node()["state"]["mode"] == "SMART"


def test_smart_forecast_node_carries_engine_decision(make_env: Any, auth_a: dict[str, str]) -> None:
    env, bridge, rt, _ = make(make_env, auth_a)
    for c in range(1, 6):
        rt.device_writes_sensors("PA-RT1", c, pm25=80.0 + c, pm10=90.0)
        poll(env, bridge)
    fc = rt.tree["devices"]["PA-RT1"]["forecast"]
    assert fc["fan"] is True and fc["aqi_10min"] >= 100 and fc["aqi_30min"] >= 100
    assert rt.tree["devices"]["PA-RT1"]["state"]["mode"] == "SMART"
    assert snap(env, auth_a)["controls"]["updated_by"] == "auto"


def test_device_screen_mode_change_wins_once(make_env: Any, auth_a: dict[str, str]) -> None:
    env, bridge, rt, dev = make(make_env, auth_a)
    state = rt._node("devices/PA-RT1/state", create=True)
    env.client.put(
        f"/api/v1/devices/{dev.id}/controls", json={"mode": "MANUAL", "fan": False, "mist": False}, headers=auth_a
    )
    assert state["mode"] == "SMART"
    state["mode"] = "POWER"  # pressed on the device's screen
    poll(env, bridge)
    c = snap(env, auth_a)["controls"]
    assert (c["mode"], c["fan"], c["mist"], c["updated_by"]) == ("POWER", True, True, "device")
    writes_before = len(rt.writes)
    poll(env, bridge)  # nothing new to apply, and the device's choice is not written back over
    assert snap(env, auth_a)["controls"]["updated_at"] == c["updated_at"] and len(rt.writes) == writes_before
    assert state["mode"] == "POWER"
    # the device goes back to SMART while the app had MANUAL stored: the user's relays stay
    env.client.put(
        f"/api/v1/devices/{dev.id}/controls", json={"mode": "MANUAL", "fan": True, "mist": False}, headers=auth_a
    )
    assert state["mode"] == "SMART"
    state["mode"] = "ECO"
    poll(env, bridge)
    state["mode"] = "SMART"
    poll(env, bridge)
    c = snap(env, auth_a)["controls"]
    assert c["mode"] == "SMART" and c["updated_by"] == "device"
    state["mode"] = "BOGUS"
    poll(env, bridge)
    assert snap(env, auth_a)["controls"]["mode"] == "SMART"


def test_server_start_keeps_manual_when_device_is_already_smart(make_env: Any, auth_a: dict[str, str]) -> None:
    env, bridge, rt, dev = make(make_env, auth_a)
    env.client.put(
        f"/api/v1/devices/{dev.id}/controls", json={"mode": "MANUAL", "fan": True, "mist": False}, headers=auth_a
    )
    bridge._mode_written.clear()  # type: ignore[union-attr]  # as after a server restart
    poll(env, bridge)
    assert snap(env, auth_a)["controls"]["mode"] == "MANUAL"


def test_rtdb_failures_are_isolated(make_env: Any, auth_a: dict[str, str]) -> None:
    env, bridge, rt, dev = make(make_env, auth_a)
    other = env.provision("PA-RT2")
    env.claim(other, auth_a, name="Study", room="office")
    rt.device_writes_sensors("PA-RT1", 1)
    rt.device_writes_sensors("PA-RT2", 1)
    poll(env, bridge)
    rt.device_writes_sensors("PA-RT1", 2)
    rt.device_writes_sensors("PA-RT2", 2)
    rt.fail_get.add("devices/PA-RT1")
    assert poll(env, bridge) == 1  # RT1 failed, RT2 still ingested
    rt.fail_get.clear()
    rt.fail_update = True
    r = env.client.put(f"/api/v1/devices/{dev.id}/controls", json={"mode": "ECO"}, headers=auth_a)
    assert r.status_code == 200 and snap(env, auth_a)["controls"]["mode"] == "ECO"  # push failure never fails the API


def test_simulator_devices_not_polled(make_env: Any, auth_a: dict[str, str]) -> None:
    env, bridge, rt, _ = make(make_env, auth_a)
    env.provision("PA-SIM1", source="simulator")
    rt.device_writes_sensors("PA-SIM1", 1)
    poll(env, bridge)
    rt.device_writes_sensors("PA-SIM1", 2)
    assert poll(env, bridge) == 0


def test_bridge_loop_starts_with_app_and_null_in_local_mode(tmp_path: Any, make_env: Any) -> None:
    env: Env = make_env()
    assert isinstance(env.app.state.svc.bridge, NullBridge)
    assert env.client.portal.call(env.app.state.svc.bridge.poll_once) == 0  # type: ignore[union-attr]
    s = make_settings(tmp_path)
    store = SqliteStore(s.sqlite_path)
    called: list[int] = []

    class Counting:
        async def push(self, device_id: str) -> None:
            return None

        async def poll_once(self) -> int:
            called.append(1)
            return 0

    app = create_app(s, store=store, bridge=Counting(), start_background=True)
    with TestClient(app) as c:
        assert c.get("/health").status_code == 200
        import time

        time.sleep(0.2)
    assert called


def test_firebase_rtdb_wrapper(monkeypatch: pytest.MonkeyPatch) -> None:
    from firebase_admin import db

    calls: list[tuple[str, str, Any]] = []

    class Ref:
        def __init__(self, path: str) -> None:
            self.path = path

        def get(self) -> Any:
            calls.append(("get", self.path, None))
            return {"a": 1}

        def update(self, v: dict[str, Any]) -> None:
            calls.append(("update", self.path, v))

    monkeypatch.setattr(db, "reference", lambda path: Ref(path))
    rt = FirebaseRtdb()
    assert rt.get("devices/x") == {"a": 1}
    rt.update("devices/x/controls", {"mode": "ECO"})
    assert calls == [("get", "devices/x", None), ("update", "devices/x/controls", {"mode": "ECO"})]


def test_sqlite_mode_with_database_url_runs_the_bridge(tmp_path: Any, make_env: Any, monkeypatch: Any) -> None:
    import pura_server.main as main_mod

    inits: list[str | None] = []
    monkeypatch.setattr(main_mod, "init_firebase", lambda s: inits.append(s.firebase_database_url))
    s = make_settings(tmp_path).model_copy(update={"firebase_database_url": "https://example-rtdb.test"})
    env: Env = make_env(settings=s)
    assert isinstance(env.app.state.svc.bridge, RtdbBridge)
    assert inits == ["https://example-rtdb.test"]


def test_device_reported_relays_reach_the_snapshot(make_env: Any, auth_a: dict[str, str]) -> None:
    env, bridge, rt, dev = make(make_env, auth_a)
    snap_of = lambda: env.client.get(f"/api/v1/devices/{dev.id}", headers=auth_a).json()  # noqa: E731
    state = rt._node("devices/PA-RT1/state", create=True)
    state.update({"fan": True, "mist": False, "mode": "SMART", "current_mode": "PURIFICATION"})
    rt.device_writes_sensors("PA-RT1", 1)
    poll(env, bridge)
    assert snap_of()["reported"] is None  # baseline poll: device not yet proven alive
    rt.device_writes_sensors("PA-RT1", 2)
    poll(env, bridge)
    rep = snap_of()["reported"]
    assert rep["fan"] is True and rep["mist"] is False and rep["mode"] == "SMART" and rep["at"].endswith("Z")
    state.update({"fan": False, "mist": True, "mode": "WEIRD"})
    rt.device_writes_sensors("PA-RT1", 3)
    poll(env, bridge)
    rep = snap_of()["reported"]
    assert rep["fan"] is False and rep["mist"] is True and rep["mode"] is None
    state.update({"fan": "yes"})  # junk from the device is ignored, last good value kept
    rt.device_writes_sensors("PA-RT1", 4)
    poll(env, bridge)
    assert snap_of()["reported"]["mist"] is True and snap_of()["reported"]["fan"] is False


def test_mode_goes_to_state_mode_and_relays_come_first(make_env: Any, auth_a: dict[str, str]) -> None:
    env, bridge, rt, dev = make(make_env, auth_a)
    env.client.put(f"/api/v1/devices/{dev.id}/controls", json={"mode": "ECO"}, headers=auth_a)
    rt.writes.clear()
    r = env.client.put(
        f"/api/v1/devices/{dev.id}/controls", json={"mode": "MANUAL", "fan": False, "mist": False}, headers=auth_a
    )
    assert r.status_code == 200
    paths = [p for p, _ in rt.writes]
    assert paths.index("devices/PA-RT1/forecast") < paths.index("devices/PA-RT1/state")  # relays set before mode
    assert ("devices/PA-RT1/state", {"mode": "SMART"}) in rt.writes  # only the mode is touched in state
    fc = rt.tree["devices"]["PA-RT1"]["forecast"]
    assert fc["fan"] is False and fc["mist"] is False and fc["v"] == "p3a-1"


def test_a_poll_that_overlaps_our_write_does_not_undo_it(make_env: Any, auth_a: dict[str, str]) -> None:
    env, bridge, rt, dev = make(make_env, auth_a)
    env.client.put(f"/api/v1/devices/{dev.id}/controls", json={"mode": "ECO"}, headers=auth_a)
    bridge._mode_gen["PA-RT1"] = bridge._mode_gen.get("PA-RT1", 0)  # type: ignore[union-attr]
    stale = {"state": {"mode": "POWER"}}
    real_get = rt.get

    def get_then_write(path: str) -> Any:  # the read returns old data, then our write lands
        bridge._bump("PA-RT1")  # type: ignore[union-attr]
        return stale if path == "devices/PA-RT1" else real_get(path)

    rt.get = get_then_write  # type: ignore[method-assign]
    poll(env, bridge)
    rt.get = real_get  # type: ignore[method-assign]
    assert snap(env, auth_a)["controls"]["mode"] == "ECO"


def test_another_app_changing_the_mode_is_followed_not_fought(make_env: Any, auth_a: dict[str, str]) -> None:
    env, bridge, rt, dev = make(make_env, auth_a)
    snap_of = lambda: env.client.get(f"/api/v1/devices/{dev.id}", headers=auth_a).json()  # noqa: E731
    env.client.put(f"/api/v1/devices/{dev.id}/controls", json={"mode": "ECO"}, headers=auth_a)
    poll(env, bridge)  # our own write is not mistaken for someone else's
    assert snap_of()["controls"]["mode"] == "ECO"
    rt.tree["devices"]["PA-RT1"]["state"]["mode"] = "POWER"
    writes = len(rt.writes)
    poll(env, bridge)
    assert snap_of()["controls"]["mode"] == "POWER"
    poll(env, bridge)
    assert rt.tree["devices"]["PA-RT1"]["state"]["mode"] == "POWER"  # not overwritten back to ECO
    assert not [w for w in rt.writes[writes:] if w[0].endswith("/state")]


def test_close_leaves_relays_off(make_env: Any, auth_a: dict[str, str]) -> None:
    env, bridge, rt, dev = make(make_env, auth_a)
    env.client.put(
        f"/api/v1/devices/{dev.id}/controls", json={"mode": "MANUAL", "fan": True, "mist": True}, headers=auth_a
    )
    assert rt.tree["devices"]["PA-RT1"]["forecast"]["mist"] is True
    env.client.portal.call(bridge.close)  # type: ignore[union-attr]
    fc = rt.tree["devices"]["PA-RT1"]["forecast"]
    assert fc["fan"] is False and fc["mist"] is False
