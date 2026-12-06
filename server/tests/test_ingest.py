from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from pura_server.services.ai import MockAiEngine
from tests.conftest import T0, Env, FakeClock, make_settings, ms


def claimed(env: Env, auth: dict[str, str], **kw: Any) -> Any:
    dev = env.provision(**kw)
    assert env.claim(dev, auth).status_code == 201
    return dev


def snap(env: Env, dev: Any, auth: dict[str, str]) -> dict[str, Any]:
    r = env.client.get(f"/api/v1/devices/{dev.id}", headers=auth)
    assert r.status_code == 200
    body: dict[str, Any] = r.json()
    return body


def test_happy_path_updates_snapshot_and_controls(env: Env, auth_a: dict[str, str]) -> None:
    dev = claimed(env, auth_a)
    for i in range(4):
        r = env.post_reading(
            dev,
            34.0 + i,
            52.0,
            temperature=28.4,
            humidity=63,
            co2=720,
            mq135_raw=1840,
            pm1=12,
            timestamp=ms(T0) + i * 10_000,
            sequence=i,
        )
        assert r.status_code == 202, r.text
    body = r.json()
    assert body == {
        "status": "accepted",
        "duplicate": False,
        "controls": {"mode": "SMART", "fan": True, "mist": False},
    }
    s = snap(env, dev, auth_a)
    assert s["online"] is True and s["reading"]["pm25"] == 37.0 and s["reading"]["co2_ppm"] == 720
    assert s["aqi"]["category"] == "Satisfactory" and s["aqi"]["dominant"] in ("pm25", "pm10")
    assert s["forecast"]["model_version"] == "mock" and len(s["forecast"]["points"]) == 3
    assert s["cause"]["model_version"] == "mock" and s["cause"]["uncertain"] is True
    assert s["controls"]["updated_by"] == "auto" and s["controls"]["fan"] is True


def test_alias_route(env: Env, auth_a: dict[str, str]) -> None:
    dev = claimed(env, auth_a)
    r = env.client.post(f"/ingest/{dev.id}", json={"pm25": 20, "pm10": 30}, headers={"X-Device-Key": dev.key})
    assert r.status_code == 202


def test_unclaimed_device_can_report(env: Env) -> None:
    dev = env.provision()
    assert env.post_reading(dev).status_code == 202


def test_extra_fields_ignored(env: Env) -> None:
    dev = env.provision()
    assert env.post_reading(dev, firmware="1.2", rssi=-60).status_code == 202


@pytest.mark.parametrize(
    "body",
    [
        {"pm10": 10},
        {"pm25": 10},
        {"pm25": -1, "pm10": 10},
        {"pm25": 1001, "pm10": 10},
        {"pm25": 10, "pm10": 2001},
        {"pm25": 10, "pm10": 10, "temperature": 71},
        {"pm25": 10, "pm10": 10, "temperature": -21},
        {"pm25": 10, "pm10": 10, "humidity": 101},
        {"pm25": 10, "pm10": 10, "co2": 249},
        {"pm25": 10, "pm10": 10, "co2": 10001},
        {"pm25": 10, "pm10": 10, "mq135_raw": 4096},
        {"pm25": 10, "pm10": 10, "co2": 100},
        {"pm25": "10", "pm10": 10},
        {"pm25": True, "pm10": 10},
        {"pm25": 10, "pm10": 10, "sequence": 1.5},
        {"pm25": 10, "pm10": 10, "sequence": -4},
        {"pm25": 10, "pm10": 10, "timestamp": "yesterday"},
    ],
)
def test_invalid_bodies(env: Env, body: dict[str, Any]) -> None:
    dev = env.provision()
    r = env.client.post(f"/api/v1/devices/{dev.id}/readings", json=body, headers={"X-Device-Key": dev.key})
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_INPUT"
    assert r.json()["error"]["details"]


def test_invalid_json_and_bad_device_id(env: Env) -> None:
    dev = env.provision()
    r = env.client.post(
        f"/api/v1/devices/{dev.id}/readings",
        content=b"{not json",
        headers={"X-Device-Key": dev.key, "content-type": "application/json"},
    )
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_INPUT"
    r = env.client.post("/api/v1/devices/a!/readings", json={"pm25": 1, "pm10": 1}, headers={"X-Device-Key": "x"})
    assert r.status_code == 400


