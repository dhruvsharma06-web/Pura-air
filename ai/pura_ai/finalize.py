"""Blend LightGBM and the network, set interval widths, export, score once.

Blend weight: chosen on validation homes. Interval width: calibration homes.
Everything in reports/forecast_final.json under "test" comes from homes that
no choice ever looked at. Usage: python -m pura_ai.finalize
"""
from __future__ import annotations

import json
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
import torch

from . import dalton, dataset as S, features as F
from .train_forecast import baselines, boot_ci, score
from .train_seq import CTX, DEV, AirNet, channels

ROOT = Path(__file__).resolve().parents[1]
MODELS, REPORTS = ROOT / "models", ROOT / "reports"


class Ensemble(torch.nn.Module):
    def __init__(self, states):
        super().__init__()
        self.nets = torch.nn.ModuleList()
        for st in states:
            n = AirNet(); n.load_state_dict(st); self.nets.append(n)

    def forward(self, x, s, h):
        return torch.stack([n(x, s, h) for n in self.nets]).mean(0)


@torch.no_grad()
def net_table(ens, d: pd.DataFrame) -> np.ndarray:
    """[rows, 3 horizons, 3 quantiles] in log space for the rows of `d`, NaN where no series."""
    out = np.full((len(d), 3, 3), np.nan, "float32")
    pos = d.reset_index(drop=True).groupby("key").indices
    for key, site, g in dalton.series(dalton.load_readings()):
        if key not in pos: continue
        r = F.regular(g); x = np.concatenate([np.full((CTX, 6), np.nan, "float32"), channels(r)])
        rows = pos[key]; ts = d["ts"].to_numpy()[rows]
        at = r.index.get_indexer(ts) + CTX
        assert (at >= CTX).all(), key
        s = d["pm_s5"].to_numpy("float32")[rows]
        hr = (pd.DatetimeIndex(ts).hour + pd.DatetimeIndex(ts).minute / 60).to_numpy() / 24 * 2 * np.pi
        for k in range(0, len(rows), 4096):
            sl = slice(k, k + 4096)
            xb = torch.from_numpy(x[at[sl][:, None] + np.arange(-CTX + 1, 1)]).to(DEV)
            sb = torch.from_numpy(s[sl]).to(DEV); hb = torch.from_numpy(np.stack([np.sin(hr[sl]), np.cos(hr[sl])], 1).astype("float32")).to(DEV)
            out[rows[sl]] = (ens(xb, sb, hb) + sb[:, None, None]).cpu().numpy()
    return out


def warn(y, p, hi, now, line, limit=60.0) -> dict:
    """Air is still under AQI 100 now. Did we say it would cross, and did it?"""
    m = now < limit
    t = y[m] >= limit
    def pr(hit):
        tp = int((hit & t).sum())
        return {"warnings": int(hit.sum()), "precision": tp / max(1, int(hit.sum())), "recall": tp / max(1, int(t.sum()))}
    return {"chances": int(m.sum()), "crossings": int(t.sum()), "middle_forecast": pr(p[m] >= limit), "upper_range": pr(hi[m] >= limit),
            "straight_line": pr(line[m] >= limit)}


