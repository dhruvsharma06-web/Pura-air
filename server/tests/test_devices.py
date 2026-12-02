from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from tests.conftest import T0, UID_A, UID_B, Env, ms


def setup_owned(env: Env, auth: dict[str, str]) -> Any:
    dev = env.provision()
    r = env.claim(dev, auth)
    assert r.status_code == 201, r.text
    return dev


def join(env: Env, owner_auth: dict[str, str], dev: Any, joiner_auth: dict[str, str]) -> Any:
    code = env.client.post(f"/api/v1/devices/{dev.id}/share", headers=owner_auth).json()["code"]
    return env.client.post("/api/v1/devices/join", json={"code": code}, headers=joiner_auth)


# ---------------------------------------------------------------- auth on every route
ROUTES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("GET", "/api/v1/devices", None),
    ("GET", "/api/v1/devices/{id}", None),
    ("GET", "/api/v1/devices/{id}/history?range=1h", None),
    ("PUT", "/api/v1/devices/{id}/controls", {"mode": "SMART", "fan": False, "mist": False}),
    (
        "POST",
        "/api/v1/devices/claim",
        {"device_id": "PA-001", "claim_code": "AAAA-BBBB-CCCC", "name": "x", "room": "other"},
    ),
    ("POST", "/api/v1/devices/{id}/share", None),
    ("POST", "/api/v1/devices/join", {"code": "ABCD2345"}),
    ("GET", "/api/v1/devices/{id}/members", None),
    ("DELETE", "/api/v1/devices/{id}/members/someone", None),
    ("PATCH", "/api/v1/devices/{id}", {"name": "n"}),
    ("DELETE", "/api/v1/devices/{id}", None),
    ("GET", "/api/v1/me/alerts", None),
    ("PUT", "/api/v1/me/alerts", {"enabled": True, "aqi_threshold": 150, "forecast_warnings": True, "offline": True}),
    ("GET", "/api/v1/me/events", None),
    ("PUT", "/api/v1/me/push-token", {"token": "abc", "platform": "android"}),
    ("DELETE", "/api/v1/me/push-token", None),
]


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer nope-nope-nope-nope-nope-nope"},
        {"Authorization": "Basic abc"},
        {"Authorization": "Bearer "},
    ],
)
def test_unauthorised(env: Env, method: str, path: str, body: Any, headers: dict[str, str]) -> None:
    r = env.client.request(method, path.replace("{id}", "PA-001"), json=body, headers=headers)
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"
    assert r.headers["www-authenticate"] == "Bearer"


# ---------------------------------------------------------------- IDOR: user B vs A's device, EVERY device route
IDOR_ROUTES: list[tuple[str, str, dict[str, Any] | None]] = [
    ("GET", "/api/v1/devices/{id}", None),
    ("GET", "/api/v1/devices/{id}/history?range=24h", None),
    ("PUT", "/api/v1/devices/{id}/controls", {"mode": "MANUAL", "fan": True, "mist": True}),
    ("POST", "/api/v1/devices/{id}/share", None),
    ("GET", "/api/v1/devices/{id}/members", None),
    ("DELETE", "/api/v1/devices/{id}/members/" + UID_A, None),
    ("PATCH", "/api/v1/devices/{id}", {"name": "hacked"}),
    ("DELETE", "/api/v1/devices/{id}", None),
]


@pytest.mark.parametrize(("method", "path", "body"), IDOR_ROUTES)
def test_idor_non_member_sees_not_found_and_nothing_changes(
    env: Env, auth_a: dict[str, str], auth_b: dict[str, str], method: str, path: str, body: Any
) -> None:
    dev = setup_owned(env, auth_a)
    env.post_reading(dev, 40, 60)
    before = env.client.get(f"/api/v1/devices/{dev.id}", headers=auth_a).json()
    r = env.client.request(method, path.replace("{id}", dev.id), json=body, headers=auth_b)
    ghost = env.client.request(method, path.replace("{id}", "NOPE-404"), json=body, headers=auth_b)
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"
    assert r.json() == ghost.json()  # indistinguishable from a device that does not exist
    assert env.client.get(f"/api/v1/devices/{dev.id}", headers=auth_a).json() == before
    assert env.client.get("/api/v1/devices", headers=auth_b).json() == {"devices": []}


