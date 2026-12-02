from __future__ import annotations

import os
import sys
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pura_server.main import create_app  # noqa: E402
from pura_server.security import hash_secret, new_claim_code, new_device_key, normalize_code  # noqa: E402
from pura_server.settings import Settings  # noqa: E402
from pura_server.store.sqlite import SqliteStore  # noqa: E402

TOKEN_A = "a" * 32
TOKEN_B = "b" * 32
UID_A = "user-a"
UID_B = "user-b"
T0 = datetime(2026, 12, 2, 17, 0, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self, start: datetime = T0) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kw: float) -> None:
        self.now += timedelta(**kw)


def make_settings(tmp_path: Path, **over: Any) -> Settings:
    base: dict[str, Any] = {
        "store": "sqlite",
        "sqlite_path": str(tmp_path / "t.db"),
        "local_dev_token": TOKEN_A,
        "local_dev_uid": UID_A,
        "local_dev_token_2": TOKEN_B,
        "local_dev_uid_2": UID_B,
        "use_mock_ai": True,
        "allow_simulator": False,
    }
    base.update(over)
    return Settings(_env_file=None, **base)


def ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


@dataclass
class Dev:
    id: str
    key: str
    claim: str


@dataclass
class Env:
    client: TestClient
    clock: FakeClock
    store: SqliteStore
    app: Any

    def provision(self, device_id: str | None = None, source: str = "device") -> Dev:
        device_id = device_id or "PA-" + uuid.uuid4().hex[:6].upper()
        pepper = self.store.get_or_create_pepper()
        key, claim = new_device_key(), new_claim_code()
        self.store.create_device(
            device_id, hash_secret(pepper, key), hash_secret(pepper, normalize_code(claim)), source, self.clock()
        )
        return Dev(device_id, key, claim)

    def claim(self, dev: Dev, headers: dict[str, str], name: str = "Bedroom", room: str = "bedroom") -> Any:
        return self.client.post(
            "/api/v1/devices/claim",
            json={"device_id": dev.id, "claim_code": dev.claim, "name": name, "room": room},
            headers=headers,
        )

    def post_reading(
        self, dev: Dev, pm25: float = 30.0, pm10: float = 50.0, key: str | None = None, **extra: Any
    ) -> Any:
        body = {"pm25": pm25, "pm10": pm10, **extra}
        return self.client.post(
            f"/api/v1/devices/{dev.id}/readings", json=body, headers={"X-Device-Key": key or dev.key}
        )


@pytest.fixture
def auth_a() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN_A}"}


@pytest.fixture
def auth_b() -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN_B}"}


@pytest.fixture
def make_env(tmp_path: Path) -> Iterator[Any]:
    created: list[TestClient] = []

    def _make(**kw: Any) -> Env:
        settings = kw.pop("settings", None) or make_settings(tmp_path)
        clock = kw.pop("clock", None) or FakeClock()
        store = SqliteStore(settings.sqlite_path)
        app = create_app(settings, store=store, clock=clock, start_background=False, **kw)
        client = TestClient(app, raise_server_exceptions=False)
        client.__enter__()
        created.append(client)
        return Env(client, clock, store, app)

    yield _make
    for c in created:
        c.__exit__(None, None, None)


@pytest.fixture
def env(make_env: Any) -> Env:
    e: Env = make_env()
    return e


@pytest.fixture
def now_ms() -> int:
    return ms(T0)


def pytest_collection_modifyitems(config: Any, items: list[Any]) -> None:
    if os.environ.get("FIRESTORE_EMULATOR_HOST"):
        return
    skip = pytest.mark.skip(reason="Firestore emulator not available (FIRESTORE_EMULATOR_HOST unset; needs JDK 21+)")
    for item in items:
        if "firestore" in item.keywords:
            item.add_marker(skip)
