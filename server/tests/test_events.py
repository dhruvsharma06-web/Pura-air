from __future__ import annotations

from datetime import timedelta
from typing import Any

from pura_server.services.ai import MockAiEngine
from pura_server.services.maintenance import run_retention
from tests.conftest import UID_A, UID_B, Env, ms


class Recorder:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def notify(self, uid: str, event: dict[str, Any]) -> None:
        self.sent.append((uid, event))


def drain(env: Env) -> None:
    env.client.portal.call(env.app.state.svc.drain)  # type: ignore[union-attr]


def send(env: Env, dev: Any, pm25: float, pm10: float = 20.0, advance_s: float = 10) -> Any:
    env.clock.advance(seconds=advance_s)
    return env.post_reading(dev, pm25, pm10, timestamp=ms(env.clock()))


def events(env: Env, uid: str = UID_A, kind: str | None = None) -> list[dict[str, Any]]:
    evs = env.store.list_events(uid, 100)
    return [e for e in evs if kind is None or e["type"] == kind]


def owned(env: Env, auth: dict[str, str]) -> Any:
    dev = env.provision()
    assert env.claim(dev, auth).status_code == 201
    return dev


def test_aqi_high_on_upward_crossing_only_with_push(make_env: Any, auth_a: dict[str, str]) -> None:
    rec = Recorder()
    env: Env = make_env(notifier=rec)
    dev = owned(env, auth_a)
    send(env, dev, 20)
    assert events(env) == []
    send(env, dev, 100)  # AQI ~233 >= 150
    drain(env)
    evs = events(env, kind="aqi_high")
    assert len(evs) == 1 and "Poor" in evs[0]["title"] and "150" in evs[0]["body"]
    assert (UID_A, "aqi_high") in [(u, e["type"]) for u, e in rec.sent]
    send(env, dev, 110)
    send(env, dev, 120)  # still above: no repeat
    assert len(events(env, kind="aqi_high")) == 1


def test_hysteresis_and_cooldown(make_env: Any, auth_a: dict[str, str]) -> None:
    env: Env = make_env()
    dev = owned(env, auth_a)
    send(env, dev, 20)
    send(env, dev, 100)
    assert len(events(env, kind="aqi_high")) == 1
    send(env, dev, 72)  # AQI ~144: below 150 but inside the 10 % hysteresis band -> not re-armed
    send(env, dev, 100)
    assert len(events(env, kind="aqi_high")) == 1
    send(env, dev, 20)  # clearly below: re-armed
    send(env, dev, 100)  # crossing again but inside 30 min cooldown
    assert len(events(env, kind="aqi_high")) == 1
    send(env, dev, 20)
    send(env, dev, 100, advance_s=31 * 60)  # after cooldown
    assert len(events(env, kind="aqi_high")) == 2


def test_forecast_high_warning(make_env: Any, auth_a: dict[str, str]) -> None:
    class Rising(MockAiEngine):
        def infer(self, history: Any, now: Any, **kw: Any) -> Any:
            out = super().infer(history, now, **kw)
            if out["forecast"]:
                out["forecast"]["points"][1]["aqi"] = 180
            return out

    env: Env = make_env(engine=Rising())
    dev = owned(env, auth_a)
    for _ in range(4):
        send(env, dev, 20)
    fc = events(env, kind="forecast_high")
    assert len(fc) == 1 and "180" in fc[0]["body"]
    assert events(env, kind="aqi_high") == []


def test_prefs_gate_events(make_env: Any, auth_a: dict[str, str], auth_b: dict[str, str]) -> None:
    env: Env = make_env()
    dev = owned(env, auth_a)
    code = env.client.post(f"/api/v1/devices/{dev.id}/share", headers=auth_a).json()["code"]
    env.client.post("/api/v1/devices/join", json={"code": code}, headers=auth_b)
    off = {"enabled": False, "aqi_threshold": 150, "forecast_warnings": True, "offline": True}
    env.client.put("/api/v1/me/alerts", json=off, headers=auth_b)
    higher = {"enabled": True, "aqi_threshold": 400, "forecast_warnings": True, "offline": True}
    env.client.put("/api/v1/me/alerts", json=higher, headers=auth_a)
    send(env, dev, 20)
    send(env, dev, 100)  # AQI 233: above B's default but B is disabled; below A's 400
    assert events(env, UID_A, "aqi_high") == [] and events(env, UID_B) == []
    env.client.put("/api/v1/me/alerts", json={**higher, "aqi_threshold": 200}, headers=auth_a)
    send(env, dev, 20)
    send(env, dev, 100)
    assert len(events(env, UID_A, "aqi_high")) == 1 and events(env, UID_B) == []


