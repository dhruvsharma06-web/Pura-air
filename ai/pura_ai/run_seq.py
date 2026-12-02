"""Decide fairly whether simulated rooms help, then train the final ensemble.

Both options get the same seed and budget; validation homes choose.
"""
import json
import subprocess
import sys
from pathlib import Path

import torch

ROOT = Path(__file__).resolve().parents[1]
PY = [sys.executable, "-u", "-m", "pura_ai.train_seq", "--epochs", "70", "--patience", "14", "--batches", "300"]


def run(sim, first, n, tag):
    subprocess.run(PY + ["--sim", str(sim), "--first", str(first), "--seeds", str(n), "--tag", tag], cwd=ROOT, check=True)
    return torch.load(ROOT / "models" / f"airnet{tag}.pt", map_location="cpu")


a, b = run(0.3, 0, 1, "_sim"), run(0.0, 0, 1, "_real")
sim = 0.3 if a["valid"][0] <= b["valid"][0] else 0.0
best = a if sim else b
print("CHOSE sim =", sim, a["valid"], b["valid"], flush=True)
more = run(sim, 1, 2, "_more")
out = {k: best[k] + more[k] for k in ("states", "valid", "epochs")}
torch.save(out, ROOT / "models" / "airnet.pt")
(ROOT / "reports" / "seq_choice.json").write_text(json.dumps({"valid_mae_with_sim": a["valid"], "valid_mae_real_only": b["valid"], "chosen_sim_share": sim, "valid": out["valid"], "best_epochs": out["epochs"]}))
print("ALL DONE", out["valid"], out["epochs"])
