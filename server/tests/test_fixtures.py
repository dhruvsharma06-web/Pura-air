"""Contract fixtures in ../fixtures must be accepted by our response models and match real output."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pura_server.models import ControlsOut, DevicesOut, HistoryOut, SnapshotOut
from tests.conftest import Env, ms

FIX = Path(__file__).resolve().parents[2] / "fixtures"
MODELS: dict[str, Any] = {
    "snapshot": SnapshotOut,
    "devices": DevicesOut,
    "history": HistoryOut,
    "controls": ControlsOut,
    "claim": SnapshotOut,
}
CASES = [(n, v) for n in MODELS for v in ("ok", "empty", "error")]


def load(name: str, variant: str) -> Any:
    return json.loads((FIX / f"{name}.{variant}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(("name", "variant"), CASES)
def test_fixture_matches_model(name: str, variant: str) -> None:
    data = load(name, variant)
    if variant == "error":
        assert set(data) == {"error"} and {"code", "message"} <= set(data["error"])
        assert data["error"]["code"] in {
            "INVALID_INPUT",
            "UNAUTHORIZED",
            "FORBIDDEN",
            "NOT_FOUND",
            "CONFLICT",
            "PAYLOAD_TOO_LARGE",
            "RATE_LIMITED",
            "UPSTREAM_UNAVAILABLE",
            "INTERNAL",
        }
        return
    model = MODELS[name].model_validate(data)
    assert json.loads(model.model_dump_json(exclude_none=False)) == data  # nothing dropped or renamed


def test_history_fixture_limits() -> None:
    h = load("history", "ok")
    assert len(h["points"]) <= 400 and h["bucket_s"] == 300


def test_real_snapshot_has_same_shape_as_fixture(env: Env, auth_a: dict[str, str]) -> None:
    dev = env.provision()
    env.claim(dev, auth_a)
    for i in range(4):
        env.post_reading(
            dev,
            34 + i,
            52,
            temperature=28,
            humidity=60,
            co2=700,
            mq135_raw=1840,
            pm1=12,
            timestamp=ms(env.clock()) + i * 1000,
        )
    real = env.client.get(f"/api/v1/devices/{dev.id}", headers=auth_a).json()
    fix = load("snapshot", "ok")
    assert set(real) == set(fix)
    for k in ("reading", "aqi", "forecast", "cause", "controls"):
        assert set(real[k]) == set(fix[k]), k
    assert set(real["forecast"]["points"][0]) == set(fix["forecast"]["points"][0])
    h = env.client.get(f"/api/v1/devices/{dev.id}/history?range=1h", headers=auth_a).json()
    assert set(h["points"][0]) == set(load("history", "ok")["points"][0])
