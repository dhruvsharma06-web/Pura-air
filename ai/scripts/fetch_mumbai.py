#!/usr/bin/env python3
"""Fetch and clean Mumbai outdoor air-quality and weather data.

Sources
  (a) Open-Meteo Air Quality API (CAMS model output)  -> openmeteo_air.csv
  (b) Open-Meteo Historical Weather archive            -> openmeteo_weather.csv
  (c) OpenAQ public S3 archive (station measurements) -> openaq_mumbai.csv

Resumable: every API response / OpenAQ file is cached under
data/raw/mumbai/_cache/ and skipped on re-run. Requires Python 3.11,
httpx and pandas.

Usage:  python fetch_mumbai.py
"""
from __future__ import annotations

import json
import logging
import re
import sys
import time
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

import httpx
import pandas as pd

ROOT = Path(__file__).resolve().parents[1] / "data" / "raw" / "mumbai"
CACHE = ROOT / "_cache"
OPENAQ_CACHE = CACHE / "openaq"
UA = "pura-air-data-fetch/1.0"  # generic client name, no contact details

LAT, LON = 19.07, 72.88
START, END = date(2022, 9, 1), date(2026, 11, 25)
CHUNK_MONTHS = 3

AQ_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
AQ_VARS = "pm10,pm2_5,nitrogen_dioxide,ozone,carbon_monoxide,dust"
WX_URL = "https://archive-api.open-meteo.com/v1/archive"
WX_VARS = ("temperature_2m,relative_humidity_2m,precipitation,"
           "wind_speed_10m,wind_direction_10m,surface_pressure")

S3_URL = "https://openaq-data-archive.s3.amazonaws.com/"
S3_NS = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
# Candidate Mumbai OpenAQ locations (IDs found via web search, verified in S3 files).
OPENAQ_LOCATIONS = {
    3409329: "Deonar, Mumbai - IITM",
    11611: "Malad West, Mumbai - IITM",
    12024: "Chakala-Andheri East, Mumbai - IITM",
    8039: "US Diplomatic Post: Mumbai",
}
OPENAQ_MIN_YEAR = 2024
OPENAQ_PARAMS = {"pm25", "pm10"}
BBOX = {"lat": (18.85, 19.35), "lon": (72.75, 73.05)}

VALUE_MAX = 1000.0
FLAT_HOURS = 12
NO_UPPER = {"surface_pressure"}          # hPa, legitimately ~1000+
NO_FLAT = {"precipitation"}              # legitimately zero for long dry spells

log = logging.getLogger("fetch_mumbai")
REPORT: dict = {"sources": {}, "cleaning": {}}


# ---------------------------------------------------------------- http helpers
def get(client: httpx.Client, url: str, params: dict | None = None,
        retries: int = 6) -> httpx.Response:
    """GET with exponential backoff on network errors, 429 and 5xx."""
    for attempt in range(1, retries + 1):
        try:
            r = client.get(url, params=params, timeout=120)
        except httpx.TransportError as exc:
            if attempt == retries:
                raise
            wait = min(90, 2 ** attempt)
            log.warning("transport error %s (attempt %d), retry in %ss", exc, attempt, wait)
            time.sleep(wait)
            continue
        if r.status_code == 429 or r.status_code >= 500:
            if attempt == retries:
                r.raise_for_status()
            wait = min(90, 2 ** attempt)
            log.warning("HTTP %s (attempt %d), retry in %ss", r.status_code, attempt, wait)
            time.sleep(wait)
            continue
        r.raise_for_status()  # other 4xx: fail fast, retrying will not help
        return r
    raise RuntimeError("unreachable")


def month_chunks(start: date, end: date, months: int = CHUNK_MONTHS):
    cur = start
    while cur <= end:
        nxt = min(end, (pd.Timestamp(cur) + pd.DateOffset(months=months)).date() - timedelta(days=1))
        yield cur, nxt
        cur = nxt + timedelta(days=1)