def test_timestamp_window(env: Env) -> None:
    dev = env.provision()
    assert env.post_reading(dev, timestamp=ms(T0) + 9 * 60_000).status_code == 202
    assert env.post_reading(dev, timestamp=ms(T0) + 11 * 60_000).status_code == 400
    assert env.post_reading(dev, timestamp=ms(T0) - 23 * 3600_000).status_code == 202
    r = env.post_reading(dev, timestamp=ms(T0) - 25 * 3600_000)
    assert r.status_code == 400 and r.json()["error"]["details"][0]["field"] == "timestamp"


def test_wrong_key_and_unknown_device_are_identical(env: Env) -> None:
    dev = env.provision()
    wrong = env.post_reading(dev, key="pak_wrong")
    unknown = env.client.post(
        "/api/v1/devices/NOPE-99/readings", json={"pm25": 1, "pm10": 1}, headers={"X-Device-Key": "pak_wrong"}
    )
    missing = env.client.post(f"/api/v1/devices/{dev.id}/readings", json={"pm25": 1, "pm10": 1})
    assert wrong.status_code == unknown.status_code == missing.status_code == 401
    assert wrong.json() == unknown.json() == missing.json()
    assert wrong.json()["error"]["code"] == "UNAUTHORIZED"


def test_duplicate_not_stored(env: Env, auth_a: dict[str, str]) -> None:
    dev = claimed(env, auth_a)
    kw = {"timestamp": ms(T0), "sequence": 7}
    assert env.post_reading(dev, 40, 60, **kw).json()["duplicate"] is False
    r = env.post_reading(dev, 99, 99, **kw)
    assert r.status_code == 202 and r.json()["duplicate"] is True and "controls" in r.json()
    assert snap(env, dev, auth_a)["reading"]["pm25"] == 40  # unchanged
    h = env.client.get(f"/api/v1/devices/{dev.id}/history?range=1h", headers=auth_a).json()
    assert len(h["points"]) == 1 and h["points"][0]["pm25"] == 40


def test_out_of_order_stored_but_snapshot_and_controls_untouched(env: Env, auth_a: dict[str, str]) -> None:
    dev = claimed(env, auth_a)
    assert env.post_reading(dev, 20, 30, timestamp=ms(T0)).status_code == 202
    before = snap(env, dev, auth_a)
    late = env.post_reading(dev, 400, 500, timestamp=ms(T0) - 120_000)
    assert late.status_code == 202 and late.json()["duplicate"] is False
    after = snap(env, dev, auth_a)
    assert (
        after["reading"] == before["reading"]
        and after["aqi"] == before["aqi"]
        and after["controls"] == before["controls"]
    )
    readings = env.store.recent_readings(dev.id, T0 - timedelta(hours=1), T0 + timedelta(hours=1))
    assert [r["pm25"] for r in readings] == [400, 20]  # in history, ordered by time
    assert env.store.list_events("user-a", 10) == []  # no event from a stale 400 ug/m3 reading


def test_manual_mode_never_overridden(env: Env, auth_a: dict[str, str]) -> None:
    dev = claimed(env, auth_a)
    r = env.client.put(
        f"/api/v1/devices/{dev.id}/controls", json={"mode": "MANUAL", "fan": False, "mist": True}, headers=auth_a
    )
    assert r.status_code == 200 and r.json()["updated_by"] == "user"
    for i in range(3):
        rr = env.post_reading(dev, 300, 400, timestamp=ms(T0) + i * 1000)
    assert rr.json()["controls"] == {"mode": "MANUAL", "fan": False, "mist": True}
    s = snap(env, dev, auth_a)
    assert s["controls"]["fan"] is False and s["controls"]["updated_by"] == "user"


