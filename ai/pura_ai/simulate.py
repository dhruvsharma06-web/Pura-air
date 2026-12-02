"""Mumbai rooms, minute by minute, driven by real Mumbai station air and weather.

A one-zone mass balance: outdoor air leaks in, particles settle, the purifier
filters, people breathe, and events (cooking, incense, sweeping) add particles.
Event strengths and decay rates are drawn from wide ranges in the indoor-air
literature, so simulated rooms vary as much as real ones. Simulated rows are
used only to train; every headline score comes from real, unseen homes.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

RAW = Path(__file__).resolve().parents[1] / "data" / "raw" / "mumbai"
IST = pd.Timedelta(hours=5, minutes=30)


def outdoor() -> pd.DataFrame:
    """Hourly real station PM and weather on an IST clock (naive)."""
    a = pd.read_csv(RAW / "openaq_mumbai.csv", parse_dates=["timestamp_utc"])
    a["ts"] = a["timestamp_utc"].dt.tz_localize(None) + IST
    p = (a.groupby([pd.Grouper(key="ts", freq="1h"), "parameter"])["value"].median().unstack())
    w = pd.read_csv(RAW / "openmeteo_weather.csv", parse_dates=["timestamp_utc"])
    w.index = w["timestamp_utc"].dt.tz_localize(None).dt.floor("h") + pd.Timedelta(hours=5)
    d = p.join(w[["temperature_2m", "relative_humidity_2m"]], how="inner")
    d["pm10"] = d["pm10"].fillna(d["pm25"] * 1.9)
    d = d.rename(columns={"temperature_2m": "t_out", "relative_humidity_2m": "h_out"})
    return d[["pm25", "pm10", "t_out", "h_out"]].interpolate(limit=3)


@dataclass
class Room:
    volume: float          # m3
    ach_closed: float      # air changes per hour, shut
    ach_open: float
    penetration: float
    settle_fine: float     # per hour
    settle_coarse: float
    cadr: float            # m3/h with the fan on, 0 = no purifier
    people: int
    cook_scale: float
    near_kitchen: float    # share of cooking emission that reaches this sensor
    noise: float

    @staticmethod
    def draw(r: np.random.Generator) -> "Room":
        return Room(volume=r.uniform(22, 75), ach_closed=r.uniform(.25, .9), ach_open=r.uniform(1.5, 6.5),
                    penetration=r.uniform(.6, .95), settle_fine=r.uniform(.08, .35), settle_coarse=r.uniform(.8, 2.6),
                    cadr=0.0 if r.random() < .35 else r.uniform(60, 190), people=int(r.integers(1, 5)),
                    cook_scale=r.lognormal(0, .5), near_kitchen=r.choice([1.0, r.uniform(.15, .6)]), noise=r.uniform(.015, .06))


def _bump(n: int, start: int, dur: int, shape: np.ndarray, level: float) -> None:
    e = min(n, start + dur)
    if 0 <= start < n:
        shape[start:e] += level


def simulate(days: int, start: pd.Timestamp, seed: int, out: pd.DataFrame | None = None) -> pd.DataFrame:
    """Minute rows: sensor channels, fan, label."""
    r = np.random.default_rng(seed)
    out = outdoor() if out is None else out
    room = Room.draw(r)
    idx = pd.date_range(start, periods=days * 1440, freq="1min")
    n = len(idx)
    o = out.reindex(out.index.union(idx)).interpolate("time").reindex(idx)
    if o["pm25"].isna().any():
        raise ValueError("no outdoor data for this window")
    # Street-level wiggle on top of the hourly station mean.
    ar = np.zeros(n); e = r.normal(0, .035, n)
    for i in range(1, n): ar[i] = .965 * ar[i - 1] + e[i]
    out25 = o["pm25"].to_numpy() * np.exp(ar - .04)
    out10 = np.maximum(o["pm10"].to_numpy() * np.exp(ar - .04), out25 * 1.15)
    hour = (idx.hour + idx.minute / 60).to_numpy()
    # Windows: longer open by day, weather and habit dependent.
    opened = np.zeros(n, bool); p_open = r.uniform(.15, .75)
    i = 0
    while i < n:
        d = int(r.gamma(2, 70)) + 15
        day = 7 <= hour[i] <= 22
        opened[i:i + d] = r.random() < (p_open if day else p_open * .45)
        i += d
    ach = np.where(opened, room.ach_open, room.ach_closed) * np.exp(r.normal(0, .12) + .25 * ar)

    fine = np.zeros(n); coarse = np.zeros(n); heat = np.zeros(n); steam = np.zeros(n); burn_co2 = np.zeros(n)
    label = np.full(n, "normal", dtype=object)

    def mark(s, d, name):
        e_ = min(n, s + d)
        if 0 <= s < n:
            seg = label[s:e_]; seg[seg == "normal"] = name

    for day in range(days):
        b = day * 1440
        for centre, prob, dur_lo, dur_hi in ((8.2, .85, 12, 40), (12.8, .75, 20, 55), (17.2, .5, 6, 16), (20.1, .9, 20, 60)):
            if r.random() < prob:
                s = b + int((centre + r.normal(0, .55)) * 60); d = int(r.integers(dur_lo, dur_hi))
                rate = room.cook_scale * room.near_kitchen * r.lognormal(np.log(1.6), .8)   # mg/min of PM2.5
                prof = np.minimum(1, np.arange(d) / max(3, d * r.uniform(.15, .5))) * r.gamma(6, 1 / 6, d)
                m = max(0, min(d, n - s)) if s >= 0 else 0
                if m:
                    fine[s:s + m] += rate * prof[:m]; coarse[s:s + m] += rate * prof[:m] * r.uniform(.08, .35)
                    heat[s:s + m] += r.uniform(.4, 1.6) * room.near_kitchen; steam[s:s + m] += r.uniform(1, 7) * room.near_kitchen
                    burn_co2[s:s + m] += r.uniform(2, 9) * room.near_kitchen
                    mark(s, m + 12, "cooking")
        if r.random() < .45:
            s = b + int((r.choice([7.4, 19.2]) + r.normal(0, .5)) * 60); d = int(r.integers(22, 60))
            m = max(0, min(d, n - s)) if s >= 0 else 0
            if m:
                fine[s:s + m] += r.lognormal(np.log(.9), .55) * r.gamma(20, 1 / 20, m); coarse[s:s + m] += .03
                mark(s, m + 8, "smoke")
        if r.random() < .5:
            s = b + int((r.normal(10.2, 1.1)) * 60); d = int(r.integers(6, 22))
            m = max(0, min(d, n - s)) if s >= 0 else 0
            if m:
                k = r.lognormal(np.log(1.2), .6)
                coarse[s:s + m] += k * r.gamma(2, .5, m); fine[s:s + m] += k * .12 * r.gamma(2, .5, m)
                mark(s, m + 8, "dust")
    # People: mostly home at night, half the day out.
    home = np.zeros(n); lvl = room.people
    i = 0
    while i < n:
        d = int(r.gamma(2, 60)) + 20
        h = hour[i]
        mx = room.people if (h < 8 or h > 20) else room.people * r.uniform(0, .9)
        lvl = int(round(r.uniform(.5, 1) * mx)); home[i:i + d] = lvl; i += d

    c25 = np.empty(n); cc = np.empty(n); co2 = np.empty(n); th = np.empty(n); rh = np.empty(n); fan = np.zeros(n, bool)
    f, k, g = out25[0] * .6, max(1.0, (out10[0] - out25[0]) * .35), 520.0
    tin = float(o["t_out"].iloc[0]) + 1.5; w = 0.0; on = False
    t_out, h_out = o["t_out"].to_numpy(), o["h_out"].to_numpy()
    for i in range(n):
        a = ach[i] / 60
        if room.cadr:
            on = f > 30 if not on else f > 20
        fan[i] = on
        clean = (room.cadr / room.volume / 60) if on else 0.0
        f += a * (room.penetration * out25[i] - f) - (room.settle_fine / 60 + clean) * f + fine[i] * 1000 / room.volume
        k += a * (room.penetration * .6 * (out10[i] - out25[i]) - k) - (room.settle_coarse / 60 + clean * .9) * k + coarse[i] * 1000 / room.volume
        f, k = max(f, .5), max(k, .2)
        g += a * (425 - g) + (home[i] * .31 + burn_co2[i]) * 1000 / room.volume
        tin += a * .35 * (t_out[i] - tin) + (t_out[i] + 2.0 - tin) * .004 + heat[i] * .05 + home[i] * .0012
        w += -a * w * .6 - .004 * w + steam[i] * .11 + home[i] * .004
        c25[i], cc[i], co2[i], th[i] = f, k, g, tin
        rh[i] = np.clip(h_out[i] - 1.6 * (tin - t_out[i]) + w, 18, 97)
    m = lambda s: np.exp(r.normal(0, s, n))
    drift = np.exp(r.normal(0, .08))
    pm25 = np.minimum(np.round(c25 * drift * m(room.noise), 1), 999)
    share1 = np.clip(.64 + .1 * (label == "cooking") + .12 * (label == "smoke") - .12 * (label == "dust") + r.normal(0, .03), .3, .95)
    return pd.DataFrame({"pm1": np.minimum(pm25, np.round(pm25 * share1 * m(.02), 1)), "pm25": pm25,
                         "pm10": np.minimum(np.maximum(pm25, np.round((c25 + cc) * drift * m(room.noise * 1.4), 1)), 999),
                         "temperature_c": th + r.normal(0, .06, n), "humidity_pct": np.clip(rh + r.normal(0, .35, n), 5, 99),
                         "co2_ppm": np.round(co2 + r.normal(0, 9, n)), "fan": fan, "label": label}, index=idx)


def fleet(rooms: int, days: int, seed: int = 100) -> list[pd.DataFrame]:
    out = outdoor()
    good = out["pm25"].notna() & out["pm10"].notna() & out["t_out"].notna()
    run = good.rolling(days * 24 + 2).min().shift(-(days * 24 + 1)) == 1
    starts = out.index[run & (out.index.hour == 0)]
    r = np.random.default_rng(seed)
    return [simulate(days, starts[r.integers(len(starts))], seed + 1 + i, out) for i in range(rooms)]