# ------------------------------------------------------------- open-meteo APIs
def fetch_openmeteo(client: httpx.Client, name: str, url: str, hourly: str) -> pd.DataFrame:
    frames = []
    for s, e in month_chunks(START, END):
        cache = CACHE / f"{name}_{s:%Y%m%d}_{e:%Y%m%d}.json"
        if cache.exists():
            data = json.loads(cache.read_text(encoding="utf-8"))
        else:
            r = get(client, url, {
                "latitude": LAT, "longitude": LON, "hourly": hourly, "timezone": "UTC",
                "start_date": s.isoformat(), "end_date": e.isoformat(),
            })
            data = r.json()
            if "hourly" not in data:
                raise RuntimeError(f"{name} {s}..{e}: unexpected response {str(data)[:300]}")
            cache.write_text(json.dumps(data), encoding="utf-8")
            log.info("%s %s..%s fetched", name, s, e)
        frames.append(pd.DataFrame(data["hourly"]))
    df = pd.concat(frames, ignore_index=True)
    df["time"] = pd.to_datetime(df["time"], utc=True)
    return df.drop_duplicates("time").sort_values("time").reset_index(drop=True)


# ---------------------------------------------------------------- OpenAQ S3
def list_openaq_keys(client: httpx.Client, loc_id: int) -> list[str]:
    prefix = f"records/csv.gz/locationid={loc_id}/"
    keys: list[str] = []
    token = None
    while True:
        params = {"list-type": "2", "prefix": prefix, "max-keys": "1000"}
        if token:
            params["continuation-token"] = token
        root = ET.fromstring(get(client, S3_URL, params).content)
        keys += [k.text for k in root.iterfind("s:Contents/s:Key", S3_NS) if k.text]
        if root.findtext("s:IsTruncated", namespaces=S3_NS) != "true":
            break
        token = root.findtext("s:NextContinuationToken", namespaces=S3_NS)
    return [k for k in keys if int(re.search(r"year=(\d{4})", k).group(1)) >= OPENAQ_MIN_YEAR]


def fetch_openaq(client: httpx.Client) -> pd.DataFrame:
    OPENAQ_CACHE.mkdir(parents=True, exist_ok=True)
    frames, failed = [], []
    rejected_bbox = 0
    for loc_id, label in OPENAQ_LOCATIONS.items():
        try:
            keys = list_openaq_keys(client, loc_id)
        except Exception as exc:  # noqa: BLE001 - report and continue
            log.error("listing failed for %s: %s", loc_id, exc)
            failed.append(f"{loc_id}: list failed ({exc})")
            continue
        loc_rows = 0
        for key in keys:
            path = OPENAQ_CACHE / Path(key).name
            if not path.exists():
                try:
                    tmp = path.with_suffix(path.suffix + ".part")
                    tmp.write_bytes(get(client, S3_URL + key).content)
                    tmp.replace(path)
                except Exception as exc:  # noqa: BLE001
                    log.error("download failed %s: %s", key, exc)
                    failed.append(key)
                    continue
            try:
                raw = pd.read_csv(path, compression="gzip")
            except Exception as exc:  # noqa: BLE001
                log.error("unreadable %s: %s", path.name, exc)
                failed.append(path.name)
                continue
            raw = raw[raw["parameter"].isin(OPENAQ_PARAMS)].copy()
            lat = pd.to_numeric(raw["lat"], errors="coerce")
            lon = pd.to_numeric(raw["lon"], errors="coerce")
            inside = lat.between(*BBOX["lat"]) & lon.between(*BBOX["lon"])
            rejected_bbox += int((~inside).sum())
            raw = raw[inside]
            if raw.empty:
                continue
            out = pd.DataFrame({
                "timestamp_utc": pd.to_datetime(raw["datetime"], utc=True),
                "location_id": raw["location_id"].astype(int),
                "station": label,
                "parameter": raw["parameter"],
                "value": pd.to_numeric(raw["value"], errors="coerce"),
                "lat": lat[inside], "lon": lon[inside],
            })
            frames.append(out)
            loc_rows += len(out)
        REPORT["sources"].setdefault("openaq", {})[str(loc_id)] = {
            "label": label, "daily_files_2024plus": len(keys), "raw_rows_pm": loc_rows}
        log.info("OpenAQ %s: %d files, %d pm rows", loc_id, len(keys), loc_rows)
    REPORT["sources"].setdefault("openaq", {})["_failed"] = failed
    REPORT["sources"]["openaq"]["_rejected_outside_bbox"] = rejected_bbox
    if not frames:
        raise RuntimeError("no OpenAQ rows fetched")
    df = pd.concat(frames, ignore_index=True)
    df["group"] = df["location_id"].astype(str)
    return df.rename(columns={"station": "location"}).assign(source="station")