OWNER_ONLY = [
    ("POST", "/api/v1/devices/{id}/share", None),
    ("GET", "/api/v1/devices/{id}/members", None),
    ("DELETE", "/api/v1/devices/{id}/members/" + UID_A, None),
    ("PATCH", "/api/v1/devices/{id}", {"name": "hacked"}),
]


@pytest.mark.parametrize(("method", "path", "body"), OWNER_ONLY)
def test_member_forbidden_on_owner_routes(
    env: Env, auth_a: dict[str, str], auth_b: dict[str, str], method: str, path: str, body: Any
) -> None:
    dev = setup_owned(env, auth_a)
    assert join(env, auth_a, dev, auth_b).status_code == 201
    r = env.client.request(method, path.replace("{id}", dev.id), json=body, headers=auth_b)
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"


def test_member_can_read_and_control(env: Env, auth_a: dict[str, str], auth_b: dict[str, str]) -> None:
    dev = setup_owned(env, auth_a)
    s = join(env, auth_a, dev, auth_b).json()
    assert s["role"] == "member" and s["device_id"] == dev.id
    assert env.client.get(f"/api/v1/devices/{dev.id}/history", headers=auth_b).status_code == 200
    r = env.client.put(
        f"/api/v1/devices/{dev.id}/controls", json={"mode": "MANUAL", "fan": True, "mist": False}, headers=auth_b
    )
    assert r.status_code == 200
    assert [d["role"] for d in env.client.get("/api/v1/devices", headers=auth_b).json()["devices"]] == ["member"]


# ---------------------------------------------------------------- claim
def test_claim_happy_and_conflict_and_wrong_code(env: Env, auth_a: dict[str, str], auth_b: dict[str, str]) -> None:
    dev = env.provision()
    ghost = env.client.post(
        "/api/v1/devices/claim",
        json={"device_id": "NOPE-404", "claim_code": dev.claim, "name": "x", "room": "other"},
        headers=auth_a,
    )
    wrong = env.client.post(
        "/api/v1/devices/claim",
        json={"device_id": dev.id, "claim_code": "AAAA-BBBB-CCCC", "name": "x", "room": "other"},
        headers=auth_a,
    )
    assert ghost.status_code == wrong.status_code == 404 and ghost.json() == wrong.json()
    ok = env.claim(dev, auth_a, name="  Master bedroom ", room="bedroom")
    assert ok.status_code == 201
    s = ok.json()
    assert s["name"] == "Master bedroom" and s["role"] == "owner" and s["reading"] is None and s["online"] is False
    assert s["controls"]["mode"] == "SMART"
    again = env.claim(dev, auth_b)
    assert again.status_code == 409 and again.json()["error"]["code"] == "CONFLICT"
    # wrong code on an owned device must not reveal ownership
    probe = env.client.post(
        "/api/v1/devices/claim",
        json={"device_id": dev.id, "claim_code": "AAAA-BBBB-CCCC", "name": "x", "room": "other"},
        headers=auth_b,
    )
    assert probe.status_code == 404
    # code is accepted lower-case and without dashes
    dev2 = env.provision()
    r = env.client.post(
        "/api/v1/devices/claim",
        json={"device_id": dev2.id, "claim_code": dev2.claim.replace("-", "").lower(), "name": "K", "room": "kitchen"},
        headers=auth_b,
    )
    assert r.status_code == 201


@pytest.mark.parametrize(
    "body",
    [
        {"device_id": "PA", "claim_code": "AAAA-BBBB", "name": "x", "room": "other"},
        {"device_id": "PA-001", "claim_code": "AAAA-BBBB", "name": "", "room": "other"},
        {"device_id": "PA-001", "claim_code": "AAAA-BBBB", "name": "x" * 41, "room": "other"},
        {"device_id": "PA-001", "claim_code": "AAAA-BBBB", "name": "x", "room": "garage"},
        {"device_id": "PA-001", "claim_code": "AAAA-BBBB", "name": "x", "room": "other", "extra": 1},
        {"device_id": "PA-001", "claim_code": "AAAA-BBBB", "name": "bad\x07", "room": "other"},
        {"device_id": "PA-001", "name": "x", "room": "other"},
    ],
)
def test_claim_invalid(env: Env, auth_a: dict[str, str], body: dict[str, Any]) -> None:
    r = env.client.post("/api/v1/devices/claim", json=body, headers=auth_a)
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_INPUT"


