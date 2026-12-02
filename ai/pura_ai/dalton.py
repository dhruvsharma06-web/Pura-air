"""Load DALTON minute data and turn its free-text diary into activity labels."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1] / "data" / "raw" / "dalton"
RENAME = {"PMS1": "pm1", "PMS2_5": "pm25", "PMS10": "pm10", "T": "temperature_c",
          "H": "humidity_pct", "CO2": "co2_ppm"}

# Chosen before any model was trained and never used for tuning.
TEST_SITES = ["H3", "H7", "H12", "A3", "A6", "F2", "R3"]
VALID_SITES = ["H8", "A7", "R2"]      # model choice, early stopping
CALIB_SITES = ["H9", "A2", "R4", "C2"]  # interval width only

_COOK = re.compile(r"\b(cook|fry|fried|boil|roast|heating (?!.*microwave)|making (tea|roti|dal|curry|posto|snack|paratha|maggi|noodle|rice|breakfast|lunch|dinner|fish|egg|chai|omelette|puri|luchi)|steam+ing|tadka|saute|pressure cooker|toast|grill)", re.I)
_SMOKE = re.compile(r"dhup|incense|agarbat|candle|dhuno|puja|mosquito repellent on|turn(ed)? on mosquito|mosquito coil|smok|cigar|burning", re.I)
_DUST = re.compile(r"sweep|dusting|broom|mopping|cleaning (house|room|floor|bed|home|fan)|vacuum|jhadu", re.I)
_END = re.compile(r"complet|finish|\boff\b|closed|closing|turned off|done", re.I)
_PREP = re.compile(r"\b(cut|cutting|wash|eating|drinking|taking tea|peel)", re.I)


def load_readings() -> pd.DataFrame:
    files = sorted((ROOT / "parts").glob("*.parquet"))
    d = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
    # A few rows carry a 1970 clock from before the board had network time.
    d = d[d["ts"].between("2022-06-01", "2024-12-31")]
    d = d.rename(columns=RENAME)
    d["key"] = d["site"] + "/" + d["sensor"]
    # PMS7003 tops out near 1000: keep saturated spikes as 999, do not drop them.
    for c in ("pm1", "pm25", "pm10"):
        d[c] = d[c].where(d[c] >= 0).clip(upper=999)
    for c, lo, hi in (
                      ("temperature_c", 1, 60), ("humidity_pct", 1, 100), ("co2_ppm", 300, 9000)):
        d.loc[~d[c].between(lo, hi), c] = np.nan
    # A PMS sensor cannot report PM2.5 above PM10 or sit at exact zero for long.
    d["pm10"] = d[["pm25", "pm10"]].max(axis=1)
    return d.dropna(subset=["pm25", "pm10"])


def series(d: pd.DataFrame, min_rows: int = 360):
    """Yield (key, site, frame indexed by naive IST time)."""
    for key, g in d.groupby("key", sort=True):
        g = g.drop_duplicates("ts").set_index("ts").sort_index()
        if len(g) >= min_rows:
            yield key, g["site"].iloc[0], g


def classify(label: str) -> str | None:
    s = label.lower()
    if re.search(r"\b(complete\w*|finish\w*|off|closed|closing|done)\b", s):
        return None
    if _SMOKE.search(s) and not re.search(r"repellent off|turn(ed)? off", s):
        return "smoke"
    if _END.search(s) or _PREP.search(s):
        return None
    if _COOK.search(s):
        return "cooking"
    if _DUST.search(s):
        return "dust"
    return None


def load_events() -> pd.DataFrame:
    a = pd.read_csv(ROOT / "Annotations_cleaned.csv")
    a["ts"] = pd.to_datetime(a["ts"], errors="coerce")
    a = a.dropna(subset=["ts", "Label"])
    a["cls"] = a["Label"].map(classify)
    a["end"] = a["Label"].str.contains(_END.pattern, case=False, regex=True)
    a[["site", "zone"]] = a["Site"].str.split("-", n=1, expand=True).reindex(columns=[0, 1])
    return a.sort_values("ts")