# ------------------------------------------------------------------ cleaning
def clean_long(df: pd.DataFrame, label: str) -> pd.DataFrame:
    """Columns: timestamp_utc (UTC), group, parameter, value.

    Order: drop missing -> drop negatives -> drop >1000 (not for NO_UPPER)
    -> dedupe -> drop flatlines longer than FLAT_HOURS (not for NO_FLAT).
    """
    rep = REPORT["cleaning"].setdefault(label, {"raw_rows": int(len(df))})
    df = df[df["value"].notna()]
    rep["dropped_missing_value"] = rep["raw_rows"] - len(df)

    neg = df["value"] < 0
    upper = (df["value"] > VALUE_MAX) & ~df["parameter"].isin(NO_UPPER)
    rep["dropped_negative"] = int(neg.sum())
    rep["dropped_gt_1000"] = int(upper.sum())
    df = df[~neg & ~upper]

    n = len(df)
    df = (df.sort_values(["group", "parameter", "timestamp_utc"])
            .drop_duplicates(["group", "parameter", "timestamp_utc"], keep="first"))
    rep["dropped_duplicates"] = int(n - len(df))

    flat = pd.Series(False, index=df.index)
    for _, g in df.groupby(["group", "parameter"], sort=False):
        if g["parameter"].iloc[0] in NO_FLAT:
            continue
        run = (g["value"] != g["value"].shift()).cumsum()
        ts = g["timestamp_utc"]
        span_h = (ts.groupby(run).transform("max") - ts.groupby(run).transform("min")
                  ).dt.total_seconds() / 3600
        flat.loc[g.index] = span_h > FLAT_HOURS
    rep["dropped_flatline_gt12h"] = int(flat.sum())
    df = df[~flat]
    rep["clean_rows"] = int(len(df))
    return df


def hourly_grid() -> pd.DatetimeIndex:
    return pd.date_range(pd.Timestamp(START, tz="UTC"),
                         pd.Timestamp(END, tz="UTC") + pd.Timedelta(hours=23), freq="h")


