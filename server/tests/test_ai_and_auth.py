from __future__ import annotations

import asyncio
import sys
import time
import types
from datetime import UTC, datetime
from typing import Any

import pytest

from pura_server.auth import FirebaseTokenVerifier, LocalTokenVerifier
from pura_server.errors import ApiError
from pura_server.services.ai import AiService, MockAiEngine, PuraAiEngine
from pura_server.services.notifier import FcmNotifier, LogNotifier
from pura_server.store.sqlite import SqliteStore
from tests.conftest import T0, Env, make_settings

NOW = datetime(2026, 12, 2, 17, 0, tzinfo=UTC)


def hist(n: int = 5, pm25: float = 30.0) -> list[dict[str, Any]]:
    from datetime import timedelta

    return [
        {"ts": NOW - timedelta(minutes=n - i), "pm25": pm25 + i * 3, "pm10": 50.0, "fan": False, "mist": False}
        for i in range(n)
    ]


def test_mock_engine_outputs_are_labelled() -> None:
    out = MockAiEngine().infer(hist(), NOW)
    assert out["forecast"]["model_version"] == "mock" and out["cause"]["model_version"] == "mock"
    assert out["forecast"]["trend"] == "rising" and [p["horizon_min"] for p in out["forecast"]["points"]] == [
        10,
        30,
        60,
    ]
    assert MockAiEngine().infer(hist(2), NOW)["forecast"] is None
    falling = MockAiEngine().infer(list(reversed([{**h, "ts": NOW - (h["ts"] - NOW)} for h in hist()])), NOW)
    assert falling["forecast"]["trend"] in ("falling", "steady", "rising")
    assert MockAiEngine().decide({"aqi": {"value": 350}, "forecast": None}, {})["fan"] is True


def test_timeout_does_not_block_event_loop() -> None:
    class Slow(MockAiEngine):
        def infer(self, history: Any, now: Any, **kw: Any) -> Any:
            time.sleep(0.6)
            return super().infer(history, now, **kw)

    async def main() -> tuple[Any, int]:
        ai = AiService(Slow(), timeout_s=0.1)
        ticks = 0

        async def ticker() -> None:
            nonlocal ticks
            while True:
                await asyncio.sleep(0.01)
                ticks += 1

        t = asyncio.create_task(ticker())
        res = await ai.infer(hist(), NOW)
        t.cancel()
        ai.shutdown()
        return res, ticks

    res, ticks = asyncio.run(main())
    assert res is None and ticks >= 5  # loop kept running while the model was "thinking"


def test_ai_overload_fails_fast_and_no_engine() -> None:
    async def main() -> None:
        class Hang(MockAiEngine):
            def infer(self, history: Any, now: Any, **kw: Any) -> Any:
                time.sleep(0.3)
                return super().infer(history, now, **kw)

        ai = AiService(Hang(), timeout_s=0.05, workers=1)
        res = await asyncio.gather(*[ai.infer(hist(), NOW) for _ in range(6)])
        assert all(r is None for r in res)
        await asyncio.sleep(0.5)
        ai.shutdown()
        none = AiService(None, 1.0)
        assert await none.infer(hist(), NOW) is None and await none.decide({}, {}) is None
        assert none.versions() == {"forecast": None, "cause": None}
        assert await AiService(MockAiEngine(), 1.0).infer([], NOW) is None

    asyncio.run(main())


@pytest.mark.parametrize(
    "bad",
    [
        {"fan": 0, "mist": False},
        {"fan": 1, "mist": False},
        {"fan": True, "mist": 1},
        {"fan_level": 2, "mist": False},
        "nope",
        {},
    ],
)
def test_decide_rejects_bad_output(bad: Any) -> None:
    class E(MockAiEngine):
        def decide(self, parts: Any, previous: Any) -> Any:
            return bad

    async def main() -> Any:
        ai = AiService(E(), 1.0)
        try:
            return await ai.decide({"aqi": {}}, {})
        finally:
            ai.shutdown()

    assert asyncio.run(main()) is None