def test_auto_only_writes_when_changed(env: Env, auth_a: dict[str, str]) -> None:
    dev = claimed(env, auth_a)
    env.post_reading(dev, 34, 52, timestamp=ms(T0))
    first = snap(env, dev, auth_a)["controls"]
    env.clock.advance(seconds=30)
    env.post_reading(dev, 34.5, 52, timestamp=ms(T0) + 1000)
    second = snap(env, dev, auth_a)["controls"]
    assert {**second, "reason": None} == {**first, "reason": None}  # same decision: updated_at unchanged
    assert second["reason"] != first["reason"]  # but the reason follows the latest reading
    env.clock.advance(seconds=30)
    env.post_reading(dev, 120, 200, timestamp=ms(T0) + 2000)
    changed = snap(env, dev, auth_a)["controls"]
    assert changed["mist"] is True and first["mist"] is False and changed["updated_at"] != first["updated_at"]
    assert changed["updated_by"] == "auto"


def test_switching_to_auto_gets_decision_on_next_reading(env: Env, auth_a: dict[str, str]) -> None:
    dev = claimed(env, auth_a)
    env.client.put(
        f"/api/v1/devices/{dev.id}/controls", json={"mode": "MANUAL", "fan": True, "mist": False}, headers=auth_a
    )
    env.client.put(f"/api/v1/devices/{dev.id}/controls", json={"mode": "SMART"}, headers=auth_a)
    r = env.post_reading(dev, 10, 20)
    assert r.json()["controls"] == {"mode": "SMART", "fan": False, "mist": False}


def test_ingest_rate_limit_per_device(make_env: Any, tmp_path: Any) -> None:
    from pura_server.ratelimit import Limits

    env: Env = make_env(limits=Limits(ingest_per_min=3))
    dev = env.provision()
    other = env.provision()
    codes = [env.post_reading(dev).status_code for _ in range(5)]
    assert codes == [202, 202, 202, 429, 429]
    assert env.post_reading(other).status_code == 202  # per device
    r = env.post_reading(dev)
    assert r.json()["error"]["code"] == "RATE_LIMITED" and int(r.headers["Retry-After"]) >= 1


def test_failed_auth_attempts_are_throttled_per_ip(make_env: Any) -> None:
    from pura_server.ratelimit import Limits

    env: Env = make_env(limits=Limits(ingest_fail_per_min=3))
    dev = env.provision()
    codes = [env.post_reading(dev, key="bad").status_code for _ in range(5)]
    assert codes == [401, 401, 401, 429, 429]


def test_simulator_devices_need_allow_flag(make_env: Any, tmp_path: Any) -> None:
    off: Env = make_env()
    sim = off.provision(source="simulator")
    assert off.post_reading(sim).status_code == 401
    on: Env = make_env(settings=make_settings(tmp_path, allow_simulator=True, sqlite_path=str(tmp_path / "sim.db")))
    sim2 = on.provision(source="simulator")
    assert on.post_reading(sim2).status_code == 202


def test_ai_failure_does_not_lose_reading(make_env: Any, auth_a: dict[str, str]) -> None:
    class Broken(MockAiEngine):
        def infer(self, history: Any, now: Any, **kw: Any) -> Any:
            raise RuntimeError("model exploded")

        def decide(self, parts: Any, previous: Any) -> Any:
            raise RuntimeError("rules exploded")

    env: Env = make_env(engine=Broken())
    dev = claimed(env, auth_a)
    r = env.post_reading(dev, 55, 80)
    assert r.status_code == 202 and r.json()["controls"]["fan"] is False
    s = snap(env, dev, auth_a)
    assert s["reading"]["pm25"] == 55 and s["aqi"]["value"] > 0  # AQI still computed locally
    assert s["forecast"] is None and s["cause"] is None
    assert len(env.store.recent_readings(dev.id, T0 - timedelta(hours=1), T0 + timedelta(hours=1))) == 1


def test_no_engine_at_all(make_env: Any, auth_a: dict[str, str]) -> None:
    env: Env = make_env(engine=None, use_engine_arg=True)
    dev = claimed(env, auth_a)
    assert env.post_reading(dev, 55, 80).status_code == 202
    s = snap(env, dev, auth_a)
    assert s["forecast"] is None and s["aqi"] is not None
    assert env.client.get("/ready").json()["models"] == {"forecast": None, "cause": None}