def to_grid_wide(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    wide = df.pivot_table(index="timestamp_utc", columns="parameter", values="value", aggfunc="first")
    wide = wide.reindex(hourly_grid()).reindex(columns=cols)
    wide.index.name = "timestamp_utc"
    return wide


def missing_pct(wide: pd.DataFrame) -> dict:
    return {c: round(100 * wide[c].isna().mean(), 2) for c in wide.columns}


# -------------------------------------------------------------------- main
def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ROOT.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": UA}
    stats: dict = {}

    with httpx.Client(headers=headers, follow_redirects=True) as client:
        # (a) CAMS model air quality
        aq_cols = AQ_VARS.split(",")
        try:
            raw = fetch_openmeteo(client, "aq", AQ_URL, AQ_VARS)
            long = raw.rename(columns={"time": "timestamp_utc"}).melt(
                id_vars="timestamp_utc", var_name="parameter", value_name="value")
            long["group"] = "grid"
            clean = clean_long(long, "openmeteo_air")
            wide = to_grid_wide(clean, aq_cols)
            wide["source"] = "cams_model"
            wide.to_csv(ROOT / "openmeteo_air.csv", encoding="utf-8", index=True)
            stats["openmeteo_air"] = {"rows": len(wide), "first": str(wide.index[0]),
                                      "last": str(wide.index[-1]),
                                      "missing_pct": missing_pct(wide[aq_cols]),
                                      "monthly_pm2_5": wide["pm2_5"].resample("MS").mean().round(2)}
            REPORT["sources"]["openmeteo_air"] = "ok"
        except Exception as exc:  # noqa: BLE001
            log.error("Open-Meteo air failed: %s", exc)
            REPORT["sources"]["openmeteo_air"] = f"FAILED: {exc}"

        # (b) reanalysis weather archive
        wx_cols = WX_VARS.split(",")
        try:
            raw = fetch_openmeteo(client, "wx", WX_URL, WX_VARS)
            long = raw.rename(columns={"time": "timestamp_utc"}).melt(
                id_vars="timestamp_utc", var_name="parameter", value_name="value")
            long["group"] = "grid"
            clean = clean_long(long, "openmeteo_weather")
            wide = to_grid_wide(clean, wx_cols)
            wide["source"] = "openmeteo_archive"
            wide.to_csv(ROOT / "openmeteo_weather.csv", encoding="utf-8", index=True)
            stats["openmeteo_weather"] = {"rows": len(wide), "first": str(wide.index[0]),
                                          "last": str(wide.index[-1]),
                                          "missing_pct": missing_pct(wide[wx_cols])}
            REPORT["sources"]["openmeteo_weather"] = "ok"
        except Exception as exc:  # noqa: BLE001
            log.error("Open-Meteo weather failed: %s", exc)
            REPORT["sources"]["openmeteo_weather"] = f"FAILED: {exc}"

        # (c) OpenAQ station measurements
        try:
            raw = fetch_openaq(client)
            raw = raw[(raw["timestamp_utc"] >= pd.Timestamp(START, tz="UTC"))
                      & (raw["timestamp_utc"] < pd.Timestamp(END + timedelta(days=1), tz="UTC"))]
            clean = clean_long(raw, "openaq")
            out = clean[["timestamp_utc", "location_id", "location", "lat", "lon",
                         "parameter", "value", "source"]].copy()
            out["source"] = "station"
            out.to_csv(ROOT / "openaq_mumbai.csv", index=False, encoding="utf-8")
            miss = {}
            for (loc, par), g in out.groupby(["location_id", "parameter"]):
                ts = g.timestamp_utc.drop_duplicates().sort_values()
                # native cadence is 15/30/60 min depending on station; use the modal step
                step = ts.diff().dropna().mode()
                if ts.size < 2 or step.empty:
                    continue
                expected = int((ts.iloc[-1] - ts.iloc[0]) / step.iloc[0]) + 1
                miss[f"{loc}_{par}"] = round(max(0.0, 100 * (1 - ts.size / expected)), 2)
            monthly = out[out.parameter == "pm25"].set_index("timestamp_utc")["value"].resample("MS").mean().round(2)
            stats["openaq"] = {"rows": len(out), "first": str(out.timestamp_utc.min()),
                               "last": str(out.timestamp_utc.max()),
                               "missing_pct_within_span": miss, "monthly_pm2_5": monthly}
            REPORT["sources"]["openaq"]["status"] = "ok"
        except Exception as exc:  # noqa: BLE001
            log.error("OpenAQ failed: %s", exc)
            REPORT["sources"]["openaq"] = {"status": f"FAILED: {exc}"}

    # Monthly pm2.5 per source side by side.
    parts = {}
    if "openmeteo_air" in stats:
        parts["cams_model_pm2_5"] = stats["openmeteo_air"]["monthly_pm2_5"]
    if "openaq" in stats:
        parts["station_pm25_pooled"] = stats["openaq"]["monthly_pm2_5"]
    if parts:
        pd.DataFrame(parts).to_csv(ROOT / "_monthly_pm25.csv", encoding="utf-8")

    def _plain(o):
        if isinstance(o, pd.Series):
            return {str(k): (None if pd.isna(v) else float(v)) for k, v in o.items()}
        if isinstance(o, dict):
            return {k: _plain(v) for k, v in o.items()}
        if isinstance(o, (list, tuple)):
            return [_plain(v) for v in o]
        if isinstance(o, float) and pd.isna(o):
            return None
        return o

    (ROOT / "_stats.json").write_text(
        json.dumps({"report": REPORT, "stats": _plain(stats)}, indent=2, default=str),
        encoding="utf-8")
    log.info("done: %s", json.dumps(REPORT["sources"], default=str)[:500])
    return 0


if __name__ == "__main__":
    sys.exit(main())