def test_control_event_on_any_auto_change_of_fan_or_mist(make_env: Any, auth_a: dict[str, str]) -> None:
    env: Env = make_env()
    dev = owned(env, auth_a)
    send(env, dev, 10)  # fan stays off: no change
    assert events(env, kind="control") == []
    send(env, dev, 40)  # AQI ~67 -> fan on
    assert len(events(env, kind="control")) == 1
    send(env, dev, 42)  # same decision
    assert len(events(env, kind="control")) == 1
    send(env, dev, 200, 300)  # AQI > 300 -> mist on too
    ctl = events(env, kind="control")
    assert len(ctl) == 2 and "mist on" in ctl[0]["title"]


def test_manual_change_creates_no_control_event(env: Env, auth_a: dict[str, str]) -> None:
    dev = owned(env, auth_a)
    env.client.put(
        f"/api/v1/devices/{dev.id}/controls", json={"mode": "MANUAL", "fan": True, "mist": False}, headers=auth_a
    )
    send(env, dev, 10)
    assert events(env, kind="control") == []


def test_offline_event_once_and_reset_on_new_data(make_env: Any, auth_a: dict[str, str]) -> None:
    rec = Recorder()
    env: Env = make_env(notifier=rec)
    dev = owned(env, auth_a)
    ev = env.app.state.event_service
    send(env, dev, 20)
    assert env.client.portal.call(ev.check_offline) == 0  # type: ignore[union-attr]
    env.clock.advance(seconds=121)
    assert env.client.portal.call(ev.check_offline) == 1  # type: ignore[union-attr]
    assert env.client.portal.call(ev.check_offline) == 0  # type: ignore[union-attr]  # not repeated
    drain(env)
    off = events(env, kind="offline")
    assert len(off) == 1 and "offline" in off[0]["title"] and rec.sent[-1][1]["type"] == "offline"
    send(env, dev, 20)  # comes back
    env.clock.advance(seconds=121)
    assert env.client.portal.call(ev.check_offline) == 1  # type: ignore[union-attr]
    assert len(events(env, kind="offline")) == 2


def test_offline_respects_prefs_and_ignores_unclaimed(make_env: Any, auth_a: dict[str, str]) -> None:
    env: Env = make_env()
    dev = owned(env, auth_a)
    env.client.put(
        "/api/v1/me/alerts",
        json={"enabled": True, "aqi_threshold": 150, "forecast_warnings": True, "offline": False},
        headers=auth_a,
    )
    spare = env.provision()
    env.post_reading(spare)
    send(env, dev, 20)
    env.clock.advance(seconds=200)
    n = env.client.portal.call(env.app.state.event_service.check_offline)  # type: ignore[union-attr]
    assert n == 1  # only the claimed device
    assert events(env, kind="offline") == []


def test_notifier_failure_never_breaks_ingest(make_env: Any, auth_a: dict[str, str]) -> None:
    class Bad:
        async def notify(self, uid: str, event: dict[str, Any]) -> None:
            raise RuntimeError("fcm down")

    env: Env = make_env(notifier=Bad())
    dev = owned(env, auth_a)
    send(env, dev, 20)
    assert send(env, dev, 100).status_code == 202
    drain(env)
    assert len(events(env, kind="aqi_high")) == 1


def test_retention_job(env: Env, auth_a: dict[str, str]) -> None:
    dev = owned(env, auth_a)
    env.post_reading(dev, 20, 30, timestamp=ms(env.clock()) - 20 * 3600_000)
    env.clock.advance(days=29)
    env.post_reading(dev, 21, 31, timestamp=ms(env.clock()))
    env.clock.advance(days=2)  # first reading now ~31 days old, second ~2 days
    out = env.client.portal.call(run_retention, env.app.state.svc)  # type: ignore[union-attr]
    assert out["readings"] == 1
    rows = env.store.recent_readings(dev.id, env.clock() - timedelta(days=60), env.clock())
    assert [r["pm25"] for r in rows] == [21]


def test_failed_offline_emit_is_retried_and_does_not_stop_the_loop(make_env: Any, auth_a: dict[str, str]) -> None:
    env: Env = make_env()
    d1, d2 = owned(env, auth_a), owned(env, auth_a)
    ev = env.app.state.event_service
    send(env, d1, 20)
    send(env, d2, 20)
    env.clock.advance(seconds=121)
    real = ev._emit

    async def flaky(uid: str, dev: Any, *a: Any, **k: Any) -> Any:
        if dev.id == min(d1.id, d2.id):
            raise RuntimeError("firestore down")
        return await real(uid, dev, *a, **k)

    ev._emit = flaky
    assert env.client.portal.call(ev.check_offline) == 1  # type: ignore[union-attr]  # the other device still flagged
    ev._emit = real
    assert env.client.portal.call(ev.check_offline) == 1  # type: ignore[union-attr]  # failed one retried
    assert len(events(env, kind="offline")) == 2