def test_versions_survive_engine_error() -> None:
    class E(MockAiEngine):
        @property
        def version(self) -> dict[str, str]:
            raise RuntimeError

    assert AiService(E(), 1).versions() == {"forecast": None, "cause": None}


def test_pura_ai_wrapper_with_fake_package(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: dict[str, Any] = {}

    class Engine:
        version = {"forecast": "fc-1.0.0", "cause": "cz-1.0.0"}

        @classmethod
        def load(cls, models_dir: str) -> Engine:
            calls["dir"] = models_dir
            return cls()

        def infer(self, history: Any, now: Any, **kw: Any) -> Any:
            return {
                "aqi": {"value": 57, "category": "Satisfactory", "dominant": "pm25"},
                "forecast": None,
                "cause": None,
            }

        def decide(self, parts: Any, previous: Any) -> Any:
            return {"fan": True, "mist": False, "reason": "r"}

    pkg = types.ModuleType("pura_ai")
    rt = types.ModuleType("pura_ai.runtime")
    rt.Engine = Engine  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pura_ai", pkg)
    monkeypatch.setitem(sys.modules, "pura_ai.runtime", rt)
    eng = PuraAiEngine("models-dir")
    assert calls["dir"] == "models-dir" and eng.version == {"forecast": "fc-1.0.0", "cause": "cz-1.0.0"}
    assert eng.infer([], NOW)["aqi"]["value"] == 57 and eng.decide({}, {})["fan"] is True


def test_local_verifier_two_users() -> None:
    v = LocalTokenVerifier({"t" * 24: "u1", "s" * 24: "u2"})

    async def main() -> None:
        assert (await v.verify("s" * 24)).uid == "u2"
        for bad in ("", "t" * 23, "t" * 25, "x" * 24):
            with pytest.raises(ApiError) as e:
                await v.verify(bad)
            assert e.value.status == 401

    asyncio.run(main())


def _fb_exc(name: str, *a: Any) -> Exception:
    from firebase_admin import auth

    return getattr(auth, name)(*a)  # type: ignore[no-any-return]


@pytest.mark.parametrize(
    ("exc", "status"),
    [
        (lambda: _fb_exc("InvalidIdTokenError", "bad"), 401),
        (lambda: _fb_exc("ExpiredIdTokenError", "old", None), 401),
        (lambda: _fb_exc("RevokedIdTokenError", "revoked"), 401),
        (lambda: _fb_exc("UserDisabledError", "off"), 401),
        (lambda: ValueError("malformed"), 401),
        (lambda: _fb_exc("CertificateFetchError", "net", None), 503),
        (lambda: OSError("network"), 503),
    ],
)
def test_firebase_verifier_error_mapping(monkeypatch: pytest.MonkeyPatch, exc: Any, status: int) -> None:
    from firebase_admin import auth

    seen: dict[str, Any] = {}

    def fake(token: str, app: Any = None, check_revoked: bool = False, **kw: Any) -> Any:
        seen["check_revoked"] = check_revoked
        raise exc()

    monkeypatch.setattr(auth, "verify_id_token", fake)
    with pytest.raises(ApiError) as e:
        asyncio.run(FirebaseTokenVerifier().verify("tok"))
    assert e.value.status == status and seen["check_revoked"] is True


def test_firebase_verifier_success_and_missing_uid(monkeypatch: pytest.MonkeyPatch) -> None:
    from firebase_admin import auth

    monkeypatch.setattr(auth, "verify_id_token", lambda t, app=None, check_revoked=False: {"uid": "fb1"})
    assert asyncio.run(FirebaseTokenVerifier().verify("tok")).uid == "fb1"
    monkeypatch.setattr(auth, "verify_id_token", lambda t, app=None, check_revoked=False: {"sub": "x"})
    with pytest.raises(ApiError):
        asyncio.run(FirebaseTokenVerifier().verify("tok"))


def test_firebase_mode_app_uses_firebase_tokens(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient
    from firebase_admin import auth

    from pura_server.main import create_app
    from pura_server.settings import Settings

    def fake(token: str, app: Any = None, check_revoked: bool = False) -> Any:
        assert check_revoked
        if token == "good":
            return {"uid": "fb-user"}
        raise auth.InvalidIdTokenError("bad")

    monkeypatch.setattr(auth, "verify_id_token", fake)
    s = Settings(_env_file=None, store="firestore", use_mock_ai=True)
    app = create_app(s, store=SqliteStore(str(tmp_path / "f.db")), start_background=False)
    with TestClient(app) as c:
        assert c.get("/api/v1/devices", headers={"Authorization": "Bearer good"}).json() == {"devices": []}
        assert c.get("/api/v1/devices", headers={"Authorization": "Bearer bad"}).status_code == 401
        assert c.get("/api/v1/devices", headers={"Authorization": "Bearer " + "x" * 30}).status_code == 401


def test_notifiers(monkeypatch: pytest.MonkeyPatch, tmp_path: Any, caplog: pytest.LogCaptureFixture) -> None:
    import logging

    caplog.set_level(logging.INFO)
    ev = {"id": "1", "type": "aqi_high", "device_id": "PA-1", "title": "T", "body": "B"}
    asyncio.run(LogNotifier().notify("uid-secret", ev))
    blob = " ".join(str(r.__dict__) for r in caplog.records)
    assert "uid-secret" not in blob and "aqi_high" in blob

    store = SqliteStore(str(tmp_path / "n.db"))
    store.set_push_tokens("u", ["tok1"])
    sent: list[Any] = []
    from firebase_admin import messaging

    class Resp:
        success_count, failure_count = 1, 0

    monkeypatch.setattr(messaging, "send_each_for_multicast", lambda m: sent.append(m) or Resp())
    asyncio.run(FcmNotifier(store).notify("u", ev))
    assert sent and sent[0].tokens == ["tok1"] and sent[0].notification.title == "T"
    asyncio.run(FcmNotifier(store).notify("no-tokens", ev))
    assert len(sent) == 1

    def boom(m: Any) -> Any:
        raise RuntimeError("fcm down")

    monkeypatch.setattr(messaging, "send_each_for_multicast", boom)
    asyncio.run(FcmNotifier(store).notify("u", ev))  # swallowed


def test_two_dev_users_exist_in_settings(tmp_path: Any, env: Env) -> None:
    assert len(make_settings(tmp_path).local_users()) == 2
    assert env.clock() == T0


def test_firebase_anonymous_tokens_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    from firebase_admin import auth

    monkeypatch.setattr(
        auth,
        "verify_id_token",
        lambda t, app=None, check_revoked=False: {"uid": "anon1", "firebase": {"sign_in_provider": "anonymous"}},
    )
    with pytest.raises(ApiError) as e:
        asyncio.run(FirebaseTokenVerifier().verify("tok"))
    assert e.value.status == 401
    monkeypatch.setattr(
        auth,
        "verify_id_token",
        lambda t, app=None, check_revoked=False: {"uid": "u1", "firebase": {"sign_in_provider": "google.com"}},
    )
    assert asyncio.run(FirebaseTokenVerifier().verify("tok")).uid == "u1"


def test_bind_guard() -> None:
    from pura_server.__main__ import check_bind, is_loopback
    from pura_server.settings import Settings

    local = Settings(_env_file=None, store="sqlite", local_dev_token="t" * 24)
    lan = Settings(_env_file=None, store="sqlite", local_dev_token="t" * 24, allow_lan=True)
    fb = Settings(_env_file=None, store="firestore")
    for host in ("127.0.0.1", "localhost", "::1"):
        check_bind(host, local)
    for host in ("0.0.0.0", "192.168.1.5", "example.com"):
        with pytest.raises(SystemExit):
            check_bind(host, local)
        check_bind(host, lan)
        check_bind(host, fb)
    assert not is_loopback("nonsense")


def test_trusted_proxies_validation(tmp_path: Any) -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        make_settings(tmp_path, trusted_proxies="not-an-ip")
    assert len(make_settings(tmp_path, trusted_proxies="10.0.0.1, 192.168.0.0/16").trusted_proxy_networks) == 2