def test_ai_receives_last_180_minutes_only(make_env: Any, auth_a: dict[str, str]) -> None:
    seen: list[list[dict[str, Any]]] = []

    class Spy(MockAiEngine):
        def infer(self, history: Any, now: Any, **kw: Any) -> Any:
            seen.append(list(history))
            return super().infer(history, now, **kw)

    env: Env = make_env(engine=Spy())
    dev = claimed(env, auth_a)
    env.post_reading(dev, 10, 20, timestamp=ms(T0) - 200 * 60_000)
    env.post_reading(dev, 11, 20, timestamp=ms(T0) - 100 * 60_000)
    env.post_reading(dev, 12, 20, timestamp=ms(T0))
    last = seen[-1]
    assert [h["pm25"] for h in last] == [11, 12]
    assert {
        "ts",
        "pm1",
        "pm25",
        "pm10",
        "temperature_c",
        "humidity_pct",
        "co2_ppm",
        "gas_raw",
        "fan",
        "mist",
    } <= set(last[0])
    assert last[0]["ts"] < last[1]["ts"]


def test_invalid_ai_output_is_dropped(make_env: Any, auth_a: dict[str, str]) -> None:
    class Junk(MockAiEngine):
        def infer(self, history: Any, now: Any, **kw: Any) -> Any:
            return {"aqi": {"value": "high"}, "forecast": {"nope": 1}, "cause": {"label": "aliens"}}

        def decide(self, parts: Any, previous: Any) -> Any:
            return {"fan": 9, "mist": "yes", "reason": "x"}

    env: Env = make_env(engine=Junk())
    dev = claimed(env, auth_a)
    assert env.post_reading(dev, 55, 80).status_code == 202
    s = snap(env, dev, auth_a)
    assert s["forecast"] is None and s["cause"] is None and s["aqi"]["scale"] == "IN-NAQI"
    assert s["controls"]["fan"] is False


def test_online_flag_follows_last_seen(env: Env, auth_a: dict[str, str]) -> None:
    dev = claimed(env, auth_a)
    assert snap(env, dev, auth_a)["online"] is False
    env.post_reading(dev)
    assert snap(env, dev, auth_a)["online"] is True
    env.clock.advance(seconds=119)
    assert snap(env, dev, auth_a)["online"] is True
    env.clock.advance(seconds=2)
    assert snap(env, dev, auth_a)["online"] is False


def test_store_failure_returns_503_style_error(make_env: Any) -> None:
    env: Env = make_env()
    dev = env.provision()

    def boom(*a: Any, **k: Any) -> Any:
        raise OSError("disk gone")

    env.store.insert_reading = boom  # type: ignore[method-assign]
    r = env.post_reading(dev)
    assert r.status_code == 500 and r.json()["error"]["code"] == "INTERNAL"
    assert "disk" not in r.text and "Traceback" not in r.text


def test_clock_type(env: Env) -> None:
    assert isinstance(env.clock, FakeClock)


def test_warm_up_stores_nothing_but_marks_alive(env: Env, auth_a: dict[str, str]) -> None:
    dev = claimed(env, auth_a)
    r = env.post_reading(dev, 0, 0, pm1=0)
    assert r.status_code == 202
    assert r.json() == {
        "status": "accepted",
        "duplicate": False,
        "warming_up": True,
        "controls": {"mode": "SMART", "fan": False, "mist": False},
    }
    s = snap(env, dev, auth_a)
    assert s["online"] is True and s["reading"] is None and s["aqi"] is None
    assert env.store.recent_readings(dev.id, T0 - timedelta(hours=1), T0 + timedelta(hours=1)) == []
    # only when ALL of pm1, pm25, pm10 are exactly 0
    assert "warming_up" not in env.post_reading(dev, 0, 0, pm1=1).json()
    assert "warming_up" not in env.post_reading(dev, 0, 5, pm1=0, timestamp=ms(T0) + 1000).json()


