"""Live inference. Pure functions over the last 180 minutes of readings.

The feature code is the training code; any feature that needs more history than
the device has sent is blank, exactly as it was blanked in training.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np
import pandas as pd

from . import features as F
from .aqi import naqi

IST = timedelta(hours=5, minutes=30)
QUANTS = (10, 50, 90)
CTX = 120
STALE_MIN = 10


def _iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def frame(history: list[dict[str, Any]], now: datetime) -> pd.DataFrame:
    """Readings to a 1-minute grid on the India clock (naive), as in training."""
    rows = [{"ts": h["ts"].astimezone(timezone.utc).replace(tzinfo=None) + IST,
             **{c: h.get(c) for c in F.CHANNELS}} for h in history
            # A wrong device clock must not stretch the grid.
            if now - timedelta(minutes=F.MAX_HISTORY + 5) <= h["ts"] <= now + timedelta(minutes=2)]
    if not rows:
        return pd.DataFrame(columns=F.CHANNELS, dtype="float64")
    d = pd.DataFrame(rows).set_index("ts")
    d = d.apply(pd.to_numeric, errors="coerce")
    d = d[~d.index.duplicated(keep="last")].sort_index()
    for c in ("pm1", "pm25", "pm10"):
        d[c] = d[c].where(d[c] >= 0).clip(upper=999)
    # All-zero particles are a sensor still warming up, not perfect air.
    d.loc[(d[["pm1", "pm25", "pm10"]].fillna(0) == 0).all(axis=1), ["pm1", "pm25", "pm10"]] = np.nan
    d["pm10"] = d[["pm25", "pm10"]].max(axis=1)
    return F.regular(d).iloc[-F.MAX_HISTORY:]


def is_rising(pm: pd.Series) -> bool:
    """Same gate the cause model was trained behind."""
    s5 = F.smooth(pm)
    floor = s5.rolling(60, min_periods=20).quantile(0.15).iloc[-1]
    now = s5.iloc[-1]
    return bool(np.isfinite(now) and np.isfinite(floor) and now > floor * 1.25 and now > floor + 6)


class Engine:
    def __init__(self, fc_meta: dict, fc: dict, net: Any, cz_meta: dict | None, cz: Any) -> None:
        self._fm, self._fc, self._net, self._cm, self._cz = fc_meta, fc, net, cz_meta, cz

    @classmethod
    def load(cls, models_dir: str | Path) -> "Engine":
        root = Path(models_dir)
        meta = json.loads((root / "fc_meta.json").read_text())
        fc = {(h, q): lgb.Booster(model_file=str(root / f"fc_h{h}_q{q}.txt")) for h in F.HORIZONS for q in QUANTS}
        net = None
        if any(meta.get("net_weight", {}).values()):
            # The weights were fitted with the network; running without it would be a different model.
            if not (root / "airnet.onnx").exists():
                raise FileNotFoundError("airnet.onnx is missing but fc_meta.json uses it")
            import onnxruntime as ort
            o = ort.SessionOptions()
            o.intra_op_num_threads = 2
            net = ort.InferenceSession(str(root / "airnet.onnx"), o, providers=["CPUExecutionProvider"])
        cm = cz = None
        if (root / "cause_meta.json").exists():
            cm = json.loads((root / "cause_meta.json").read_text())
            cz = lgb.Booster(model_file=str(root / "cause.txt"))
        return cls(meta, fc, net, cm, cz)

    @property
    def version(self) -> dict[str, str | None]:
        return {"forecast": self._fm["version"], "cause": self._cm["version"] if self._cm else None}

    # ------------------------------------------------------------ inference

    def infer(self, history: list[dict[str, Any]], now: datetime, alert_aqi: int = 150) -> dict[str, Any]:
        last = max(history, key=lambda h: h["ts"])
        pm, pm10 = _num(last.get("pm25")), _num(last.get("pm10"))
        out: dict[str, Any] = {"aqi": naqi(max(pm, 0.0), pm10) if pm is not None else None, "forecast": None, "cause": None}
        if pm is None:
            return out
        r = frame(history, now)
        # Nothing to say about a room that has gone quiet.
        if r.empty or (now.astimezone(timezone.utc).replace(tzinfo=None) + IST - r.index[-1]) > timedelta(minutes=STALE_MIN):
            return out
        if not bool(F.usable(r).iloc[-1]) or not np.isfinite(F.smooth(r["pm25"]).iloc[-1]):
            return out
        x = F.build(r)
        x = F.mask_short(x, F.available(r).to_numpy()).iloc[[-1]]
        out["forecast"] = self._forecast(r, x, last, now, out["aqi"]["value"], alert_aqi)
        out["cause"] = self._cause(r, x)
        return out

    def _forecast(self, r, x, last, now, aqi_now, alert) -> dict[str, Any]:
        xa = x[self._fm["features"]].to_numpy(np.float64)
        s5 = float(x["pm_s5"].iloc[0])
        net = self._run_net(r, s5) if self._net is not None else None
        if net is not None and not np.isfinite(net).all():
            net = None
        points = []
        coarse = max(0.0, (_num(last.get("pm10")) or 0.0) - float(last["pm25"]))
        for i, h in enumerate(F.HORIZONS):
            q = np.array([s5 + float(self._fc[(h, k)].predict(xa, num_threads=1)[0]) for k in QUANTS])
            w = float(self._fm.get("net_weight", {}).get(str(h), 0.0)) if net is not None else 0.0
            if w:
                q = (1 - w) * q + w * net[i]
            c = float(self._fm["calibration"][str(h)])
            lo, mid, hi = np.sort(q)
            lo, hi = min(lo - c, mid), max(hi + c, mid)
            lo, mid, hi = (float(np.clip(np.expm1(v), 0, 999)) for v in (lo, mid, hi))
            points.append({"horizon_min": h, "pm25": round(mid, 1), "pm25_low": round(lo, 1), "pm25_high": round(hi, 1),
                           "aqi": naqi(mid, mid + coarse)["value"]})
        level, mid30 = math.expm1(s5), points[1]["pm25"]
        band = max(4.0, 0.12 * level)
        trend = "rising" if mid30 > level + band else "falling" if mid30 < level - band else "steady"
        return {"generated_at": _iso(now), "model_version": self._fm["version"], "trained_on": self._fm.get("trained_on", ""),
                "trend": trend, "threshold": {"aqi": alert, "eta_min": eta(points, aqi_now, alert)}, "points": points}

    def _run_net(self, r: pd.DataFrame, s5: float) -> np.ndarray:
        ch = np.stack([np.log1p(r["pm1"]), np.log1p(r["pm25"]), np.log1p(r["pm10"]), r["temperature_c"] / 10,
                       r["humidity_pct"] / 25, np.log(r["co2_ppm"].clip(lower=250))], 1).astype("float32")[-CTX:]
        if len(ch) < CTX:
            ch = np.concatenate([np.full((CTX - len(ch), 6), np.nan, "float32"), ch])
        t = r.index[-1]
        a = (t.hour + t.minute / 60) / 24 * 2 * math.pi
        d = self._net.run(None, {"x": ch[None], "s": np.array([s5], "float32"),
                                 "h": np.array([[math.sin(a), math.cos(a)]], "float32")})[0][0]
        return d + s5

    def _cause(self, r: pd.DataFrame, x: pd.DataFrame) -> dict[str, Any] | None:
        if self._cz is None:
            return None
        names = ["normal", "cooking", "smoke", "dust", "outdoor"]
        ver = self._cm["version"]
        if not is_rising(r["pm25"]):
            p = {n: 0.0 for n in names}
            p["normal"] = 1.0
            # Not a model score: there is simply nothing to explain.
            return {"label": "normal", "confidence": 1.0, "uncertain": False, "model_version": ver,
                    "probabilities": p, "explanation": "Air is close to this room's usual level"}
        raw = self._cz.predict(x[self._cm["features"]].to_numpy(np.float64), num_threads=1)[0]
        p = {n: 0.0 for n in names}
        for n, v in zip(self._cm["labels"], raw):
            p[n] = round(float(v), 3)
        named = {k: v for k, v in p.items() if k in ("cooking", "smoke", "dust")}
        label = max(named, key=named.get)
        thr = float(self._cm["threshold"].get(label, 1.1))
        sure = named[label] >= thr and named[label] > p["normal"]
        if not sure:
            label = "normal"
        return {"label": label, "confidence": p[label], "uncertain": not sure, "model_version": ver,
                "probabilities": p, "explanation": explain(r) if sure else "PM2.5 is up, but the signs do not match one clear cause"}

    # -------------------------------------------------------------- control

    def decide(self, snapshot_parts: dict[str, Any], previous: dict[str, Any]) -> dict[str, Any]:
        return decide(snapshot_parts, previous)


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def eta(points: list[dict], aqi_now: int, alert: int) -> int | None:
    """Minutes until the middle path first reaches the alert level, else None."""
    if aqi_now >= alert:
        return 0
    t0, a0 = 0, aqi_now
    for p in points:
        t1, a1 = p["horizon_min"], p["aqi"]
        if a1 >= alert:
            return max(1, round(t0 + (t1 - t0) * (alert - a0) / (a1 - a0)))
        t0, a0 = t1, a1
    return None


def explain(r: pd.DataFrame) -> str:
    """Only statements that are visibly true in the readings."""
    def change(c, k=20):
        s = r[c].rolling(3, min_periods=1).mean()
        return float(s.iloc[-1] - s.iloc[-k - 1]) if len(s) > k and np.isfinite(s.iloc[-k - 1]) else 0.0
    parts = []
    pm = r["pm25"].rolling(5, min_periods=1).mean()
    low = float(pm.iloc[-45:].min())
    if pm.iloc[-1] > low + 5:
        parts.append(f"PM2.5 rose from {low:.0f} to {pm.iloc[-1]:.0f}")
    if change("co2_ppm") > 60:
        parts.append("CO₂ rose too")
    if change("temperature_c") > 0.4:
        parts.append("the room got warmer")
    if change("humidity_pct") > 3:
        parts.append("the air got damper")
    fine = float(r["pm25"].iloc[-1] / max(1.0, r["pm10"].iloc[-1]))
    parts.append("mostly fine particles" if fine > .8 else "many larger particles" if fine < .55 else "mixed particle sizes")
    return ", ".join(parts[:3]).capitalize() if not parts[0].startswith("PM") else ", ".join(parts[:3])


FAN_ON, FAN_OFF, MIN_ON_MIN, MIN_OFF_MIN = 35.0, 20.0, 10, 3


def decide(parts: dict[str, Any], previous: dict[str, Any]) -> dict[str, Any]:
    """SMART mode. Simple rules with hysteresis, so relays never chatter.

    parts: reading, aqi, forecast, cause, now. previous: last controls.
    """
    rd = parts.get("reading") or {}
    fc = parts.get("forecast")
    pm = _num(rd.get("pm25"))
    hum = _num(rd.get("humidity_pct"))
    was_fan, was_mist = bool(previous.get("fan")), bool(previous.get("mist"))
    if pm is None:
        return {"fan": True, "mist": False, "reason": "No PM reading, so the fan stays on to be safe"}
    mid = {p["horizon_min"]: p["pm25"] for p in fc["points"]} if fc else {}
    soon = max(mid.get(10, pm), mid.get(30, pm))
    held = _minutes_since(previous.get("updated_at"), parts.get("now"))

    if pm >= FAN_ON:
        fan, why = True, f"PM2.5 is {pm:.0f}, so the fan is cleaning"
    elif soon >= FAN_ON + 5 and (fc or {}).get("trend") == "rising":
        fan, why = True, f"PM2.5 may reach {soon:.0f} soon, so the fan started early"
    elif was_fan and (pm > FAN_OFF or soon > FAN_OFF + 5):
        fan, why = True, "Finishing the clean-up"
    else:
        fan, why = False, "Air is clean"
    if held is not None and pm < 60:
        if was_fan and not fan and held < MIN_ON_MIN:
            fan, why = True, "Finishing the clean-up"
        if not was_fan and fan and held < MIN_OFF_MIN and pm < FAN_ON + 10:
            fan, why = False, "Waiting a moment before starting again"

    # Ultrasonic mist adds droplets that read as PM, so never mist dirty air.
    mist = False
    if hum is not None and pm < 45:
        mist = hum < 50 if was_mist else hum < 40
    if mist:
        why += f". Mist is on because humidity is {hum:.0f}%"
    return {"fan": fan, "mist": mist, "reason": why}


def _minutes_since(ts: Any, now: Any) -> float | None:
    try:
        t = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        n = datetime.fromisoformat(str(now).replace("Z", "+00:00")) if now else datetime.now(timezone.utc)
        return max(0.0, (n - t).total_seconds() / 60)
    except (ValueError, TypeError):
        return None
