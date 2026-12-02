from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from typing import Any

import pytest

from pura_server.logging_setup import JsonFormatter
from pura_server.main import create_app
from tests.conftest import TOKEN_A, Env, make_settings


def test_security_headers_and_request_id(env: Env) -> None:
    r = env.client.get("/health")
    h = r.headers
    assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY"
    assert h["referrer-policy"] == "no-referrer" and h["cache-control"] == "no-store"
    assert "default-src 'none'" in h["content-security-policy"] and "max-age" in h["strict-transport-security"]
    assert len(h["x-request-id"]) >= 8
    r2 = env.client.get("/health", headers={"X-Request-Id": "abc-12345678"})
    assert r2.headers["x-request-id"] == "abc-12345678"
    r3 = env.client.get("/health", headers={"X-Request-Id": "bad id\twith junk"})
    assert r3.headers["x-request-id"] != "bad id\twith junk" and " " not in r3.headers["x-request-id"]


def test_error_shape_for_404_405_and_no_docs(env: Env) -> None:
    r = env.client.get("/nope")
    assert r.status_code == 404 and r.json() == {"error": {"code": "NOT_FOUND", "message": "Not found"}}
    r = env.client.put("/health")
    assert r.status_code == 405 and r.json()["error"]["code"] == "INVALID_INPUT"
    assert env.client.get("/docs").status_code == 404 and env.client.get("/openapi.json").status_code == 404


def test_docs_when_enabled(make_env: Any, tmp_path: Any) -> None:
    env: Env = make_env(settings=make_settings(tmp_path, enable_docs=True))
    spec = env.client.get("/openapi.json").json()
    assert "/api/v1/devices/{device_id}/readings" in spec["paths"] and "/ingest/{device_id}" not in spec["paths"]


def test_body_limit_content_length_and_chunked(env: Env, auth_a: dict[str, str]) -> None:
    dev = env.provision()
    hdr = {"X-Device-Key": dev.key, "content-type": "application/json"}
    url = f"/api/v1/devices/{dev.id}/readings"
    big = json.dumps({"pm25": 1, "pm10": 1, "junk": "x" * 17_000}).encode()
    r = env.client.post(url, content=big, headers=hdr)
    assert r.status_code == 413 and r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"

    def chunks() -> Iterator[bytes]:
        for i in range(0, len(big), 1000):
            yield big[i : i + 1000]

    r = env.client.post(url, content=chunks(), headers=hdr)  # no Content-Length: chunked
    assert r.status_code == 413 and r.json()["error"]["code"] == "PAYLOAD_TOO_LARGE"
    ok = json.dumps({"pm25": 1, "pm10": 1, "junk": "x" * 15_000}).encode()
    assert env.client.post(url, content=ok, headers=hdr).status_code == 202
    r = env.client.put("/api/v1/me/alerts", content=big, headers={**auth_a, "content-type": "application/json"})
    assert r.status_code == 413
    r = env.client.post(url, content=b"x", headers={**hdr, "content-length": "abc"})
    assert r.status_code == 413


def test_cors_exact_origins(make_env: Any, tmp_path: Any) -> None:
    env: Env = make_env(settings=make_settings(tmp_path, cors_origins="https://app.example.com"))
    ok = env.client.get("/health", headers={"Origin": "https://app.example.com"})
    assert ok.headers["access-control-allow-origin"] == "https://app.example.com"
    assert "access-control-allow-credentials" not in ok.headers
    bad = env.client.get("/health", headers={"Origin": "https://evil.example.com"})
    assert "access-control-allow-origin" not in bad.headers
    sub = env.client.get("/health", headers={"Origin": "https://app.example.com.evil.io"})
    assert "access-control-allow-origin" not in sub.headers
    pre = env.client.options(
        "/api/v1/devices",
        headers={
            "Origin": "https://app.example.com",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert pre.status_code == 200 and pre.headers["access-control-allow-origin"] == "https://app.example.com"


def test_no_cors_by_default(env: Env) -> None:
    r = env.client.get("/health", headers={"Origin": "https://app.example.com"})
    assert "access-control-allow-origin" not in r.headers


def test_unhandled_error_hides_details(env: Env) -> None:
    async def boom() -> None:
        raise RuntimeError("secret internals /etc/passwd")

    env.app.add_api_route("/boom", boom)
    r = env.client.get("/boom")
    assert r.status_code == 500
    assert r.json() == {"error": {"code": "INTERNAL", "message": "Something went wrong on our side"}}
    assert "secret" not in r.text and "Traceback" not in r.text


def test_logs_have_request_id_and_no_secrets(
    env: Env, auth_a: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    dev = env.provision()
    env.claim(dev, auth_a)
    env.post_reading(dev, 55, 80)
    env.post_reading(dev, 55, 80, key="pak_wrongwrongwrong")
    env.client.get("/api/v1/devices", headers=auth_a)
    blob = "\n".join(f"{r.getMessage()} {r.__dict__}" for r in caplog.records)
    for secret in (TOKEN_A, dev.key, dev.claim, "pak_wrongwrongwrong", "user-a"):
        assert secret not in blob
    access = [r for r in caplog.records if r.name == "pura.access"]
    assert access and all(getattr(r, "path", "") for r in access)
    assert any(r.path == "/api/v1/devices/{device_id}/readings" for r in access)  # type: ignore[attr-defined]


def test_json_formatter() -> None:
    rec = logging.LogRecord("pura.x", logging.ERROR, "f.py", 1, "hello %s", ("w",), None)
    rec.device_id = "PA-1"
    out = json.loads(JsonFormatter().format(rec))
    assert out["msg"] == "hello w" and out["device_id"] == "PA-1" and out["level"] == "ERROR" and "request_id" in out
    try:
        raise ValueError("x")
    except ValueError:
        import sys

        rec.exc_info = sys.exc_info()
    assert json.loads(JsonFormatter().format(rec))["exc_type"] == "ValueError"


def test_ready_reports_store_down(env: Env) -> None:
    def down() -> None:
        raise OSError("db down")

    env.store.ping = down  # type: ignore[method-assign]
    r = env.client.get("/ready")
    assert r.status_code == 503 and r.json()["error"]["code"] == "UPSTREAM_UNAVAILABLE"
    assert env.client.get("/health").json() == {"ok": True}


def test_app_boots_without_ai_package(tmp_path: Any) -> None:
    from fastapi.testclient import TestClient

    from pura_server.store.sqlite import SqliteStore

    s = make_settings(tmp_path, use_mock_ai=False, models_dir=str(tmp_path / "nomodels"))
    app = create_app(s, store=SqliteStore(s.sqlite_path), start_background=False)
    with TestClient(app) as c:
        assert c.get("/ready").json()["models"] == {"forecast": None, "cause": None}


def test_background_jobs_start_and_stop(tmp_path: Any) -> None:
    from fastapi.testclient import TestClient

    from pura_server.store.sqlite import SqliteStore

    s = make_settings(tmp_path)
    app = create_app(s, store=SqliteStore(s.sqlite_path), start_background=True)
    with TestClient(app) as c:
        assert c.get("/health").status_code == 200
