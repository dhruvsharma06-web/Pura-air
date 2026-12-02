from tests.conftest import Env


def test_health_and_ready(env: Env) -> None:
    assert env.client.get("/health").json() == {"ok": True}
    r = env.client.get("/ready").json()
    assert r["ok"] is True and r["store"] == "sqlite" and r["models"]["forecast"] == "mock"
