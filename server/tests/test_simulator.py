from __future__ import annotations

import math
import random
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import simulate_device as sd  # noqa: E402

T = datetime(2026, 11, 20, 4, 0, tzinfo=UTC)  # 09:30 IST: nobody home
FLAT = sd.Outdoor([60.0] * 24, [100.0] * 24, [30.0] * 24, [70.0] * 24, "flat")


def run(state: sd.RoomState, p: sd.RoomParams, seconds: int, **kw: Any) -> sd.RoomState:
    args: dict[str, Any] = {"fan": False, "mist": False, "persons": 0, "events": []}
    args.update(kw)
    t = T
    for _ in range(seconds // 5):
        t += timedelta(seconds=5)
        state = sd.step(state, p, 5.0, FLAT.at(t), args["fan"], args["mist"], args["persons"], args["events"], t)
    return state


def test_steady_state_matches_analytic_solution() -> None:
    p = sd.RoomParams()
    s = run(sd.RoomState(5.0, 5.0), p, 3600 * 40)
    assert s.pm25 == pytest.approx(p.ach * p.pen25 * 60 / (p.ach + p.kd25), rel=1e-3)
    assert s.pm10 == pytest.approx(p.ach * p.pen10 * 100 / (p.ach + p.kd10), rel=1e-3)
    assert s.co2 == pytest.approx(sd.CO2_OUT, abs=0.5)


def test_fan_decay_rate_is_ach_plus_deposition_plus_cadr() -> None:
    p = sd.RoomParams()
    start = sd.RoomState(200.0, 0.0)
    out = {"pm25": 0.0, "pm10": 0.0, "temp": 30.0, "rh": 70.0}
    s = sd.step(start, p, 600.0, out, True, False, 0, [], T)
    rate = p.ach + p.kd25 + p.cadr_m3h / p.volume_m3 * p.eff25
    assert s.pm25 == pytest.approx(200.0 * math.exp(-rate * 600 / 3600), rel=1e-9)
    nofan = sd.step(start, p, 600.0, out, False, False, 0, [], T)
    assert s.pm25 < nofan.pm25 / 2  # the purifier matters


def test_step_is_exact_regardless_of_substeps() -> None:
    p = sd.RoomParams()
    out = FLAT.at(T)
    a = sd.step(sd.RoomState(90, 120), p, 600.0, out, True, True, 2, [], T)
    b = sd.RoomState(90, 120)
    for _ in range(120):
        b = sd.step(b, p, 5.0, out, True, True, 2, [], T)
    assert a.pm25 == pytest.approx(b.pm25, rel=1e-9) and a.co2 == pytest.approx(b.co2, rel=1e-9)


def test_mass_conservation_in_a_sealed_room() -> None:
    p = sd.RoomParams(ach=0.0, kd25=0.0, kd10=0.0)
    ev = sd.Event("cooking", T, 10)
    out = {"pm25": 0.0, "pm10": 0.0, "temp": 30.0, "rh": 70.0}
    s = sd.RoomState(0.0, 0.0)
    t = T
    for _ in range(120):  # 10 min
        t += timedelta(seconds=5)
        s = sd.step(s, p, 5.0, out, False, False, 0, [ev], t - timedelta(seconds=1))
    emitted_ug = sd.Event.RATES["cooking"][0] * 600
    assert s.pm25 * p.volume_m3 == pytest.approx(emitted_ug, rel=1e-6)
    assert s.pm10 * p.volume_m3 == pytest.approx(sd.Event.RATES["cooking"][1] * 600, rel=1e-6)


def test_events_raise_the_right_pollutant_and_fan_clears_them() -> None:
    p = sd.RoomParams()
    base = sd.RoomState(30.0, 40.0)
    quiet = run(base, p, 300)
    dust = run(base, p, 300, events=[sd.Event("dust", T, 5)])
    smoke = run(base, p, 300, events=[sd.Event("smoke", T, 5)])
    assert dust.pm10 - quiet.pm10 > 5 * (dust.pm25 - quiet.pm25)  # dust is coarse
    assert smoke.pm25 > quiet.pm25 + 5 and smoke.pm10 - quiet.pm10 < 1.5 * (smoke.pm25 - quiet.pm25)
    cook = run(base, p, 1200, events=[sd.Event("cooking", T, 20)])
    cook_fan = run(base, p, 1200, events=[sd.Event("cooking", T, 20)], fan=True)
    assert cook.pm25 > 100 and cook_fan.pm25 < cook.pm25 * 0.5
    assert cook.co2 > base.co2  # gas stove


def test_occupancy_co2_rise_rate() -> None:
    p = sd.RoomParams(ach=0.0)
    s = run(sd.RoomState(0, 0, co2=500.0), p, 3600, persons=2)
    assert s.co2 == pytest.approx(500 + 2 * sd.CO2_PPM_PER_H_PER_PERSON, rel=1e-6)
    assert sd.persons_home(3.0) == 2 and sd.persons_home(10.0) == 0 and sd.persons_home(13.0) == 1


def test_mist_adds_humidity_and_settles_dust() -> None:
    p = sd.RoomParams()
    a = run(sd.RoomState(30, 80), p, 1800)
    b = run(sd.RoomState(30, 80), p, 1800, mist=True)
    assert b.rh > a.rh and b.pm10 < a.pm10


def test_sensors_noise_quantisation_and_warmup() -> None:
    st = sd.RoomState(50.0, 90.0, co2=900.0)
    a = sd.sense(st, random.Random(3))
    assert a == sd.sense(st, random.Random(3))  # deterministic
    assert isinstance(a["pm25"], int) and a["pm1"] <= a["pm25"] <= a["pm10"]
    assert 250 <= a["co2"] <= 10000 and 0 <= a["mq135_raw"] <= 4095
    w = sd.sense(st, random.Random(3), warming_up=True)
    assert (w["pm1"], w["pm25"], w["pm10"], w["co2"]) == (0, 0, 0, 0)


def test_event_schedule_is_seeded_and_local() -> None:
    day = sd.local_midnight(T)
    a = sd.daily_events(day, random.Random("x"))
    assert a == sd.daily_events(day, random.Random("x")) and a != sd.daily_events(day, random.Random("y"))
    assert [e.kind for e in a] == ["smoke", "cooking", "dust", "cooking", "cooking"]
    dinner = a[-1].start + sd.IST
    assert 19.0 <= dinner.hour + dinner.minute / 60 <= 20.0 and dinner.date() == (day + sd.IST).date()
    assert sd.local_midnight(datetime(2026, 11, 20, 20, 0, tzinfo=UTC)) == datetime(2026, 11, 20, 18, 30, tzinfo=UTC)


def test_outdoor_loader_from_real_data_and_interpolation() -> None:
    if not sd.DATA_DIR.exists():
        pytest.skip("outdoor data not present")
    o = sd.load_outdoor(None)
    assert len(o.pm25) == 24 and all(v > 0 for v in o.pm25) and 15 < sum(o.temp) / 24 < 38
    assert o.date and sd.load_outdoor(o.date).pm25 == o.pm25
    mid = FLAT.at(T)
    assert mid["pm25"] == 60.0
    ramp = sd.Outdoor(list(range(24)), [0.0] * 24, [0.0] * 24, [0.0] * 24)
    assert ramp.at(datetime(2026, 1, 1, 3, 30, tzinfo=UTC))["pm25"] == pytest.approx(3.5)
    assert ramp.at(datetime(2026, 1, 1, 23, 30, tzinfo=UTC))["pm25"] == pytest.approx(11.5)  # wraps to hour 0


def test_outdoor_loader_errors(tmp_path: Path) -> None:
    (tmp_path / "openaq_mumbai.csv").write_text("timestamp_utc,parameter,value\n2026-01-01 00:00:00+00:00,pm25,10\n")
    (tmp_path / "openmeteo_weather.csv").write_text("timestamp_utc,temperature_2m,relative_humidity_2m\n")
    with pytest.raises(SystemExit):
        sd.load_outdoor(None, tmp_path)
    with pytest.raises(SystemExit):
        sd.load_outdoor("2026-01-01", tmp_path)


class FakePoster:
    def __init__(self, fan_after: int = 3, fail: list[int] | None = None) -> None:
        self.bodies: list[dict[str, Any]] = []
        self.fail = list(fail or [])
        self.fan_after = fan_after

    def __call__(self, body: dict[str, Any]) -> tuple[int, dict[str, Any], float]:
        if self.fail:
            code = self.fail.pop(0)
            return code, {"error": {"message": "nope"}}, 0.01
        self.bodies.append(body)
        fan = len(self.bodies) >= self.fan_after
        return 202, {"controls": {"mode": "SMART", "fan": fan, "mist": False}}, 0.0


def make_sim(poster: FakePoster, seed: int = 1) -> sd.Simulator:
    return sd.Simulator(FLAT, poster, seed, sleep=lambda s: None, log=lambda m: None)


def test_server_fan_state_is_applied_to_physics() -> None:
    p = FakePoster(fan_after=3)
    sim = make_sim(p)
    sim.state = sd.RoomState(150.0, 150.0)
    clock = [T]
    sim.live(T, 300, None, 0, lambda: clock[0])
    pm = [b["pm25"] for b in p.bodies]
    assert sim.fan is True and len(pm) == 60
    assert pm[-1] < pm[0] * 0.75  # once the server turned the fan on the room cleans up


def test_backfill_is_chronological_in_the_past_and_capped() -> None:
    p = FakePoster()
    sim = make_sim(p)
    now = datetime.now(UTC)
    n = sim.backfill(now, 99, 600.0, 0.0)  # capped to 23 h
    ts = [b["timestamp"] for b in p.bodies]
    assert n == len(ts) == 23 * 6 and ts == sorted(ts) and ts[-1] < now.timestamp() * 1000
    assert now.timestamp() * 1000 - ts[0] <= 23 * 3600_000 + 1000
    assert [b["sequence"] for b in p.bodies] == list(range(n))


def test_live_warmup_and_event_injection() -> None:
    p = FakePoster(fan_after=10**6)
    sim = make_sim(p)
    sim.live(T, 600, "dust", 2, lambda: T)
    assert [b["pm25"] for b in p.bodies[:2]] == [0, 0] and p.bodies[2]["pm25"] >= 0
    assert max(b["pm10"] for b in p.bodies) > p.bodies[2]["pm10"] + 20  # dust shows up in PM10


def test_deterministic_with_seed() -> None:
    def go(seed: int) -> list[dict[str, Any]]:
        p = FakePoster()
        make_sim(p, seed).live(T, 300, "cooking", 0, lambda: T)
        return p.bodies

    assert go(5) == go(5) and go(5) != go(6)


def test_retry_on_429_and_stop_on_401() -> None:
    p = FakePoster(fail=[429, 0, 429])
    sim = make_sim(p)
    assert sim.post(T) is True and len(p.bodies) == 1
    bad = FakePoster(fail=[401])
    assert make_sim(bad).post(T) is False and bad.bodies == []
    never = FakePoster(fail=[503] * 20)
    assert make_sim(never).post(T) is False


def test_main_requires_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PURA_DEVICE_KEY", raising=False)
    assert sd.main(["--device-id", "PA-1"]) == 2


def test_end_to_end_against_the_real_app(make_env: Any, auth_a: dict[str, str]) -> None:
    from tests.conftest import Env, make_settings

    env: Env = make_env(settings=make_settings(Path(env_tmp := env_tmpdir()), allow_simulator=True))
    dev = env.provision(source="simulator")
    assert env.claim(dev, auth_a).status_code == 201

    def poster(body: dict[str, Any]) -> tuple[int, dict[str, Any], float]:
        r = env.client.post(f"/api/v1/devices/{dev.id}/readings", json=body, headers={"X-Device-Key": dev.key})
        return r.status_code, r.json(), 0.0

    assert env_tmp
    sim = sd.Simulator(FLAT, poster, 2, sleep=lambda s: None, log=lambda m: None)
    start = env.clock()
    sim.live(start, 120, "cooking", 2, lambda: start)
    s = env.client.get(f"/api/v1/devices/{dev.id}", headers=auth_a).json()
    assert s["source"] == "simulator" and s["reading"] is not None and s["aqi"] is not None


def env_tmpdir() -> str:
    import tempfile

    return tempfile.mkdtemp()
