from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import TOKEN_A

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import provision_device  # noqa: E402
import reset_demo  # noqa: E402


def env_for(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    db = tmp_path / "s.db"
    monkeypatch.setenv("STORE", "sqlite")
    monkeypatch.setenv("SQLITE_PATH", str(db))
    monkeypatch.setenv("LOCAL_DEV_TOKEN", TOKEN_A)
    monkeypatch.chdir(tmp_path)
    return db


def test_provision_prints_once_and_stores_only_hashes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = env_for(monkeypatch, tmp_path)
    assert provision_device.main(["--id", "PA-777"]) == 0
    out = capsys.readouterr().out
    key = next(line.split()[-1] for line in out.splitlines() if line.startswith("device_key"))
    claim = next(line.split()[-1] for line in out.splitlines() if line.startswith("claim_code"))
    raw = db.read_bytes()
    assert key.encode() not in raw and claim.encode() not in raw
    assert provision_device.main(["--id", "PA-777"]) == 1  # no second reveal
    err = capsys.readouterr()
    assert key not in err.out + err.err
    assert provision_device.main(["--id", "x!"]) == 2


def test_provisioned_device_works_end_to_end(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: Any) -> None:
    from fastapi.testclient import TestClient

    from pura_server.main import create_app
    from pura_server.settings import Settings

    env_for(monkeypatch, tmp_path)
    provision_device.main(["--id", "PA-778"])
    out = capsys.readouterr().out
    key = next(line.split()[-1] for line in out.splitlines() if line.startswith("device_key"))
    app = create_app(Settings(_env_file=None, use_mock_ai=True), start_background=False)
    with TestClient(app) as c:
        r = c.post("/api/v1/devices/PA-778/readings", json={"pm25": 20, "pm10": 30}, headers={"X-Device-Key": key})
        assert r.status_code == 202


def test_reset_demo(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = env_for(monkeypatch, tmp_path)
    assert reset_demo.main([]) == 2  # needs --yes
    provision_device.main(["--id", "PA-OLD"])
    capsys.readouterr()
    assert reset_demo.main(["--yes", "--devices", "2"]) == 0
    out = capsys.readouterr().out
    assert "PA-DEMO-1" in out and "PA-DEMO-2" in out and "PA-OLD" not in out
    from pura_server.store.sqlite import SqliteStore

    s = SqliteStore(str(db))
    assert s.get_device("PA-OLD") is None and s.get_device("PA-DEMO-2") is not None
    assert reset_demo.main(["--yes", "--devices", "0"]) == 2
    monkeypatch.setenv("STORE", "firestore")
    assert reset_demo.main(["--yes"]) == 2