def test_claim_and_join_share_five_per_minute_budget(env: Env, auth_a: dict[str, str]) -> None:
    body = {"device_id": "NOPE-404", "claim_code": "AAAA-BBBB-CCCC", "name": "x", "room": "other"}
    codes = [env.client.post("/api/v1/devices/claim", json=body, headers=auth_a).status_code for _ in range(3)]
    codes += [
        env.client.post("/api/v1/devices/join", json={"code": "ABCD2345"}, headers=auth_a).status_code for _ in range(3)
    ]
    assert codes == [404, 404, 404, 404, 404, 429]
    r = env.client.post("/api/v1/devices/join", json={"code": "ABCD2345"}, headers=auth_a)
    assert r.json()["error"]["code"] == "RATE_LIMITED" and "retry-after" in r.headers


def test_general_rate_limit_per_user(make_env: Any, auth_a: dict[str, str], auth_b: dict[str, str]) -> None:
    from pura_server.ratelimit import Limits

    env: Env = make_env(limits=Limits(user_per_min=4))
    codes = [env.client.get("/api/v1/devices", headers=auth_a).status_code for _ in range(6)]
    assert codes == [200] * 4 + [429] * 2
    assert env.client.get("/api/v1/devices", headers=auth_b).status_code == 200  # other user unaffected


# ---------------------------------------------------------------- share / join
def test_share_code_single_use_and_expiry(env: Env, auth_a: dict[str, str], auth_b: dict[str, str]) -> None:
    dev = setup_owned(env, auth_a)
    r = env.client.post(f"/api/v1/devices/{dev.id}/share", headers=auth_a)
    assert r.status_code == 201
    code, exp = r.json()["code"], r.json()["expires_at"]
    assert len(code) == 8 and exp == "2026-12-02T17:10:00Z"
    ok = env.client.post("/api/v1/devices/join", json={"code": code.lower()}, headers=auth_b)
    assert ok.status_code == 201
    again = env.client.post("/api/v1/devices/join", json={"code": code}, headers=auth_b)
    assert again.status_code == 404 and again.json()["error"]["code"] == "NOT_FOUND"

    code2 = env.client.post(f"/api/v1/devices/{dev.id}/share", headers=auth_a).json()["code"]
    assert code2 != code
    env.clock.advance(minutes=10, seconds=1)
    expired = env.client.post("/api/v1/devices/join", json={"code": code2}, headers=auth_b)
    assert expired.status_code == 404


def test_join_when_already_member_and_after_release(env: Env, auth_a: dict[str, str], auth_b: dict[str, str]) -> None:
    dev = setup_owned(env, auth_a)
    assert join(env, auth_a, dev, auth_b).status_code == 201
    assert join(env, auth_a, dev, auth_b).status_code == 201  # idempotent
    members = env.client.get(f"/api/v1/devices/{dev.id}/members", headers=auth_a).json()["members"]
    assert members == [{"uid": UID_A, "role": "owner"}, {"uid": UID_B, "role": "member"}]
    code = env.client.post(f"/api/v1/devices/{dev.id}/share", headers=auth_a).json()["code"]
    env.client.delete(f"/api/v1/devices/{dev.id}", headers=auth_a)  # owner releases
    assert env.client.post("/api/v1/devices/join", json={"code": code}, headers=auth_b).status_code == 404


@pytest.mark.parametrize("code", ["", "short", "waytoolongcode", "ABC!@#12", "ABCD234"])
def test_join_invalid(env: Env, auth_a: dict[str, str], code: str) -> None:
    r = env.client.post("/api/v1/devices/join", json={"code": code}, headers=auth_a)
    assert r.status_code == 400


# ---------------------------------------------------------------- members / patch / delete
def test_owner_removes_member(env: Env, auth_a: dict[str, str], auth_b: dict[str, str]) -> None:
    dev = setup_owned(env, auth_a)
    join(env, auth_a, dev, auth_b)
    assert env.client.delete(f"/api/v1/devices/{dev.id}/members/{UID_B}", headers=auth_a).status_code == 204
    assert env.client.get(f"/api/v1/devices/{dev.id}", headers=auth_b).status_code == 404
    assert env.client.delete(f"/api/v1/devices/{dev.id}/members/{UID_B}", headers=auth_a).status_code == 404
    r = env.client.delete(f"/api/v1/devices/{dev.id}/members/{UID_A}", headers=auth_a)
    assert r.status_code == 400  # owner cannot remove themselves