def main() -> None:
    meta = json.loads((MODELS / "fc_meta.json").read_text()); cols = meta["features"]
    d = S.forecast_table(5); d = d[d["role"] != "train"].reset_index(drop=True)
    d[cols] = F.mask_short(d[cols], d["avail"].to_numpy())
    ck = torch.load(MODELS / "airnet.pt", map_location="cpu"); ens = Ensemble(ck["states"]).eval().to(DEV)
    nt = net_table(ens, d)
    rep = {"version": "fc-1.0.0", "net_seeds": len(ck["states"]), "net_best_epochs": ck["epochs"], "horizons": {}, "sites": {r: sorted(g["site"].unique()) for r, g in d.groupby("role")},
           "sensor_days": {r: int(g.groupby(["key", g["ts"].dt.date]).ngroups) for r, g in d.groupby("role")}}
    weights, cal = {}, {}
    for i, h in enumerate(F.HORIZONS):
        q = np.stack([d["pm_s5"].to_numpy(float) + lgb.Booster(model_file=str(MODELS / f"fc_h{h}_q{k}.txt")).predict(d[cols]) for k in (10, 50, 90)], 1)
        ok = d[f"y{h}"].notna().to_numpy() & np.isfinite(nt[:, i, 1]); y = d[f"y{h}"].to_numpy(float)
        R = {r: ok & (d["role"] == r).to_numpy() for r in ("valid", "calib", "test")}
        grid = np.arange(0, 1.01, .05)
        vm = [np.abs(np.expm1((1 - w) * q[R["valid"], 1] + w * nt[R["valid"], i, 1]) - y[R["valid"]]).mean() for w in grid]
        w = float(grid[int(np.argmin(vm))]); weights[str(h)] = w
        b = np.sort((1 - w) * q + w * nt[:, i], axis=1)
        ly = np.log1p(np.clip(y, 0, None)); m = R["calib"] if R["calib"].any() else R["valid"]
        c = float(np.quantile(np.maximum(b[m, 0] - ly[m], ly[m] - b[m, 2]), .8)); cal[str(h)] = c
        t = R["test"]; T = d[t]; yt = y[t]; bl = baselines(T, h); grp = (T["key"] + T["ts"].dt.date.astype(str)).to_numpy()
        lo, hi = np.expm1(np.minimum(b[t, 0] - c, b[t, 1])), np.expm1(np.maximum(b[t, 2] + c, b[t, 1]))
        def pack(p): return score(yt, np.clip(np.expm1(p), 0, 999))
        p = np.clip(np.expm1(b[t, 1]), 0, 999); per = bl["persistence"]
        lev = np.digitize(per, [30, 60, 120])
        mv = (np.abs(T["pm_d12"].to_numpy(float)) >= .2) & (per >= 15)
        up = yt >= np.maximum(60, per * 1.3)                # a real rise into Moderate or worse
        rep["horizons"][h] = {"net_weight": w, "test_rows": int(t.sum()), "blend": score(yt, p), "lightgbm": pack(q[t, 1]), "network": pack(nt[t, i, 1]),
            "persistence": score(yt, per), "straight_line": score(yt, bl["straight_line"]),
            "log_mae": {"blend": float(np.abs(np.log1p(p) - ly[t]).mean()), "persistence": float(np.abs(np.log1p(per) - ly[t]).mean())},
            "skill_vs_persistence": float(1 - np.abs(yt - p).mean() / np.abs(yt - per).mean()), "skill_ci95": boot_ci(yt, p, per, grp),
            "skill_vs_straight_line": float(1 - np.abs(yt - p).mean() / np.abs(yt - bl["straight_line"]).mean()),
            "by_level_now": {n: {"n": int((lev == k).sum()), "mae": float(np.abs(yt - p)[lev == k].mean()), "persistence": float(np.abs(yt - per)[lev == k].mean())} for k, n in enumerate(["<30", "30-60", "60-120", ">120"]) if (lev == k).any()},
            "air_already_moving": {"n": int(mv.sum()), "mae": float(np.abs(yt - p)[mv].mean()), "persistence": float(np.abs(yt - per)[mv].mean())},
            "same_aqi_band": float((np.digitize(p, [30, 60, 90, 120, 250]) == np.digitize(yt, [30, 60, 90, 120, 250])).mean()),
            "same_aqi_band_persistence": float((np.digitize(per, [30, 60, 90, 120, 250]) == np.digitize(yt, [30, 60, 90, 120, 250])).mean()),
            "interval80": {"coverage": float(((yt >= lo) & (yt <= hi)).mean()), "median_width": float(np.median(hi - lo)), "coverage_per_site": {s: float(((yt >= lo) & (yt <= hi))[T["site"].to_numpy() == s].mean()) for s in T["site"].unique()}},
            "big_rises": {"n": int(up.sum()), "upper_band_warned": float((hi[up] >= 60).mean()) if up.any() else None},
            "early_warning": warn(yt, p, hi, per, bl["straight_line"]),
            "per_site": {s: {"n": int((T["site"] == s).sum()), "mae": float(np.abs(yt - p)[(T["site"] == s).to_numpy()].mean()), "persistence": float(np.abs(yt - per)[(T["site"] == s).to_numpy()].mean())} for s in T["site"].unique()}}
        o = rep["horizons"][h]; print(h, "w", w, "blend", {k: round(v, 3) for k, v in o["blend"].items()}, "lgb", round(o["lightgbm"]["mae"], 3), "net", round(o["network"]["mae"], 3), "pers", round(o["persistence"]["mae"], 3), "skill", round(o["skill_vs_persistence"], 3), o["skill_ci95"], "cov", round(o["interval80"]["coverage"], 3), "band", round(o["same_aqi_band"], 3), round(o["same_aqi_band_persistence"], 3), flush=True)
    ens = ens.cpu(); ex = (torch.randn(2, CTX, 6), torch.randn(2), torch.randn(2, 2))
    torch.onnx.export(ens, ex, str(MODELS / "airnet.onnx"), input_names=["x", "s", "h"], output_names=["d"], opset_version=17,
                      dynamic_axes={"x": {0: "b"}, "s": {0: "b"}, "h": {0: "b"}, "d": {0: "b"}}, dynamo=False)
    import onnxruntime as ort
    xs = torch.randn(4, CTX, 6); xs[:, :50] = float("nan"); xs[1, :, 5] = float("nan"); xs[2, -1, 3:] = float("nan"); s, hh = torch.randn(4), torch.randn(4, 2)
    o = ort.InferenceSession(str(MODELS / "airnet.onnx")).run(None, {"x": xs.numpy(), "s": s.numpy(), "h": hh.numpy()})[0]
    with torch.no_grad(): diff = float(np.abs(o - ens(xs, s, hh).numpy()).max())
    print("onnx max diff", diff)
    assert np.isfinite(o).all() and diff < 1e-3
    # Only now may the live engine start using the network.
    choice = json.loads((REPORTS / "seq_choice.json").read_text())
    meta.update(calibration=cal, net_weight=weights, trained_on="real Indian homes" + (" and simulated Mumbai rooms" if choice.get("chosen_sim_share") else ""))
    (MODELS / "fc_meta.json").write_text(json.dumps(meta, indent=1)); (REPORTS / "forecast_final.json").write_text(json.dumps(rep, indent=1, default=str))


if __name__ == "__main__":
    main()
