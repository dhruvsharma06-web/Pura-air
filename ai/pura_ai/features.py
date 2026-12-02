"""Causal features on a 1-minute grid. Training and live inference both call
`build`, so a feature can never mean two different things.

Only sensors a home purifier has are used: PM1, PM2.5, PM10, temperature,
humidity and CO2. Everything at row t uses rows <= t.
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

CHANNELS = ["pm1", "pm25", "pm10", "temperature_c", "humidity_pct", "co2_ppm"]
WARMUP_MIN = 20          # minutes of data needed before we predict
HORIZONS = (10, 30, 60)
MAX_HISTORY = 180        # the server never sends more


def regular(df: pd.DataFrame, max_gap: int = 5) -> pd.DataFrame:
    """Minute grid. Short holes are forward-filled (past only), long ones stay NaN."""
    df = df[CHANNELS].astype("float64").sort_index()
    df = df.resample("1min").mean()
    return df.ffill(limit=max_gap)


def smooth(pm25: pd.Series) -> pd.Series:
    return pm25.rolling(5, min_periods=3).mean()


def build(df: pd.DataFrame) -> pd.DataFrame:
    """`df` is the output of `regular`."""
    out: dict[str, pd.Series] = {}
    lg = {c: np.log1p(df[c].clip(lower=0)) for c in ("pm1", "pm25", "pm10")}
    pm = lg["pm25"]
    sm = np.log1p(smooth(df["pm25"]))
    out["pm_now"] = pm
    out["pm_s5"] = sm
    for k in (1, 2, 3, 5, 8, 12, 20, 30, 45, 60, 90, 120):
        out[f"pm_d{k}"] = pm - pm.shift(k)
    for w in (5, 10, 20, 30, 60, 120):
        r = pm.rolling(w, min_periods=max(3, int(w * .7)))
        out[f"pm_mean{w}"] = pm - r.mean()
        out[f"pm_std{w}"] = r.std()
        out[f"pm_max{w}"] = r.max() - pm
        out[f"pm_min{w}"] = pm - r.min()
    out["pm_accel"] = (pm - pm.shift(5)) - (pm.shift(5) - pm.shift(10))
    out["pm_slope3v10"] = (pm - pm.shift(3)) / 3 - (pm - pm.shift(10)) / 10
    base = df["pm25"].rolling(180, min_periods=120).quantile(0.1)
    out["pm_over_base"] = pm - np.log1p(base)
    # How long the current rise has lasted, in minutes (capped).
    rising = (sm.diff() > 0).astype(float)
    grp = (rising == 0).cumsum()
    out["rise_run"] = rising.groupby(grp).cumsum().clip(upper=60)
    # Size mix says what kind of particle it is: smoke is fine, dust is coarse.
    eps = 1.0
    f1 = (df["pm1"] + eps) / (df["pm25"] + eps)
    f2 = (df["pm25"] + eps) / (df["pm10"] + eps)
    out["fine1"], out["fine2"] = f1, f2
    for w in (15, 60):
        out[f"fine1_d{w}"] = f1 - f1.rolling(w, min_periods=5).mean()
        out[f"fine2_d{w}"] = f2 - f2.rolling(w, min_periods=5).mean()
    out["coarse"] = np.log1p((df["pm10"] - df["pm25"]).clip(lower=0))
    out["coarse_d10"] = out["coarse"] - out["coarse"].shift(10)
    out["coarse_d30"] = out["coarse"] - out["coarse"].shift(30)
    # CO2, temperature and humidity move with people, burners and steam.
    co2 = np.log(df["co2_ppm"].clip(lower=250))
    for k in (5, 15, 30, 60):
        out[f"co2_d{k}"] = co2 - co2.shift(k)
    out["co2"] = co2
    for c, n in (("temperature_c", "t"), ("humidity_pct", "h")):
        for k in (5, 15, 30, 60):
            out[f"{n}_d{k}"] = df[c] - df[c].shift(k)
        out[f"{n}_dev60"] = df[c] - df[c].rolling(60, min_periods=15).mean()
    out["temp"], out["hum"] = df["temperature_c"], df["humidity_pct"]
    # Correlated rise: burner on means PM, heat and steam together.
    out["pm_t_15"] = out["pm_d20"] * out["t_d15"]
    out["pm_h_15"] = out["pm_d20"] * out["h_d15"]
    ist = df.index
    hour = ist.hour + ist.minute / 60
    out["hr_sin"] = pd.Series(np.sin(2 * np.pi * hour / 24), index=df.index)
    out["hr_cos"] = pd.Series(np.cos(2 * np.pi * hour / 24), index=df.index)
    f = pd.DataFrame(out, index=df.index).astype("float32")
    return f.replace([np.inf, -np.inf], np.nan)


def lookback(name: str) -> int:
    """Minutes of history a feature needs. Shorter history -> NaN, in training
    and live alike, so the model has met every kind of gap it will see."""
    fixed = {"pm_now": 1, "pm_s5": 5, "pm_accel": 15, "pm_slope3v10": 10, "pm_over_base": 120, "rise_run": 20,
             "fine1": 1, "fine2": 1, "coarse": 1, "co2": 1, "temp": 1, "hum": 1, "hr_sin": 1, "hr_cos": 1,
             "pm_t_15": 20, "pm_h_15": 20}
    if name in fixed:
        return fixed[name]
    digits = int(re.search(r"(\d+)$", name).group(1))
    return digits


def available(df: pd.DataFrame) -> pd.Series:
    """Minutes since the last long outage, capped at MAX_HISTORY."""
    have = df["pm25"].notna()
    run = have.groupby((~have).cumsum()).cumsum()
    return run.clip(upper=MAX_HISTORY)


def mask_short(x: pd.DataFrame, minutes: np.ndarray) -> pd.DataFrame:
    """Blank every feature that needs more history than each row has."""
    x = x.copy()
    for c in x.columns:
        need = lookback(c)
        if need > WARMUP_MIN:
            x[c] = x[c].where(minutes >= need * .95)
    return x


def usable(df: pd.DataFrame) -> pd.Series:
    """Rows with a reading now and enough recent history."""
    have = df["pm25"].notna()
    return have & (have.rolling(WARMUP_MIN, min_periods=1).sum() >= WARMUP_MIN * 0.75)


def targets(df: pd.DataFrame) -> pd.DataFrame:
    """5-minute mean PM2.5 centred on t+h. Needs 4 of 5 real minutes."""
    raw = df["pm25"]
    c = raw.rolling(5, center=True, min_periods=4).mean()
    return pd.DataFrame({h: c.shift(-h) for h in HORIZONS}, index=df.index)