def test_patch_device(env: Env, auth_a: dict[str, str]) -> None:
    dev = setup_owned(env, auth_a)
    r = env.client.patch(f"/api/v1/devices/{dev.id}", json={"name": "Study"}, headers=auth_a)
    assert r.status_code == 200 and r.json()["name"] == "Study" and r.json()["room"] == "bedroom"
    r = env.client.patch(f"/api/v1/devices/{dev.id}", json={"room": "office"}, headers=auth_a)
    assert r.json()["room"] == "office" and r.json()["name"] == "Study"
    for bad in ({}, {"name": ""}, {"room": "garage"}, {"name": "ok", "owner": "me"}):
        assert env.client.patch(f"/api/v1/devices/{dev.id}", json=bad, headers=auth_a).status_code == 400


def test_member_leaves_and_owner_release_wipes_data(env: Env, auth_a: dict[str, str], auth_b: dict[str, str]) -> None:
    dev = setup_owned(env, auth_a)
    join(env, auth_a, dev, auth_b)
    env.post_reading(dev, 50, 70)
    assert env.client.delete(f"/api/v1/devices/{dev.id}", headers=auth_b).status_code == 204  # member leaves
    assert env.client.get(f"/api/v1/devices/{dev.id}", headers=auth_b).status_code == 404
    assert env.client.get(f"/api/v1/devices/{dev.id}", headers=auth_a).status_code == 200
    assert env.client.delete(f"/api/v1/devices/{dev.id}", headers=auth_a).status_code == 204  # owner releases
    assert env.client.get(f"/api/v1/devices/{dev.id}", headers=auth_a).status_code == 404
    # new owner starts clean and sees none of the old data
    assert env.claim(dev, auth_b, name="Fresh").status_code == 201
    s = env.client.get(f"/api/v1/devices/{dev.id}", headers=auth_b).json()
    assert s["reading"] is None and s["last_seen"] is None
    assert env.client.get(f"/api/v1/devices/{dev.id}/history?range=7d", headers=auth_b).json()["points"] == []


# ---------------------------------------------------------------- controls
@pytest.mark.parametrize(
    "body",
    [
        {"mode": "AUTO"},
        {"mode": "manual", "fan": False, "mist": False},
        {"mode": "MANUAL"},
        {"mode": "MANUAL", "fan": True},
        {"mode": "MANUAL", "mist": True},
        {"mode": "MANUAL", "fan": 1, "mist": False},
        {"mode": "MANUAL", "fan": "true", "mist": False},
        {"mode": "MANUAL", "fan": True, "mist": "yes"},
        {"mode": "MANUAL", "fan": True, "mist": False, "x": 1},
        {"mode": "MANUAL", "fan_level": 2, "fan": True, "mist": False},
        {"mode": "TURBO", "fan": True, "mist": False},
    ],
)
def test_controls_invalid(env: Env, auth_a: dict[str, str], body: dict[str, Any]) -> None:
    dev = setup_owned(env, auth_a)
    r = env.client.put(f"/api/v1/devices/{dev.id}/controls", json=body, headers=auth_a)
    assert r.status_code == 400 and r.json()["error"]["code"] == "INVALID_INPUT"


def test_controls_applied_to_next_ingest_reply(env: Env, auth_a: dict[str, str]) -> None:
    dev = setup_owned(env, auth_a)
    r = env.client.put(
        f"/api/v1/devices/{dev.id}/controls", json={"mode": "MANUAL", "fan": True, "mist": True}, headers=auth_a
    )
    assert r.json()["mode"] == "MANUAL" and r.json()["reason"] == "Set by you"
    assert env.post_reading(dev).json()["controls"] == {"mode": "MANUAL", "fan": True, "mist": True}


