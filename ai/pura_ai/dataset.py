"""Build training tables from DALTON minute data."""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import dalton, features as F

ROLE = {**{s: "test" for s in dalton.TEST_SITES}, **{s: "valid" for s in dalton.VALID_SITES},
        **{s: "calib" for s in dalton.CALIB_SITES}}


def role(site: str) -> str:
    return ROLE.get(site, "train")


def forecast_table(step: int = 5) -> pd.DataFrame:
    """One row every `step` minutes per sensor, with features, targets and baselines."""
    rows = []
    for key, site, g in dalton.series(dalton.load_readings()):
        r = F.regular(g)
        x = F.build(r)
        # Targets use only minutes that were really measured.
        y = F.targets(g[F.CHANNELS].astype("float64").resample("1min").mean())
        ok = F.usable(r)
        s5 = F.smooth(r["pm25"])
        x["key"], x["site"], x["role"] = key, site, role(site)
        x["now_raw"], x["now_s5"] = r["pm25"], s5
        x["avail"] = F.available(r)
        x["lin"] = _line_slope(r["pm25"])
        for h in F.HORIZONS:
            x[f"y{h}"] = y[h]
        x = x[ok & s5.notna()]
        x = x[(x.index.minute % step) == 0]
        rows.append(x)
    d = pd.concat(rows)
    d.index.name = "ts"
    return d.reset_index()


def _line_slope(pm: pd.Series, w: int = 60) -> pd.Series:
    """Slope per minute of a straight line over the past hour (the old app's method)."""
    t = pd.Series(np.arange(len(pm), dtype=float), index=pm.index)
    m = pm.notna()
    t = t.where(m)
    roll = lambda s: s.rolling(w, min_periods=10)
    mt, mp = roll(t).mean(), roll(pm).mean()
    cov = roll(t * pm).mean() - mt * mp
    var = roll(t * t).mean() - mt * mt
    return cov / var


FEATURES = None


def feature_names(d: pd.DataFrame) -> list[str]:
    drop = {"avail", "ts", "key", "site", "role", "now_raw", "now_s5", "lin"} | {f"y{h}" for h in F.HORIZONS}
    return [c for c in d.columns if c not in drop]


# ---------------------------------------------------------------- cause

LABELS = ["normal", "cooking", "smoke", "dust"]
WINDOW = {"cooking": 30, "smoke": 30, "dust": 25}


def rising(pm: pd.Series) -> pd.Series:
    """The moments a user would ask "what is this?": air clearly above its own
    recent floor. The SAME rule gates live inference, so every training and test
    row is a real question, never a hand-picked quiet minute."""
    s5 = F.smooth(pm)
    floor = s5.rolling(60, min_periods=20).quantile(0.15)
    return (s5 > floor * 1.25) & (s5 > floor + 6)


def cause_table(step: int = 1) -> pd.DataFrame:
    """Rows: every minute that passes `rising` on a day with diary entries.

    Label = the diary activity that started in the last WINDOW minutes in that
    home. Rises with no diary activity within 60 min before or 10 min after are
    "normal" here, meaning "unexplained": drifting outdoor air, or an activity
    nobody wrote down. That noise stays in, so scores are what a user would see.
    Rows inside two different activities, or near an unclassified one, are dropped.
    """
    ev = dalton.load_events()
    out = []
    for key, site, g in dalton.series(dalton.load_readings()):
        e = ev[ev["site"] == site]
        if e.empty:
            continue
        zone = e["zone"].dropna().unique()
        r = F.regular(g)
        up = rising(r["pm25"])
        lab = pd.Series(index=r.index, dtype="object")
        event = pd.Series(-1, index=r.index)
        clash = pd.Series(False, index=r.index)
        near = pd.Series(False, index=r.index)
        for i, row in e.iterrows():
            t0 = row["ts"].floor("min")
            c = row["cls"] if isinstance(row["cls"], str) else None
            if c or not row["end"]:
                near.loc[t0 - pd.Timedelta(minutes=10): t0 + pd.Timedelta(minutes=60)] = True
            if not c:
                continue
            idx = lab.loc[t0 + pd.Timedelta(minutes=1): t0 + pd.Timedelta(minutes=WINDOW[c])].index
            prev = lab.loc[idx]
            clash.loc[idx] |= prev.notna() & (prev != c)
            lab.loc[idx] = c
            event.loc[idx] = i
        days = set(e["ts"].dt.date)
        day_ok = pd.Series([x.date() in days for x in r.index], index=r.index)
        lab[day_ok & up & ~near & lab.isna()] = "normal"
        x = F.build(r)
        x = F.mask_short(x, F.available(r).to_numpy())
        x["label"], x["event"], x["key"], x["site"], x["role"] = lab, event, key, site, role(site)
        x = x[F.usable(r) & up & lab.notna() & ~clash]
        out.append(x[(x.index.minute % step) == 0])
    d = pd.concat(out)
    d.index.name = "ts"
    return d.reset_index()
