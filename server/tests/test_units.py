from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from pura_server import aqi
from pura_server.ratelimit import TokenBucketLimiter
from pura_server.security import (
    CODE_ALPHABET,
    hash_secret,
    lookup_hash,
    new_claim_code,
    new_device_key,
    new_share_code,
    normalize_code,
    verify_secret,
)
from pura_server.settings import Settings
from pura_server.timeutil import from_ms, iso, parse_iso, to_ms
from tests.conftest import make_settings


@pytest.mark.parametrize(
    ("pm25", "pm10", "value", "cat", "dom"),
    [
        (0, 0, 0, "Good", "pm25"),
        (30, 10, 50, "Good", "pm25"),
        (45, 20, 75, "Satisfactory", "pm25"),
        (60, 20, 100, "Satisfactory", "pm25"),
        (75, 20, 150, "Moderate", "pm25"),
        (120, 20, 300, "Poor", "pm25"),
        (185, 20, 350, "Very Poor", "pm25"),
        (250, 20, 400, "Very Poor", "pm25"),
        (380, 20, 500, "Severe", "pm25"),
        (900, 20, 500, "Severe", "pm25"),
        (10, 100, 100, "Satisfactory", "pm10"),
        (10, 3000, 500, "Severe", "pm10"),
    ],
)
def test_aqi(pm25: float, pm10: float, value: int, cat: str, dom: str) -> None:
    r = aqi.naqi(pm25, pm10)
    assert (r["value"], r["category"], r["dominant"]) == (value, cat, dom)
    assert r["scale"] == "IN-NAQI" and r["basis"] == "instant"


def test_aqi_monotonic_and_continuous() -> None:
    prev = -1
    for i in range(0, 4000):
        v = aqi.naqi(i / 10, 0)["value"]
        assert prev <= v <= prev + 1 or prev == -1
        prev = v


def test_secrets_roundtrip_and_format() -> None:
    pepper = b"p" * 32
    h = hash_secret(pepper, "s3cret")
    assert h.startswith("v1$") and "s3cret" not in h
    assert verify_secret(pepper, "s3cret", h)
    assert not verify_secret(pepper, "nope", h)
    assert not verify_secret(b"x" * 32, "s3cret", h)
    assert not verify_secret(pepper, "s3cret", None)
    assert not verify_secret(pepper, "s3cret", "garbage")
    assert hash_secret(pepper, "s3cret") != h  # salted
    assert lookup_hash(pepper, "A") == lookup_hash(pepper, "A") != lookup_hash(pepper, "B")


def test_generated_codes() -> None:
    assert len(new_share_code()) == 8 and set(new_share_code()) <= set(CODE_ALPHABET)
    assert normalize_code("ab-cd ef") == "ABCDEF"
    c = new_claim_code()
    assert len(normalize_code(c)) == 12 and c.count("-") == 2
    assert new_device_key() != new_device_key() and len(new_device_key()) > 40
    assert len({new_share_code() for _ in range(200)}) == 200


def test_rate_limiter_refill_and_gc() -> None:
    t = [0.0]
    lim = TokenBucketLimiter(now=lambda: t[0], max_keys=2)
    assert all(lim.take("k", 5)[0] for _ in range(5))
    ok, retry = lim.take("k", 5)
    assert not ok and retry >= 1
    t[0] += 12.0  # 5/min -> one token per 12 s
    assert lim.take("k", 5)[0]
    assert lim.available("other", 5) == 5
    for i in range(5):
        lim.take(f"x{i}", 5)
    t[0] += 100
    lim.take("y", 5)  # triggers gc of fully refilled buckets
    assert lim.available("k", 5) == 5


def test_time_helpers() -> None:
    dt = from_ms(1_764_694_800_123)
    assert iso(dt).endswith(".123Z")
    assert iso(from_ms(1_764_694_800_000)).endswith("00Z")
    assert parse_iso(iso(dt)) == dt
    assert to_ms(dt) == 1_764_694_800_123


def test_settings_requires_long_token(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="at least 24"):
        Settings(_env_file=None, store="sqlite", local_dev_token="short")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, store="sqlite")
    ok = Settings(_env_file=None, store="sqlite", local_dev_token="t" * 24)
    assert ok.local_users() == {"t" * 24: "local-dev-user"}
    assert "t" * 24 not in repr(ok)


def test_settings_second_user_and_cors_and_misc(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        make_settings(tmp_path, local_dev_token_2="z" * 24, local_dev_uid_2=None)
    with pytest.raises(ValidationError):
        make_settings(tmp_path, local_dev_token_2="a" * 32, local_dev_uid_2="other")
    with pytest.raises(ValidationError):
        make_settings(tmp_path, local_dev_token_2="z" * 32, local_dev_uid_2="user-a")
    with pytest.raises(ValidationError, match="CORS"):
        make_settings(tmp_path, cors_origins="*")
    with pytest.raises(ValidationError, match="CORS"):
        make_settings(tmp_path, cors_origins="https://a.example/path")
    with pytest.raises(ValidationError):
        make_settings(tmp_path, ai_timeout_s=0)
    with pytest.raises(ValidationError):
        make_settings(tmp_path, local_dev_uid=" ")
    s = make_settings(tmp_path, cors_origins="https://a.example, http://localhost:3000")
    assert s.cors_origin_list == ["https://a.example", "http://localhost:3000"]
    fs = Settings(_env_file=None, store="firestore")
    assert fs.local_users() == {}


def test_eta_to_threshold() -> None:
    pts = [{"horizon_min": 10, "aqi": 100}, {"horizon_min": 30, "aqi": 160}, {"horizon_min": 60, "aqi": 170}]
    assert aqi.eta_to_threshold(pts, 40, 150) == 27
    assert aqi.eta_to_threshold(pts, 200, 150) == 0
    assert aqi.eta_to_threshold(pts, 40, 400) is None
    assert aqi.eta_to_threshold([], 40, 150) is None
    assert aqi.eta_to_threshold(pts, 40, 70) == 5