# ---------------------------------------------------------------- history
def test_history_ranges_and_bucketing(env: Env, auth_a: dict[str, str]) -> None:
    dev = setup_owned(env, auth_a)
    assert env.client.get(f"/api/v1/devices/{dev.id}/history?range=24h", headers=auth_a).json() == {
        "range": "24h",
        "bucket_s": 300,
        "points": [],
    }
    for i in range(10):
        env.post_reading(dev, 30 + i, 50, timestamp=ms(T0) - (9 - i) * 60_000, co2=500 + i, temperature=28, humidity=60)
    h1 = env.client.get(f"/api/v1/devices/{dev.id}/history?range=1h", headers=auth_a).json()
    assert h1["bucket_s"] == 60 and len(h1["points"]) == 10
    p = h1["points"][-1]
    assert p["pm25"] == 39.0 and p["aqi"] == 65 and p["co2_ppm"] == 509 and p["ts"].endswith("00Z")
    h24 = env.client.get(f"/api/v1/devices/{dev.id}/history?range=24h", headers=auth_a).json()
    assert h24["bucket_s"] == 300 and 2 <= len(h24["points"]) <= 3
    assert sum(1 for _ in h24["points"]) < 400
    h7 = env.client.get(f"/api/v1/devices/{dev.id}/history?range=7d", headers=auth_a).json()
    assert h7["bucket_s"] == 1800 and len(h7["points"]) <= 400
    # default range
    assert env.client.get(f"/api/v1/devices/{dev.id}/history", headers=auth_a).json()["range"] == "24h"
    env.clock.advance(hours=2)
    assert env.client.get(f"/api/v1/devices/{dev.id}/history?range=1h", headers=auth_a).json()["points"] == []


@pytest.mark.parametrize("rng", ["2h", "", "1H", "all"])
def test_history_invalid_range(env: Env, auth_a: dict[str, str], rng: str) -> None:
    dev = setup_owned(env, auth_a)
    r = env.client.get(f"/api/v1/devices/{dev.id}/history?range={rng}", headers=auth_a)
    assert r.status_code == 400 and r.json()["error"]["details"][0]["field"] == "range"


# ---------------------------------------------------------------- alerts / events API
def test_alert_prefs_roundtrip_and_validation(env: Env, auth_a: dict[str, str], auth_b: dict[str, str]) -> None:
    assert env.client.get("/api/v1/me/alerts", headers=auth_a).json() == {
        "enabled": True,
        "aqi_threshold": 150,
        "forecast_warnings": True,
        "offline": True,
    }
    new = {"enabled": False, "aqi_threshold": 200, "forecast_warnings": False, "offline": True}
    assert env.client.put("/api/v1/me/alerts", json=new, headers=auth_a).json() == new
    assert env.client.get("/api/v1/me/alerts", headers=auth_a).json() == new
    assert env.client.get("/api/v1/me/alerts", headers=auth_b).json()["aqi_threshold"] == 150  # per user
    for bad in (
        {**new, "aqi_threshold": 0},
        {**new, "aqi_threshold": 501},
        {**new, "enabled": "yes"},
        {"enabled": True},
        {**new, "z": 1},
    ):
        assert env.client.put("/api/v1/me/alerts", json=bad, headers=auth_a).status_code == 400


@pytest.mark.parametrize("limit", ["0", "201", "x", "-1"])
def test_events_limit_invalid(env: Env, auth_a: dict[str, str], limit: str) -> None:
    assert env.client.get(f"/api/v1/me/events?limit={limit}", headers=auth_a).status_code == 400


def test_events_isolated_between_users(env: Env, auth_a: dict[str, str], auth_b: dict[str, str]) -> None:
    dev = setup_owned(env, auth_a)
    env.post_reading(dev, 300, 400)  # AQI far above 150
    ev_a = env.client.get("/api/v1/me/events", headers=auth_a).json()["events"]
    assert any(e["type"] == "aqi_high" for e in ev_a)
    assert env.client.get("/api/v1/me/events", headers=auth_b).json() == {"events": []}


def test_devices_listed_in_creation_order(env: Env, auth_a: dict[str, str]) -> None:
    d1 = setup_owned(env, auth_a)
    env.clock.advance(minutes=1)
    d2 = setup_owned(env, auth_a)
    ids = [d["device_id"] for d in env.client.get("/api/v1/devices", headers=auth_a).json()["devices"]]
    assert ids == [d1.id, d2.id]
    assert env.clock() - timedelta(minutes=1) == T0


def test_push_token_register_replace_delete(env: Env, auth_a: dict[str, str], auth_b: dict[str, str]) -> None:
    url = "/api/v1/me/push-token"
    for t in ("t1", "t2", "t1"):
        assert env.client.put(url, json={"token": t, "platform": "android"}, headers=auth_a).status_code == 204
    assert env.store.get_push_tokens(UID_A) == ["t2", "t1"]  # no duplicates
    assert env.store.get_push_tokens(UID_B) == []
    assert env.client.request("DELETE", url, json={"token": "t2"}, headers=auth_a).status_code == 204
    assert env.store.get_push_tokens(UID_A) == ["t1"]
    assert env.client.delete(url, headers=auth_a).status_code == 204
    assert env.store.get_push_tokens(UID_A) == []
    for i in range(12):
        env.client.put(url, json={"token": f"x{i}", "platform": "android"}, headers=auth_a)
    assert len(env.store.get_push_tokens(UID_A)) == 10