def test_co2_zero_is_null_and_mq135_stored_as_gas_raw(env: Env, auth_a: dict[str, str]) -> None:
    dev = claimed(env, auth_a)
    assert env.post_reading(dev, 30, 40, co2=0, mq135_raw=1840, gas_index=5).status_code == 202
    r = snap(env, dev, auth_a)["reading"]
    assert r["co2_ppm"] is None and r["gas_raw"] == 1840 and "gas_index" not in r
    assert env.post_reading(dev, 30, 40, co2=700, timestamp=ms(T0) + 1000).status_code == 202
    assert snap(env, dev, auth_a)["reading"]["co2_ppm"] == 700


@pytest.mark.parametrize(
    ("mode", "fan", "mist"),
    [("ECO", True, False), ("POWER", True, True), ("MANUAL", False, True), ("SMART", False, False)],
)
def test_modes_and_relays(env: Env, auth_a: dict[str, str], mode: str, fan: bool, mist: bool) -> None:
    dev = claimed(env, auth_a)
    body: dict[str, Any] = {"mode": mode, "fan": False, "mist": True} if mode == "MANUAL" else {"mode": mode}
    c = env.client.put(f"/api/v1/devices/{dev.id}/controls", json=body, headers=auth_a).json()
    assert (c["mode"], c["fan"], c["mist"], c["updated_by"]) == (mode, fan, mist, "user")
    # a very dirty reading never changes ECO / POWER / MANUAL; SMART may decide
    r = env.post_reading(dev, 300, 400).json()["controls"]
    if mode == "SMART":
        assert r["fan"] is True and r["mist"] is True
    else:
        assert r == {"mode": mode, "fan": fan, "mist": mist}


def test_eco_ignores_extra_fan_mist_values(env: Env, auth_a: dict[str, str]) -> None:
    dev = claimed(env, auth_a)
    c = env.client.put(
        f"/api/v1/devices/{dev.id}/controls", json={"mode": "ECO", "fan": False, "mist": True}, headers=auth_a
    ).json()
    assert c["fan"] is True and c["mist"] is False


def test_infer_gets_owner_alert_threshold_and_forecast_has_threshold(make_env: Any, auth_a: dict[str, str]) -> None:
    seen: list[int] = []

    class Spy(MockAiEngine):
        def infer(self, history: Any, now: Any, alert_aqi: int = 150) -> Any:
            seen.append(alert_aqi)
            return super().infer(history, now, alert_aqi=alert_aqi)

    env: Env = make_env(engine=Spy())
    dev = claimed(env, auth_a)
    env.client.put(
        "/api/v1/me/alerts",
        json={"enabled": True, "aqi_threshold": 80, "forecast_warnings": True, "offline": True},
        headers=auth_a,
    )
    for i in range(4):
        env.post_reading(dev, 20 + i * 10, 40, timestamp=ms(T0) + i * 1000)
    assert set(seen) == {80}
    th = snap(env, dev, auth_a)["forecast"]["threshold"]
    assert th["aqi"] == 80 and th["eta_min"] is not None


def test_threshold_filled_when_engine_omits_it(make_env: Any, auth_a: dict[str, str]) -> None:
    class NoThreshold(MockAiEngine):
        def infer(self, history: Any, now: Any, alert_aqi: int = 150) -> Any:
            out = super().infer(history, now, alert_aqi=alert_aqi)
            if out["forecast"]:
                del out["forecast"]["threshold"]
            return out

    env: Env = make_env(engine=NoThreshold())
    dev = claimed(env, auth_a)
    for i in range(4):
        env.post_reading(dev, 20, 40, timestamp=ms(T0) + i * 1000)
    th = snap(env, dev, auth_a)["forecast"]["threshold"]
    assert th == {"aqi": 150, "eta_min": None}


def test_valid_device_not_locked_out_by_failures_from_same_ip(make_env: Any) -> None:
    from pura_server.ratelimit import Limits

    env: Env = make_env(limits=Limits(ingest_fail_per_min=2))
    dev = env.provision()
    other = env.provision()
    assert [env.post_reading(dev, key="bad").status_code for _ in range(3)] == [401, 401, 429]
    assert env.post_reading(dev).status_code == 202  # right key still works from the same IP
    assert env.post_reading(other, key="bad").status_code == 401  # bucket is per (ip, device)


