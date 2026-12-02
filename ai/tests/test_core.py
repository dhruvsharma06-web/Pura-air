import math
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pura_ai import dalton, features as F  # noqa: E402
from pura_ai.aqi import naqi  # noqa: E402
from pura_ai.runtime import Engine, decide, eta, frame  # noqa: E402

MODELS = Path(__file__).resolve().parents[1] / "models"
NOW = datetime(2026, 12, 2, 14, 0, tzinfo=timezone.utc)


def rows(minutes, pm=lambda i: 20.0, every=5, **extra):
    n = minutes * 60 // every
    return [{"ts": NOW - timedelta(seconds=every * (n - 1 - i)), "pm1": pm(i) * .6, "pm25": pm(i), "pm10": pm(i) * 1.4,
             "temperature_c": 28.0, "humidity_pct": 60.0, "co2_ppm": 600.0, "gas_raw": 1800, "fan": False, "mist": False, **extra} for i in range(n)]


# ---------------------------------------------------------------- AQI

@pytest.mark.parametrize("pm,want", [(0, 0), (30, 50), (60, 100), (90, 200), (120, 300), (250, 400), (380, 500), (2000, 500)])
def test_cpcb_edges(pm, want):
    assert naqi(pm)["value"] == want


def test_no_gaps_and_monotone():
    v = [naqi(x / 20)["value"] for x in range(0, 10000)]
    assert all(b >= a for a, b in zip(v, v[1:])) and all(b - a <= 1 for a, b in zip(v, v[1:]))


def test_pm10_can_dominate():
    assert naqi(20, 300)["dominant"] == "pm10"


def test_nan_rejected():
    with pytest.raises(ValueError):
        naqi(float("nan"))


# ----------------------------------------------------------- features

def grid(n=300, seed=0):
    r = np.random.default_rng(seed)
    i = pd.date_range("2026-01-05 08:00", periods=n, freq="1min")
    p = 30 + np.cumsum(r.normal(0, 1, n)).clip(-25, 60)
    return F.regular(pd.DataFrame({"pm1": p * .6, "pm25": p, "pm10": p * 1.5, "temperature_c": 27 + r.normal(0, .1, n),
                                   "humidity_pct": 60 + r.normal(0, .5, n), "co2_ppm": 600 + r.normal(0, 10, n)}, index=i))


def test_features_never_look_ahead():
    a = grid(); b = a.copy(); b.iloc[200:] = 999.0
    fa, fb = F.build(a).iloc[:200], F.build(b).iloc[:200]
    pd.testing.assert_frame_equal(fa, fb)


def test_live_window_matches_training():
    """180 live minutes must give the same features as the full history."""
    a = grid(600)
    full = F.build(a).iloc[-1]; live = F.build(a.iloc[-F.MAX_HISTORY:]).iloc[-1]
    skip = {"rise_run"}
    for c in full.index:
        if c in skip or (math.isnan(full[c]) and math.isnan(live[c])):
            continue
        assert live[c] == pytest.approx(full[c], rel=2e-2, abs=5e-2), c


def test_every_feature_has_a_lookback():
    for c in F.build(grid()).columns:
        assert 1 <= F.lookback(c) <= F.MAX_HISTORY, c


def test_targets_need_real_minutes():
    a = grid(120); a.iloc[60:70, a.columns.get_loc("pm25")] = np.nan
    assert F.targets(a)[10].iloc[50:60].isna().all()


# ------------------------------------------------------------- labels

@pytest.mark.parametrize("text,want", [("frying fish", "cooking"), ("making tea", "cooking"), ("lighting dhup stick", "smoke"),
                                       ("dhup stick complete", None), ("rice complete", None), ("sweeping house", "dust"),
                                       ("turn off mosquito repellent", None), ("dining fan off", None), ("eating rice", None), ("washing dishes", None)])
def test_diary_labels(text, want):
    assert dalton.classify(text) == want


def test_splits_do_not_overlap():
    assert not (set(dalton.TEST_SITES) & set(dalton.VALID_SITES)) and not (set(dalton.TEST_SITES) & set(dalton.CALIB_SITES)) and not (set(dalton.VALID_SITES) & set(dalton.CALIB_SITES))


# ------------------------------------------------------------ control

def parts(pm, points=None, trend="steady", hum=60):
    fc = {"trend": trend, "points": [{"horizon_min": h, "pm25": v} for h, v in zip((10, 30, 60), points or (pm,) * 3)]}
    return {"reading": {"pm25": pm, "humidity_pct": hum}, "forecast": fc, "now": "2026-12-02T14:00:00Z"}


OLD = {"fan": False, "mist": False, "updated_at": "2026-12-02T12:00:00Z"}
RUN = {"fan": True, "mist": False, "updated_at": "2026-12-02T12:00:00Z"}


def test_dirty_air_turns_fan_on():
    assert decide(parts(80), OLD)["fan"]