@pytest.mark.parametrize(
    "body", [{}, {"token": ""}, {"token": "x" * 513}, {"token": "a", "platform": "ios"}, {"token": "a", "x": 1}]
)
def test_push_token_invalid(env: Env, auth_a: dict[str, str], body: dict[str, Any]) -> None:
    assert env.client.put("/api/v1/me/push-token", json=body, headers=auth_a).status_code == 400


def test_share_codes_capped_at_three_oldest_revoked(env: Env, auth_a: dict[str, str], auth_b: dict[str, str]) -> None:
    dev = setup_owned(env, auth_a)
    codes = []
    for _ in range(5):
        codes.append(env.client.post(f"/api/v1/devices/{dev.id}/share", headers=auth_a).json()["code"])
        env.clock.advance(seconds=1)
    assert env.client.post("/api/v1/devices/join", json={"code": codes[0]}, headers=auth_b).status_code == 404
    assert env.client.post("/api/v1/devices/join", json={"code": codes[4]}, headers=auth_b).status_code == 201


def test_join_cannot_resurrect_a_released_device(env: Env, auth_a: dict[str, str], auth_b: dict[str, str]) -> None:
    dev = setup_owned(env, auth_a)
    code = env.client.post(f"/api/v1/devices/{dev.id}/share", headers=auth_a).json()["code"]
    real = env.store.add_member

    def released_first(device_id: str, uid: str) -> Any:
        env.store.release_device(device_id, env.clock())  # owner releases right before the write
        return real(device_id, uid)

    env.store.add_member = released_first  # type: ignore[method-assign]
    r = env.client.post("/api/v1/devices/join", json={"code": code}, headers=auth_b)
    assert r.status_code == 404
    rec = env.store.get_device(dev.id)
    assert rec is not None and rec.member_uids == [] and rec.owner_uid is None


def test_failed_join_and_claim_throttled_per_ip_and_globally(
    make_env: Any, auth_a: dict[str, str], auth_b: dict[str, str]
) -> None:
    from pura_server.ratelimit import Limits

    env: Env = make_env(limits=Limits(claim_per_min=100, join_fail_ip_per_min=4, join_fail_global_per_min=6))
    body = {"code": "ABCD2345"}
    codes = [env.client.post("/api/v1/devices/join", json=body, headers=h).status_code for h in (auth_a, auth_b) * 3]
    # per-IP limit (4) is hit first even though the users differ
    assert codes == [404, 404, 404, 404, 429, 429]
    dev = env.provision()
    # a valid action is also gated while the IP is locked out
    assert env.claim(dev, auth_a).status_code == 429


def test_global_failed_guess_limit(make_env: Any, auth_a: dict[str, str]) -> None:
    from pura_server.ratelimit import Limits

    env: Env = make_env(limits=Limits(claim_per_min=100, join_fail_ip_per_min=100, join_fail_global_per_min=3))
    codes = [
        env.client.post("/api/v1/devices/join", json={"code": "ABCD2345"}, headers=auth_a).status_code for _ in range(5)
    ]
    assert codes == [404, 404, 404, 429, 429]


def test_bad_bearer_tokens_throttled_per_ip_but_valid_user_unaffected_elsewhere(
    make_env: Any, auth_a: dict[str, str]
) -> None:
    from pura_server.ratelimit import Limits

    env: Env = make_env(limits=Limits(auth_fail_per_min=3))
    bad = {"Authorization": "Bearer " + "z" * 30}
    codes = [env.client.get("/api/v1/devices", headers=bad).status_code for _ in range(5)]
    assert codes == [401, 401, 401, 429, 429]
    assert env.client.get("/api/v1/devices", headers={}).status_code == 429  # same IP, still locked
    # different peer address is unaffected
    from fastapi.testclient import TestClient

    other = TestClient(env.app, client=("10.9.9.9", 5000))
    assert other.get("/api/v1/devices", headers=auth_a).status_code == 200
