"""Simulated Pura Air purifier: posts realistic readings over HTTP from a Mumbai room mass-balance model.

Provision the device first, marked as a simulator (and run the server with ALLOW_SIMULATOR=true):
    python scripts/provision_device.py --id PA-SIM-1 --simulator
Then:
    python scripts/simulate_device.py --device-id PA-SIM-1 --key pak_... --seed 7
    python scripts/simulate_device.py ... --backfill-hours 23 --speed 60      # seed history, then go live
    python scripts/simulate_device.py ... --event cooking                     # inject an event 30 s into live

Model (single well-mixed room, exact exponential update per step):
    dC/dt = ACH*(P*C_out - C) - k_dep*C - (CADR/V)*eff*fan*C + S/V
Outdoor PM2.5/PM10, temperature and humidity are replayed by time of day from a real day of data in
ai/data/raw/mumbai (openaq_mumbai.csv, openmeteo_weather.csv). CO2 comes from occupancy (18 L/h/person).
Cooking, incense/smoke and dust events follow a seeded daily routine in local time (IST).
The fan and mist state returned by the server in every reply is applied to the physics.
Readings are labelled in the UI as a simulator by the device source; nothing here is real sensor data.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parents[2] / "ai" / "data" / "raw" / "mumbai"
IST = timedelta(hours=5, minutes=30)
CO2_OUT = 420.0
CO2_PPM_PER_H_PER_PERSON = 600.0  # 18 L/h into 30 m3


# --------------------------------------------------------------------------- outdoor data
@dataclass
class Outdoor:
    """24 hourly values (UTC hour of the chosen date) replayed by time of day, linearly interpolated."""

    pm25: list[float]
    pm10: list[float]
    temp: list[float]
    rh: list[float]
    date: str = ""

    def _at(self, series: list[float], sec_of_day: float) -> float:
        h = (sec_of_day / 3600.0) % 24.0
        i = int(h)
        f = h - i
        return series[i] * (1 - f) + series[(i + 1) % 24] * f

    def at(self, t: datetime) -> dict[str, float]:
        s = t.astimezone(UTC)
        sec = s.hour * 3600 + s.minute * 60 + s.second + s.microsecond / 1e6
        return {
            "pm25": self._at(self.pm25, sec),
            "pm10": self._at(self.pm10, sec),
            "temp": self._at(self.temp, sec),
            "rh": self._at(self.rh, sec),
        }


def load_outdoor(date: str | None = None, data_dir: Path = DATA_DIR) -> Outdoor:
    import pandas as pd

    aq = pd.read_csv(data_dir / "openaq_mumbai.csv", usecols=["timestamp_utc", "parameter", "value"])
    aq["timestamp_utc"] = pd.to_datetime(aq["timestamp_utc"], utc=True)
    aq = aq[aq["parameter"].isin(["pm25", "pm10"])]
    aq["date"] = aq["timestamp_utc"].dt.strftime("%Y-%m-%d")
    aq["hour"] = aq["timestamp_utc"].dt.hour
    if date is None:  # latest date with at least 20 hours of both pollutants
        cover = (
            aq.groupby(["date", "parameter"])["hour"].nunique().unstack().reindex(columns=["pm25", "pm10"]).fillna(0)
        )
        ok = cover[(cover["pm25"] >= 20) & (cover["pm10"] >= 20)]
        if ok.empty:
            raise SystemExit("no complete day in the outdoor data; pass --date")
        date = str(ok.index[-1])
    day = aq[aq["date"] == date]
    hourly = day.groupby(["parameter", "hour"])["value"].mean().unstack(0).reindex(range(24))
    if "pm25" not in hourly:
        raise SystemExit(f"error: no outdoor station data for {date}")
    if hourly["pm25"].notna().sum() < 12:
        raise SystemExit(f"fewer than 12 hours of PM2.5 for {date}; choose another --date")
    hourly = hourly.interpolate(limit_direction="both")
    pm25 = hourly["pm25"].tolist()
    have10 = "pm10" in hourly and hourly["pm10"].notna().any()
    pm10 = (hourly["pm10"] if have10 else hourly["pm25"] * 1.8).tolist()

    wx = pd.read_csv(
        data_dir / "openmeteo_weather.csv", usecols=["timestamp_utc", "temperature_2m", "relative_humidity_2m"]
    )
    wx["timestamp_utc"] = pd.to_datetime(wx["timestamp_utc"], utc=True)
    wd = wx[wx["timestamp_utc"].dt.strftime("%Y-%m-%d") == date].copy()
    if len(wd) < 12:
        raise SystemExit(f"no weather for {date}")
    wd["hour"] = wd["timestamp_utc"].dt.hour
    w = (
        wd.set_index("hour")[["temperature_2m", "relative_humidity_2m"]]
        .reindex(range(24))
        .interpolate(limit_direction="both")
    )
    return Outdoor(pm25, pm10, w["temperature_2m"].tolist(), w["relative_humidity_2m"].tolist(), date)


# --------------------------------------------------------------------------- events and occupancy
@dataclass(frozen=True)
class Event:
    kind: str  # cooking | smoke | dust
    start: datetime
    minutes: float

    # emission in ug/s: (pm25, pm10), extra CO2 ppm/h, extra heat K
    RATES = {"cooking": (3.3, 4.5, 300.0, 1.5), "smoke": (6.0, 6.6, 0.0, 0.2), "dust": (1.0, 12.0, 0.0, 0.0)}

    def active(self, t: datetime) -> bool:
        return self.start <= t < self.start + timedelta(minutes=self.minutes)


def persons_home(local_hour: float) -> int:
    if local_hour < 8.0 or local_hour >= 18.0:
        return 2
    if 12.5 <= local_hour < 14.0:
        return 1
    return 0


def local_midnight(t: datetime) -> datetime:
    """UTC instant of 00:00 IST on the local day containing t."""
    return (t.astimezone(UTC) + IST).replace(hour=0, minute=0, second=0, microsecond=0) - IST


def daily_events(base: datetime, rng: random.Random) -> list[Event]:
    """Seeded routine for the local day starting at `base` (local midnight as a UTC instant)."""
    plan = [("smoke", 6.5, 8), ("cooking", 8.0, 20), ("dust", 11.0, 5), ("cooking", 13.0, 25), ("cooking", 19.5, 30)]
    out = []
    for kind, hour, minutes in plan:
        jitter = rng.uniform(-20, 20)
        out.append(Event(kind, base + timedelta(hours=hour, minutes=jitter), minutes * rng.uniform(0.8, 1.2)))
    return out


# --------------------------------------------------------------------------- physics
@dataclass
class RoomParams:
    volume_m3: float = 30.0
    ach: float = 0.5  # natural air exchange per hour
    pen25: float = 0.8
    pen10: float = 0.6
    kd25: float = 0.1  # deposition per hour
    kd10: float = 0.6
    cadr_m3h: float = 150.0  # purifier clean air delivery rate
    eff25: float = 0.9
    eff10: float = 1.0
    mist_extra_ach10: float = 0.4  # mist settles coarse dust
    mist_extra_ach25: float = 0.2
    temp_tau_h: float = 3.0


@dataclass
class RoomState:
    pm25: float
    pm10: float
    co2: float = CO2_OUT + 30
    temp: float = 28.0
    rh: float = 60.0


def _relax(c: float, a: float, b: float, dt_h: float) -> float:
    """Exact solution of dC/dt = a - b*C over dt_h hours with constant a, b."""
    if b <= 0:
        return c + a * dt_h
    ceq = a / b
    return ceq + (c - ceq) * math.exp(-b * dt_h)


def step(
    s: RoomState,
    p: RoomParams,
    dt_s: float,
    out: dict[str, float],
    fan: bool,
    mist: bool,
    persons: int,
    events: list[Event],
    t: datetime,
) -> RoomState:
    dt_h = dt_s / 3600.0
    e25 = e10 = eco2 = eheat = 0.0
    for ev in events:
        if ev.active(t):
            r = Event.RATES[ev.kind]
            e25, e10, eco2, eheat = e25 + r[0], e10 + r[1], eco2 + r[2], eheat + r[3]
    purge = p.cadr_m3h / p.volume_m3 if fan else 0.0
    b25 = p.ach + p.kd25 + purge * p.eff25 + (p.mist_extra_ach25 if mist else 0.0)
    b10 = p.ach + p.kd10 + purge * p.eff10 + (p.mist_extra_ach10 if mist else 0.0)
    a25 = p.ach * p.pen25 * out["pm25"] + e25 / p.volume_m3 * 3600.0
    a10 = p.ach * p.pen10 * out["pm10"] + e10 / p.volume_m3 * 3600.0
    aco2 = p.ach * CO2_OUT + persons * CO2_PPM_PER_H_PER_PERSON + eco2
    t_eq = out["temp"] + 2.0 + 0.5 * persons + eheat
    rh_eq = min(95.0, max(20.0, out["rh"] - 3.0 * (t_eq - out["temp"]) + (6.0 if mist else 0.0)))
    k = dt_h / p.temp_tau_h
    return RoomState(
        pm25=max(0.0, _relax(s.pm25, a25, b25, dt_h)),
        pm10=max(0.0, _relax(s.pm10, a10, b10, dt_h)),
        co2=max(CO2_OUT, _relax(s.co2, aco2, p.ach, dt_h)),
        temp=s.temp + (t_eq - s.temp) * (1 - math.exp(-k)),
        rh=s.rh + (rh_eq - s.rh) * (1 - math.exp(-k)),
    )


def sense(s: RoomState, rng: random.Random, warming_up: bool = False) -> dict[str, Any]:
    """Sensor view with noise and quantisation (PMS7003 integers, SCD40, MQ135 ADC)."""
    if warming_up:  # PMS7003 reports zeros while warming up; SCD40 not ready
        return {
            "pm1": 0,
            "pm25": 0,
            "pm10": 0,
            "co2": 0,
            "temperature": round(s.temp, 1),
            "humidity": round(s.rh, 1),
            "mq135_raw": 1100,
        }
    pm25 = max(0, round(s.pm25 * (1 + rng.gauss(0, 0.04)) + rng.gauss(0, 0.5)))
    pm10 = max(pm25, round(s.pm10 * (1 + rng.gauss(0, 0.04)) + rng.gauss(0, 0.8)))
    pm1 = max(0, min(pm25, round(0.65 * s.pm25 * (1 + rng.gauss(0, 0.05)))))
    co2 = round(max(CO2_OUT - 20, s.co2 + rng.gauss(0, 12)))
    raw = 1100 + 0.9 * (s.co2 - CO2_OUT) + 3.0 * s.pm25 + rng.gauss(0, 15)
    return {
        "pm1": pm1,
        "pm25": min(pm25, 1000),
        "pm10": min(pm10, 2000),
        "co2": max(250, min(10000, co2)),
        "temperature": round(s.temp + rng.gauss(0, 0.1), 1),
        "humidity": round(min(100.0, max(0.0, s.rh + rng.gauss(0, 0.5))), 1),
        "mq135_raw": int(min(4095, max(0, raw))),
    }


# --------------------------------------------------------------------------- HTTP client
Poster = Callable[[dict[str, Any]], tuple[int, dict[str, Any], float]]  # -> (status, json, retry_after_s)


def http_poster(base_url: str, device_id: str, key: str, timeout: float = 10.0) -> Poster:
    url = f"{base_url.rstrip('/')}/api/v1/devices/{device_id}/readings"

    def post(body: dict[str, Any]) -> tuple[int, dict[str, Any], float]:
        req = urllib.request.Request(
            url, json.dumps(body).encode(), {"Content-Type": "application/json", "X-Device-Key": key}
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310
                return r.status, json.loads(r.read() or b"{}"), 0.0
        except urllib.error.HTTPError as e:
            try:
                data = json.loads(e.read() or b"{}")
            except ValueError:
                data = {}
            return e.code, data, float(e.headers.get("Retry-After", "1") or 1)
        except (urllib.error.URLError, TimeoutError, OSError):
            return 0, {}, 2.0

    return post


@dataclass
class Simulator:
    outdoor: Outdoor
    poster: Poster
    seed: int = 0
    params: RoomParams = field(default_factory=RoomParams)
    sleep: Callable[[float], None] = time.sleep
    log: Callable[[str], None] = lambda m: print(m, flush=True)  # noqa: E731
    fan: bool = False
    mist: bool = False
    posted: int = 0

    def __post_init__(self) -> None:
        self.rng = random.Random(self.seed)
        self.event_rng = random.Random(self.seed + 1)
        self._events: dict[str, list[Event]] = {}
        o = self.outdoor.at(datetime(2000, 1, 1, tzinfo=UTC))
        self.state = RoomState(o["pm25"] * self.params.pen25, o["pm10"] * self.params.pen10)
        self.extra: list[Event] = []

    def events_for(self, t: datetime) -> list[Event]:
        local_day = (t + IST).strftime("%Y-%m-%d")
        if local_day not in self._events:
            day_rng = random.Random(f"{self.seed}-{local_day}")
            self._events[local_day] = daily_events(local_midnight(t), day_rng)
        return self._events[local_day] + self.extra

    def advance(self, t: datetime, dt_s: float) -> None:
        """Advance physics to time t in sub-steps of at most 5 s."""
        n = max(1, math.ceil(dt_s / 5.0))
        sub = dt_s / n
        start = t - timedelta(seconds=dt_s)
        for i in range(n):
            tt = start + timedelta(seconds=sub * (i + 1))
            local_h = (tt + IST).hour + (tt + IST).minute / 60.0
            self.state = step(
                self.state,
                self.params,
                sub,
                self.outdoor.at(tt),
                self.fan,
                self.mist,
                persons_home(local_h),
                self.events_for(tt),
                tt,
            )

    def post(self, t: datetime, warming_up: bool = False) -> bool:
        body = sense(self.state, self.rng, warming_up)
        body["timestamp"] = int(t.timestamp() * 1000)
        body["sequence"] = self.posted
        for attempt in range(8):
            status, data, retry = self.poster(body)
            if status == 202:
                c = data.get("controls") or {}
                self.fan, self.mist = bool(c.get("fan", self.fan)), bool(c.get("mist", self.mist))
                self.posted += 1
                return True
            if status in (401, 400):
                self.log(f"server rejected the reading ({status}): {data.get('error', {}).get('message', '')}")
                return False
            self.sleep(max(retry, 0.5) * (1 + attempt * 0.5))  # 429 or network trouble: back off
        return False

    def backfill(self, now: datetime, hours: float, step_s: float, wall_step_s: float) -> int:
        hours = min(hours, 23.0)  # the server rejects readings older than 24 h
        t = now - timedelta(hours=hours)
        n = 0
        while t < now:
            self.advance(t, step_s)
            if not self.post(t):
                return n
            n += 1
            if wall_step_s > 0:
                self.sleep(wall_step_s)
            t += timedelta(seconds=step_s)
        return n

    def live(
        self, start: datetime, duration_s: float | None, event: str | None, warmup: int, clock: Callable[[], datetime]
    ) -> int:
        n = 0
        t = start
        end = None if duration_s is None else start + timedelta(seconds=duration_s)
        if event:
            self.extra.append(
                Event(event, start + timedelta(seconds=30), {"cooking": 20, "smoke": 10, "dust": 5}[event])
            )
        while end is None or t < end:
            self.advance(t, 5.0)
            if not self.post(t, warming_up=n < warmup):
                break
            n += 1
            t += timedelta(seconds=5)
            wait = (t - clock()).total_seconds()
            if wait > 0:
                self.sleep(wait)
        return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--device-id", required=True)
    ap.add_argument("--key", default=os.environ.get("PURA_DEVICE_KEY"), help="device key (or env PURA_DEVICE_KEY)")
    ap.add_argument("--date", help="outdoor day (UTC date, YYYY-MM-DD); default: latest complete day")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--event", choices=["cooking", "smoke", "dust"], help="inject an event 30 s into the live phase")
    ap.add_argument("--backfill-hours", type=float, default=0.0, help="seed this much past history first (max 23)")
    ap.add_argument("--backfill-step", type=float, default=60.0, help="seconds between backfilled readings")
    ap.add_argument(
        "--speed",
        type=float,
        default=1.0,
        help="backfill speed factor: wall wait per reading = step/speed seconds (60 = one reading per second)",
    )
    ap.add_argument("--duration-s", type=float, help="stop the live phase after this many seconds")
    ap.add_argument("--warmup", type=int, default=2, help="live readings reported as sensor warm-up (zeros)")
    ap.add_argument("--data-dir", type=Path, default=DATA_DIR)
    args = ap.parse_args(argv)
    if not args.key:
        print("error: pass --key or set PURA_DEVICE_KEY", file=sys.stderr)
        return 2
    outdoor = load_outdoor(args.date, args.data_dir)
    sim = Simulator(outdoor, http_poster(args.url, args.device_id, args.key), args.seed)
    print(f"outdoor day {outdoor.date}, seed {args.seed}")
    now = datetime.now(UTC)
    if args.backfill_hours > 0:
        # speed 1 = real time (one reading per step); higher is faster. Stay under 120 readings/min.
        wall = max(args.backfill_step / max(args.speed, 1e-9), 0.0) if args.speed < float("inf") else 0.0
        n = sim.backfill(now, args.backfill_hours, args.backfill_step, wall)
        print(f"backfilled {n} readings")
    try:
        n = sim.live(datetime.now(UTC), args.duration_s, args.event, args.warmup, lambda: datetime.now(UTC))
    except KeyboardInterrupt:
        n = sim.posted
    print(f"posted {sim.posted} readings, stopped")
    return 0 if n >= 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