def test_fan_starts_before_the_rise():
    out = decide(parts(22, (35, 55, 60), "rising"), OLD)
    assert out["fan"] and "early" in out["reason"]


def test_clean_air_rests():
    assert not decide(parts(10), OLD)["fan"]


def test_hysteresis_holds_then_stops():
    assert decide(parts(27), RUN)["fan"]
    assert not decide(parts(12), RUN)["fan"]


def test_minimum_run_time():
    assert decide(parts(12), {**RUN, "updated_at": "2026-12-02T13:57:00Z"})["fan"]


def test_never_mists_dirty_air():
    assert not decide(parts(90, hum=25), OLD)["mist"]
    assert decide(parts(12, hum=25), OLD)["mist"]
    assert not decide(parts(12, hum=70), OLD)["mist"]


def test_missing_pm_fails_safe():
    assert decide({"reading": {"pm25": None}}, OLD)["fan"]


def test_no_chatter_on_a_noisy_boundary():
    r = np.random.default_rng(1); prev = dict(OLD); flips = 0
    for i in range(720):
        t = NOW + timedelta(seconds=5 * i)
        p = parts(35 + r.normal(0, 4)); p["now"] = t.isoformat()
        o = decide(p, prev)
        if o["fan"] != prev["fan"]:
            flips += 1; prev = {"fan": o["fan"], "mist": False, "updated_at": t.isoformat()}
    assert flips <= 2


def test_eta():
    pts = [{"horizon_min": 10, "aqi": 100}, {"horizon_min": 30, "aqi": 200}, {"horizon_min": 60, "aqi": 250}]
    assert eta(pts, 80, 150) == 20 and eta(pts, 160, 150) == 0 and eta(pts, 80, 400) is None


# ------------------------------------------------------------- engine

needs_model = pytest.mark.skipif(not (MODELS / "fc_meta.json").exists(), reason="models not trained")


@pytest.fixture(scope="module")
def engine():
    return Engine.load(MODELS)


@needs_model
def test_too_little_data_gives_no_forecast(engine):
    out = engine.infer(rows(5), NOW)
    assert out["forecast"] is None and out["aqi"]["value"] >= 0


@needs_model
@pytest.mark.parametrize("minutes", [20, 25, 45, 90, 180])
def test_forecast_shape_at_any_history(engine, minutes):
    f = engine.infer(rows(minutes), NOW)["forecast"]
    assert [p["horizon_min"] for p in f["points"]] == [10, 30, 60]
    for p in f["points"]:
        assert 0 <= p["pm25_low"] <= p["pm25"] <= p["pm25_high"] <= 999 and 0 <= p["aqi"] <= 500


@needs_model
def test_steady_room_stays_steady(engine):
    f = engine.infer(rows(180), NOW)["forecast"]
    assert f["trend"] == "steady" and abs(f["points"][0]["pm25"] - 20) < 6


@needs_model
def test_survives_missing_sensors_spikes_and_bad_clock(engine):
    h = rows(120)
    for i, x in enumerate(h):
        if i % 3 == 0: x["co2_ppm"] = None
        if i % 5 == 0: x["temperature_c"] = None
    h[-1]["pm25"] = 999.0; h[-1]["pm10"] = 999.0
    h.append(dict(h[-2]))
    out = engine.infer(sorted(h, key=lambda r: r["ts"]), NOW)
    assert out["forecast"] is not None
    bare = [{"ts": r["ts"], "pm25": 30.0, "pm10": 50.0} for r in rows(60)]
    assert engine.infer(bare, NOW)["forecast"] is not None


@needs_model
def test_quiet_air_is_not_given_a_cause(engine):
    c = engine.infer(rows(120), NOW)["cause"]
    assert c["label"] == "normal" and abs(sum(c["probabilities"].values()) - 1) < .02


@needs_model
def test_fast_enough(engine):
    import time
    h = rows(180); engine.infer(h, NOW); t = time.time()
    for _ in range(5): engine.infer(h, NOW)
    assert (time.time() - t) / 5 < 1.0


def test_frame_uses_india_clock():
    assert frame(rows(30), NOW).index[-1].hour == 19


def test_bad_clocks_are_dropped():
    h = rows(30)
    h.insert(0, {**h[0], "ts": datetime(1970, 1, 1, tzinfo=timezone.utc)})
    h.append({**h[-1], "ts": NOW + timedelta(days=400)})
    r = frame(h, NOW)
    assert len(r) <= F.MAX_HISTORY + 6 and r["pm25"].notna().sum() >= 29


def test_warm_up_zeros_are_not_clean_air():
    h = rows(30)
    for x in h[-60:]: x["pm1"] = x["pm25"] = x["pm10"] = 0.0
    assert not (frame(h, NOW)["pm25"] == 0).any()


@needs_model
def test_quiet_device_and_missing_values(engine):
    assert engine.infer(rows(60), NOW + timedelta(minutes=30))["forecast"] is None
    h = rows(60); h[-1]["pm25"] = None
    assert engine.infer(h, NOW)["aqi"] is None