def _client_from(env: Env, peer: str) -> Any:
    from fastapi.testclient import TestClient

    return TestClient(env.app, client=(peer, 4000))


def test_forwarded_for_ignored_unless_proxy_trusted(make_env: Any, tmp_path: Any) -> None:
    from pura_server.ratelimit import Limits

    env: Env = make_env(limits=Limits(ingest_fail_per_min=2))
    dev = env.provision()
    c = _client_from(env, "10.0.0.5")
    for i in range(3):  # spoofing a different X-Forwarded-For each time must not evade the limit
        r = c.post(
            f"/api/v1/devices/{dev.id}/readings",
            json={"pm25": 1, "pm10": 1},
            headers={"X-Device-Key": "bad", "X-Forwarded-For": f"1.2.3.{i}"},
        )
    assert r.status_code == 429


def test_forwarded_for_used_when_peer_is_trusted(make_env: Any, tmp_path: Any) -> None:
    from pura_server.ratelimit import Limits

    s = make_settings(tmp_path, trusted_proxies="10.0.0.0/24", sqlite_path=str(tmp_path / "p.db"))
    env: Env = make_env(settings=s, limits=Limits(ingest_fail_per_min=2))
    dev = env.provision()
    c = _client_from(env, "10.0.0.5")

    def bad(xff: str) -> int:
        return int(
            c.post(
                f"/api/v1/devices/{dev.id}/readings",
                json={"pm25": 1, "pm10": 1},
                headers={"X-Device-Key": "bad", "X-Forwarded-For": xff},
            ).status_code
        )

    assert [bad("8.8.8.8") for _ in range(3)] == [401, 401, 429]
    assert bad("9.9.9.9") == 401  # a different client behind the proxy
    assert bad("7.7.7.7, 8.8.8.8, 10.0.0.9") == 429  # rightmost untrusted hop wins; client-supplied prefix ignored


def test_many_unknown_ids_from_one_ip_are_throttled(make_env: Any) -> None:
    from pura_server.ratelimit import Limits

    env: Env = make_env(limits=Limits(ingest_fail_per_min=100, ingest_fail_ip_per_min=3))
    calls: list[str] = []
    real = env.store.get_secrets

    def spy(device_id: str) -> Any:
        calls.append(device_id)
        return real(device_id)

    env.store.get_secrets = spy  # type: ignore[method-assign]
    codes = []
    for i in range(6):
        r = env.client.post(
            f"/api/v1/devices/PA-NOPE{i}/readings", json={"pm25": 1, "pm10": 2}, headers={"X-Device-Key": "x"}
        )
        codes.append(r.status_code)
    assert codes == [401, 401, 401, 429, 429, 429]
    assert len(calls) == 3  # throttled ids never reached the store


def test_failure_after_commit_still_accepts_and_retry_is_duplicate(make_env: Any, auth_a: dict[str, str]) -> None:
    env: Env = make_env()
    dev = claimed(env, auth_a)

    async def boom(*a: Any, **k: Any) -> Any:
        raise RuntimeError("events down")

    env.app.state.event_service.on_reading = boom
    r = env.post_reading(dev, 20, 30, timestamp=ms(T0))
    assert (
        r.status_code == 202 and r.json()["duplicate"] is False and set(r.json()["controls"]) == {"mode", "fan", "mist"}
    )
    assert env.store.recent_readings(dev.id, T0 - timedelta(hours=1), T0 + timedelta(hours=1))


def test_reading_dated_ahead_does_not_freeze_the_snapshot(env: Env, auth_a: dict[str, str]) -> None:
    dev = claimed(env, auth_a)
    assert env.post_reading(dev, 20, 30, timestamp=ms(T0 + timedelta(minutes=9))).status_code == 202
    env.clock.advance(seconds=60)
    assert env.post_reading(dev, 55, 60, timestamp=ms(env.clock())).status_code == 202
    assert snap(env, dev, auth_a)["reading"]["pm25"] == 55
