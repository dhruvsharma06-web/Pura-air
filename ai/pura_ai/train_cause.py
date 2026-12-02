"""Train and honestly score the "what is changing the air" model.

Three views, all by whole diary event (median of its minutes), never by random
rows: A) new home, leave one home out; B) known home, new days; C) final test
homes, scored once. Usage: python -m pura_ai.train_cause
"""
from __future__ import annotations

import json
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, balanced_accuracy_score, confusion_matrix, f1_score, precision_recall_fscore_support

from . import dataset as S

ROOT = Path(__file__).resolve().parents[1]
MODELS, REPORTS = ROOT / "models", ROOT / "reports"
L = S.LABELS
P = dict(objective="multiclass", num_class=len(L), learning_rate=0.04, num_leaves=15, min_child_samples=40,
         feature_fraction=0.5, bagging_fraction=0.7, bagging_freq=1, lambda_l2=10.0, verbosity=-1, seed=7,
         deterministic=True, force_row_wise=True, num_threads=8)
ROUNDS = 220
# Absolute levels differ by home and season; keep shape, size mix and time of day.
SKIP = {"temp", "hum", "co2", "pm_now", "pm_s5"}


def units(d: pd.DataFrame) -> pd.Series:
    """Evaluation unit: a diary event on a sensor, or an unexplained rise (30 min) on a sensor."""
    half = d["ts"].dt.floor("30min").astype(str)
    return d["key"] + "|" + np.where(d["label"].eq("normal"), "q" + half, "e" + d["event"].astype(str))


def wts(d: pd.DataFrame) -> np.ndarray:
    u = units(d)
    w = 1 / u.map(u.value_counts()).to_numpy(float)            # each event counts once
    tot = pd.Series(w).groupby(d["label"].to_numpy()).transform("sum").to_numpy()
    n = d["label"].nunique()
    return w / tot * len(d) / n * d["label"].map({"normal": 1.2, "cooking": 1.2, "smoke": .9, "dust": .7}).to_numpy()


def fit(d, cols):
    return lgb.train(P, lgb.Dataset(d[cols], d["label"].map(L.index).astype(int), weight=wts(d)), ROUNDS)


def by_unit(d, prob):
    f = pd.DataFrame(prob, columns=L); f["u"] = units(d).to_numpy(); f["y"] = d["label"].to_numpy(); f["site"] = d["site"].to_numpy()
    g = f.groupby("u")
    out = g[L].mean(); out["y"] = g["y"].first(); out["site"] = g["site"].first()
    return out


def report(e: pd.DataFrame) -> dict:
    y = e["y"].to_numpy(); p = np.array(L)[e[L].to_numpy().argmax(1)]
    pr, rc, f1, n = precision_recall_fscore_support(y, p, labels=L, zero_division=0)
    have = [c for c in L if (y == c).any()]
    return {"units": int(len(e)), "accuracy": float((y == p).mean()), "macro_f1_present_classes": float(f1_score(y, p, labels=have, average="macro", zero_division=0)),
            "balanced_accuracy": float(balanced_accuracy_score(y, p)),
            "per_class": {c: {"precision": float(pr[i]), "recall": float(rc[i]), "f1": float(f1[i]), "n": int(n[i]),
                              "avg_precision": float(average_precision_score(y == c, e[c])) if (y == c).any() else None} for i, c in enumerate(L)},
            "confusion_rows_true": confusion_matrix(y, p, labels=L).tolist(),
            "activity_vs_quiet_f1": float(f1_score(y != "normal", p != "normal"))}


def main() -> None:
    d = S.cause_table(1)
    cols = [c for c in d.columns if c not in {"ts", "key", "site", "role", "label", "event"} | SKIP]
    dev, te = d[d["role"] != "test"].reset_index(drop=True), d[d["role"] == "test"].reset_index(drop=True)
    ev_sites = dev.loc[dev["label"] != "normal", "site"].unique()
    rep = {"model": "cz-1.0.0", "labels": L, "data": {r: x.assign(u=units(x)).groupby(["site", "label"])["u"].nunique().unstack(fill_value=0).to_dict("index") for r, x in (("dev", dev), ("test", te))}}
    loso = []
    for s in ev_sites:
        a, b = dev[dev["site"] != s], dev[dev["site"] == s]
        if a["label"].nunique() < 3: continue
        loso.append(by_unit(b, fit(a, cols).predict(b[cols])))
    A = pd.concat(loso); rep["A_new_home"] = report(A)
    day = dev["ts"].dt.date.astype(str) + dev["site"]
    fold = day.map({k: i % 5 for i, k in enumerate(np.random.default_rng(3).permutation(day.unique()))})
    B = pd.concat([by_unit(dev[fold == k], fit(dev[fold != k], cols).predict(dev[fold == k][cols])) for k in range(5)])
    rep["B_known_home_new_days"] = report(B)
    # Name a cause only above a confidence where, on unseen homes, that name was
    # right at least 70% of the time over 10 or more rises. A class that never
    # reaches that bar is never shown as certain.
    thr = {}
    for c in L[1:]:
        thr[c] = 1.1
        for t in np.arange(.30, .97, .01):
            m = (A[c] >= t) & (A[L].idxmax(axis=1) == c)
            if m.sum() < 10: break
            if (A["y"][m] == c).mean() >= .70:
                thr[c] = round(float(t), 2); break
    def named(e):
        lab = e[L[1:]].idxmax(axis=1); val = e[L[1:]].max(axis=1)
        return lab.where((val >= lab.map(thr)) & (val > e["normal"]), None)
    def named_report(e):
        n = named(e); k = n.notna()
        return {"rises": int(len(e)), "named": int(k.sum()), "right_when_named": float((n[k] == e["y"][k]).mean()) if k.any() else None,
                "share_of_cooking_named": float(((n == "cooking") & (e["y"] == "cooking")).sum() / max(1, (e["y"] == "cooking").sum())),
                "by_name": {c: {"n": int((n == c).sum()), "right": float((e["y"][n == c] == c).mean()) if (n == c).any() else None} for c in L[1:]}}
    rep["thresholds"] = thr; rep["named_A_tuned_here"] = named_report(A); rep["named_B"] = named_report(B)
    m = fit(dev, cols)
    C = by_unit(te, m.predict(te[cols])); rep["C_test_homes"] = report(C); rep["named_C_test_homes"] = named_report(C)
    rep["baseline_always_normal_accuracy"] = {"A": float((A["y"] == "normal").mean())}
    rep["top_features"] = pd.Series(m.feature_importance("gain"), cols).sort_values(ascending=False).head(12).index.tolist()
    MODELS.mkdir(exist_ok=True); REPORTS.mkdir(exist_ok=True)
    m.save_model(str(MODELS / "cause.txt"))
    (MODELS / "cause_meta.json").write_text(json.dumps({"version": "cz-1.0.0", "labels": L, "features": cols, "threshold": thr}, indent=1))
    (REPORTS / "cause.json").write_text(json.dumps(rep, indent=1, default=str))
    for k in ("A_new_home", "B_known_home_new_days", "C_test_homes"):
        r = rep[k]; print(k, r["units"], "acc", round(r["accuracy"], 3), "mF1", round(r["macro_f1_present_classes"], 3), "act/quiet F1", round(r["activity_vs_quiet_f1"], 3))
        for c in L: print("   ", c, {a: round(b, 2) if b is not None else None for a, b in r["per_class"][c].items()})
        print(r["confusion_rows_true"])
    for k in ("thresholds", "named_A_tuned_here", "named_B", "named_C_test_homes"): print(k, rep[k])
    print(rep["top_features"])


if __name__ == "__main__":
    main()
