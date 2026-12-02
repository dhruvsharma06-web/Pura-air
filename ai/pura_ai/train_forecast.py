"""Train and honestly score the PM2.5 forecast.

Homes are split before training (see dalton.TEST_SITES). Test homes are scored
once, with the configuration chosen on validation homes.
Usage: python -m pura_ai.train_forecast [--step 5] [--no-nn]
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

from . import dataset as S
from . import features as F
from .features import HORIZONS

ROOT = Path(__file__).resolve().parents[1]
MODELS, REPORTS = ROOT / "models", ROOT / "reports"
QS = (0.1, 0.5, 0.9)
BASE = dict(objective="quantile", learning_rate=0.05, num_leaves=63, min_child_samples=250,
            feature_fraction=0.6, bagging_fraction=0.7, bagging_freq=1, lambda_l2=4.0,
            max_bin=255, verbosity=-1, seed=7, deterministic=True, force_row_wise=True, num_threads=12)
GRID = [dict(), dict(num_leaves=31, min_child_samples=500)]


def weights(d: pd.DataFrame) -> np.ndarray:
    """Each home counts by the square root of its size, so one big home cannot dominate."""
    n = d["site"].map(d["site"].value_counts())
    w = 1 / np.sqrt(n.to_numpy(float))
    return w / w.mean()


def fit(tr, va, cols, h, q, extra):
    def part(d):
        ok = d[f"y{h}"].notna()
        d = d[ok]
        y = np.log1p(d[f"y{h}"]) - d["pm_s5"]
        return d, y
    a, ya = part(tr); b, yb = part(va)
    p = {**BASE, **extra, "alpha": q}
    m = lgb.train(p, lgb.Dataset(a[cols], ya, weight=weights(a), free_raw_data=False), 3000,
                  valid_sets=[lgb.Dataset(b[cols], yb, weight=weights(b))],
                  callbacks=[lgb.early_stopping(100, verbose=False)])
    return m


def predict(m, d, cols):
    return np.clip(np.expm1(d["pm_s5"].to_numpy(float) + m.predict(d[cols], num_iteration=m.best_iteration)), 0, 999)


def score(y, p) -> dict:
    e = p - y
    return {"mae": float(np.abs(e).mean()), "rmse": float(np.sqrt((e ** 2).mean())),
            "median_ae": float(np.median(np.abs(e))),
            "r2": float(1 - (e ** 2).sum() / ((y - y.mean()) ** 2).sum()),
            "within_10ug": float((np.abs(e) <= 10).mean())}


def baselines(d, h) -> dict:
    now = d["now_s5"].to_numpy(float)
    return {"persistence": now, "straight_line": np.clip(now + d["lin"].fillna(0).to_numpy(float) * h, 0, 500)}


def boot_ci(y, p, base, groups, n=300) -> list:
    """Bootstrap whole sensor-days, not rows: neighbours in time are not independent."""
    rng = np.random.default_rng(0)
    g = pd.DataFrame({"g": groups, "a": np.abs(y - p), "b": np.abs(y - base)}).groupby("g").agg(a=("a", "sum"), b=("b", "sum"))
    a, b = g["a"].to_numpy(), g["b"].to_numpy()
    s = [1 - a[i].sum() / b[i].sum() for i in (rng.integers(0, len(g), len(g)) for _ in range(n))]
    return [float(np.quantile(s, .025)), float(np.quantile(s, .975))]


def main() -> None:
    ap = argparse.ArgumentParser(); ap.add_argument("--step", type=int, default=5); a = ap.parse_args()
    MODELS.mkdir(exist_ok=True); REPORTS.mkdir(exist_ok=True)
    t0 = time.time()
    d = S.forecast_table(a.step); cols = S.feature_names(d)
    tr, va, ca, te = (d[d["role"] == r] for r in ("train", "valid", "calib", "test"))
    # A quarter of training rows forget early history, like a device after a restart.
    rng = np.random.default_rng(5)
    hist = np.where(rng.random(len(tr)) < .25, rng.integers(F.WARMUP_MIN, F.MAX_HISTORY, len(tr)), F.MAX_HISTORY)
    tr = tr.copy(); tr[cols] = F.mask_short(tr[cols], np.minimum(hist, tr["avail"].to_numpy()))
    va, ca, te = (x.assign(**F.mask_short(x[cols], x["avail"].to_numpy()).to_dict("series")) for x in (va, ca, te))
    print(len(tr), len(va), len(ca), len(te), "rows", len(cols), "features", flush=True)
    rep = {"model": "fc-1.0.0", "data": {"source": "DALTON indoor India, 1-minute", "rows": {"train": len(tr), "valid": len(va), "calib": len(ca), "test": len(te)},
           "sites": {r: sorted(x["site"].unique().tolist()) for r, x in (("train", tr), ("valid", va), ("calib", ca), ("test", te))},
           "sensor_days": {r: int(x.groupby(["key", x["ts"].dt.date]).ngroups) for r, x in (("train", tr), ("valid", va), ("calib", ca), ("test", te))}},
           "target": "5-minute mean PM2.5 centred on t+h", "horizons": {}}
    meta = {"version": "fc-1.0.0", "features": cols, "calibration": {}}
    for h in HORIZONS:
        # pick the configuration on validation homes only
        best = None
        for extra in GRID:
            m = fit(tr, va, cols, h, 0.5, extra)
            v = va[va[f"y{h}"].notna()]
            mae = float(np.abs(predict(m, v, cols) - v[f"y{h}"]).mean())
            print(h, extra, m.best_iteration, round(mae, 3), flush=True)
            if best is None or mae < best[0]: best = (mae, extra, m)
        ms = {0.5: best[2]}
        for q in (0.1, 0.9): ms[q] = fit(tr, va, cols, h, q, best[1])
        # Conformal widening learnt on homes used for nothing else (log space).
        v = ca[ca[f"y{h}"].notna()]
        ly = np.log1p(v[f"y{h}"].to_numpy(float))
        lo, hi = (np.log1p(predict(ms[q], v, cols)) for q in (0.1, 0.9))
        cq = float(np.quantile(np.maximum(lo - ly, ly - hi), min(1.0, 0.8 * (1 + 1 / len(ly)))))
        meta["calibration"][str(h)] = cq
        t = te[te[f"y{h}"].notna()]
        y = t[f"y{h}"].to_numpy(float); p = predict(ms[0.5], t, cols)
        lo = np.expm1(np.log1p(predict(ms[0.1], t, cols)) - cq); hi = np.expm1(np.log1p(predict(ms[0.9], t, cols)) + cq)
        bl = baselines(t, h)
        grp = t["key"] + t["ts"].dt.date.astype(str)
        moving = (np.abs(t["pm_d12"].to_numpy(float)) >= 0.2) & (bl["persistence"] >= 15)   # past only: air already moving
        out = {"config": best[1], "trees": ms[0.5].best_iteration, "valid_mae": best[0], "test_rows": len(t), "model": score(y, p),
               **{k: score(y, b) for k, b in bl.items()},
               "skill_vs_persistence": float(1 - np.abs(y - p).mean() / np.abs(y - bl["persistence"]).mean()),
               "skill_ci95": boot_ci(y, p, bl["persistence"], grp),
               "skill_vs_straight_line": float(1 - np.abs(y - p).mean() / np.abs(y - bl["straight_line"]).mean()),
               "when_air_is_already_moving": {"share": float(moving.mean()), "model_mae": float(np.abs(y - p)[moving].mean()), "persistence_mae": float(np.abs(y - bl["persistence"])[moving].mean())},
               "interval80_coverage": float(((y >= lo) & (y <= hi)).mean()), "interval80_width": float((hi - lo).mean()),
               "per_site": {s: {"n": int(len(i)), "model_mae": float(np.abs(y - p)[i].mean()), "persistence_mae": float(np.abs(y - bl["persistence"])[i].mean())}
                            for s, i in pd.Series(range(len(t))).groupby(t["site"].to_numpy()).indices.items()}}
        rep["horizons"][h] = out
        print(h, json.dumps(out["model"]), json.dumps(out["persistence"]), out["skill_vs_persistence"], out["interval80_coverage"], flush=True)
        for q, m in ms.items(): m.save_model(str(MODELS / f"fc_h{h}_q{int(q*100)}.txt"), num_iteration=m.best_iteration)
    imp = pd.Series(ms[0.5].feature_importance("gain"), cols).sort_values(ascending=False)
    rep["top_features_last_horizon"] = imp.head(12).index.tolist(); rep["train_seconds"] = round(time.time() - t0)
    (MODELS / "fc_meta.json").write_text(json.dumps(meta, indent=1)); (REPORTS / "forecast.json").write_text(json.dumps(rep, indent=1))
    print("DONE", rep["train_seconds"])


if __name__ == "__main__":
    main()
