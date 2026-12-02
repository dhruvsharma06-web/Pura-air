"""Sequence network for the forecast: dilated causal convolutions with
attention pooling, quantile outputs, trained on GPU with early stopping.
Real training homes plus simulated Mumbai rooms; chosen on real validation homes.
Usage: python -m pura_ai.train_seq --epochs 80 --sim 0.3 --seeds 3
"""
from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from torch import nn

from . import dalton, features as F, simulate
from .dataset import role

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "data" / "cache"
CTX = 120
QS = torch.tensor([0.1, 0.5, 0.9])
DEV = "cuda" if torch.cuda.is_available() else "cpu"


def channels(r: pd.DataFrame) -> np.ndarray:
    """Raw per-minute inputs [T, 6], NaN where missing. Scaling happens in the net."""
    return np.stack([np.log1p(r["pm1"]), np.log1p(r["pm25"]), np.log1p(r["pm10"]),
                     r["temperature_c"] / 10, r["humidity_pct"] / 25, np.log(r["co2_ppm"].clip(lower=250))], 1).astype("float32")


def pack(r: pd.DataFrame, g: pd.DataFrame):
    y = np.log1p(F.targets(g[F.CHANNELS].astype("float64").resample("1min").mean())).to_numpy("float32")
    s5 = np.log1p(F.smooth(r["pm25"])).to_numpy("float32")
    ok = (F.usable(r) & pd.Series(np.isfinite(s5), r.index) & np.isfinite(y).all(1)).to_numpy()
    hr = (r.index.hour + r.index.minute / 60).to_numpy("float32") / 24 * 2 * math.pi
    return channels(r), s5, y, ok, np.stack([np.sin(hr), np.cos(hr)], 1).astype("float32")


class Bank:
    """Every series laid end to end on the GPU; windows are gathered by index."""
    def __init__(self, items, step: int):
        X, S, Y, H, idx, w, off = [], [], [], [], [], [], CTX
        X.append(np.full((CTX, 6), np.nan, "float32")); S.append(np.zeros(CTX, "float32")); Y.append(np.zeros((CTX, 3), "float32")); H.append(np.zeros((CTX, 2), "float32"))
        self.meta = []
        for key, site, (x, s, y, ok, h) in items:
            i = np.flatnonzero(ok); i = i[i % step == 0]
            idx.append(i + off); w.append(np.full(len(i), 1.0)); self.meta += [(key, site)] * len(i)
            pad = np.full((CTX, 6), np.nan, "float32")
            X += [x, pad]; S += [s, np.zeros(CTX, "float32")]; Y += [y, np.zeros((CTX, 3), "float32")]; H += [h, np.zeros((CTX, 2), "float32")]
            off += len(x) + CTX
        self.x = torch.from_numpy(np.concatenate(X)).to(DEV); self.s = torch.from_numpy(np.concatenate(S)).to(DEV)
        self.y = torch.from_numpy(np.concatenate(Y)).to(DEV); self.h = torch.from_numpy(np.concatenate(H)).to(DEV)
        self.idx = torch.from_numpy(np.concatenate(idx)).to(DEV)
        site = pd.Series([m[1] for m in self.meta]); n = site.map(site.value_counts()).to_numpy(float)
        self.w = torch.tensor((1 / np.sqrt(n)) / (1 / np.sqrt(n)).mean(), dtype=torch.float32, device=DEV)
        self.back = torch.arange(-CTX + 1, 1, device=DEV)

    def __len__(self): return len(self.idx)

    def batch(self, j):
        i = self.idx[j]
        return self.x[i[:, None] + self.back], self.s[i], self.y[i], self.h[i], self.w[j]


class Block(nn.Module):
    def __init__(self, d, dil, drop):
        super().__init__()
        self.pad = 2 * dil
        self.c1 = nn.Conv1d(d, 2 * d, 3, dilation=dil); self.c2 = nn.Conv1d(d, d, 1)
        self.n = nn.GroupNorm(8, d); self.drop = nn.Dropout(drop)

    def forward(self, x):
        h = nn.functional.glu(self.c1(nn.functional.pad(self.n(x), (self.pad, 0))), 1)
        return x + self.drop(self.c2(h))


class AirNet(nn.Module):
    """Input: [B, 120, 6] raw channels with NaN gaps, log smoothed PM now, time of day."""
    def __init__(self, d=96, drop=0.15):
        super().__init__()
        self.inp = nn.Conv1d(6 + 6 + 2 + 1, d, 1)
        # Full minute detail first, then half rate for the long view.
        self.fine = nn.ModuleList(Block(d, k, drop) for k in (1, 2, 4))
        self.down = nn.Conv1d(d, d, 2, stride=2)
        self.blocks = nn.ModuleList(Block(d, k, drop) for k in (1, 2, 4, 8, 16, 1, 2, 4))
        self.att = nn.Linear(d, 1)
        self.head = nn.Sequential(nn.Linear(2 * d + 8, 128), nn.SiLU(), nn.Dropout(drop), nn.Linear(128, 9))
        pos = torch.linspace(-1, 0, CTX)
        self.register_buffer("pos", pos)

    def forward(self, x, s, h):
        m = torch.isfinite(x)
        z = torch.nan_to_num(x, nan=0.0)
        ref = torch.stack([s, s, s], 1)                                  # PM relative to the level now
        last = z[:, -1, 3:]; have = m[:, -1, 3:].float()
        pm = (z[..., :3] - ref[:, None]) * m[..., :3]
        env = (z[..., 3:] - last[:, None]) * m[..., 3:] * have[:, None] * 3
        mix = torch.stack([z[..., 0] - z[..., 1], z[..., 2] - z[..., 1]], -1) * (m[..., 1:2] & m[..., :1]).float()
        feat = torch.cat([pm, env, m.float(), mix, self.pos[None, :, None].expand(x.shape[0], -1, 1)], -1).transpose(1, 2)
        e = self.inp(feat)
        for b in self.fine: e = b(e)
        e = self.down(e)
        for b in self.blocks: e = b(e)
        a = torch.softmax(self.att(e.transpose(1, 2)).squeeze(-1), 1)
        pool = (e * a[:, None]).sum(-1)
        ctx = torch.cat([e[..., -1], pool, s[:, None] - 3.5, h, (last - torch.tensor([2.8, 2.6, 6.5], device=x.device)) * have, m[..., 1].float().mean(1, keepdim=True), have[:, :1]], 1)
        o = self.head(ctx).view(-1, 3, 3)
        mid = o[..., 1]
        return torch.stack([mid - nn.functional.softplus(o[..., 0]), mid, mid + nn.functional.softplus(o[..., 2])], -1)  # delta in log space


def pinball(p, y, w):
    e = y[..., None] - p
    q = QS.to(p.device)
    return (torch.maximum(q * e, (q - 1) * e).mean((1, 2)) * w).mean()


def augment(x, s):
    B = x.shape[0]
    # forget a random amount of early history, as after a restart
    cut = torch.where(torch.rand(B, device=x.device) < .3, (torch.rand(B, device=x.device) * (CTX - 20)).long(), torch.zeros(B, dtype=torch.long, device=x.device))
    gone = torch.arange(CTX, device=x.device)[None] < cut[:, None]
    x = x.masked_fill(gone[..., None], float("nan"))
    # sensor families can be missing or biased
    drop = torch.rand(B, 1, 1, device=x.device) < .08
    x = torch.cat([x[..., :5], x[..., 5:].masked_fill(drop, float("nan"))], -1)
    x = x + torch.randn_like(x) * torch.tensor([.02, .02, .02, .006, .01, .004], device=x.device)
    return x


@torch.no_grad()
def predict(net, bank, bs=2048):
    net.eval(); out = []
    for k in range(0, len(bank), bs):
        j = torch.arange(k, min(k + bs, len(bank)), device=DEV)
        x, s, _, h, _ = bank.batch(j)
        out.append((net(x, s, h) + s[:, None, None]).cpu())
    return torch.cat(out).numpy()


def mae(p, y): return np.abs(np.expm1(p[..., 1]) - np.expm1(y)).mean(0)


def train_one(real, sim, va, a, seed):
    torch.manual_seed(seed); np.random.seed(seed)
    net = AirNet().to(DEV); ema = AirNet().to(DEV); ema.load_state_dict(net.state_dict())
    opt = torch.optim.AdamW(net.parameters(), lr=2e-3, weight_decay=0.02)
    bs = 768; per = min(len(real) // bs, a.batches); total = a.epochs * per
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, 2e-3, total_steps=total, pct_start=.1)
    yv = va.y[va.idx].cpu().numpy(); best = (9e9, None, -1); hist = []; t0 = time.time()
    for ep in range(a.epochs):
        net.train(); perm = torch.randperm(len(real), device=DEV); tot = 0.0
        for k in range(per):
            x, s, y, h, w = real.batch(perm[k * bs:(k + 1) * bs])
            if sim is not None and a.sim > 0:
                n = int(bs * a.sim); xs, ss, ys, hs, ws = sim.batch(torch.randint(len(sim), (n,), device=DEV))
                x, s, y, h, w = torch.cat([x, xs]), torch.cat([s, ss]), torch.cat([y, ys]), torch.cat([h, hs]), torch.cat([w, ws])
            with torch.autocast(DEV, torch.bfloat16, enabled=DEV == "cuda"):
                p = net(augment(x, s), s, h)
            loss = pinball(p.float(), y - s[:, None], w)
            opt.zero_grad(); loss.backward(); nn.utils.clip_grad_norm_(net.parameters(), 1.0); opt.step(); sched.step(); tot += loss.item()
            with torch.no_grad():
                d = min(.999, (ep * per + k + 1) / (ep * per + k + 50))
                for e, q in zip(ema.parameters(), net.parameters()): e.lerp_(q, 1 - d)
        pv = predict(ema, va); m = mae(pv, yv)
        logmae = float(np.abs(pv[..., 1] - yv).mean())
        hist.append({"epoch": ep, "train_loss": tot / per, "valid_mae": m.tolist(), "valid_log_mae": logmae})
        if m.mean() < best[0]: best = (float(m.mean()), {k: v.detach().cpu().clone() for k, v in ema.state_dict().items()}, ep)
        print(f"seed {seed} ep {ep:3d} loss {tot/per:.4f} valid {np.round(m,3)} log {logmae:.4f} best@{best[2]} {time.time()-t0:.0f}s", flush=True)
        if ep - best[2] >= a.patience: break
    return best, hist


def load_items(step_ignored=1):
    CACHE.mkdir(exist_ok=True)
    real = []
    for key, site, g in dalton.series(dalton.load_readings()):
        real.append((key, site, pack(F.regular(g), g)))
    return real


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs", type=int, default=80); ap.add_argument("--patience", type=int, default=20)
    ap.add_argument("--batches", type=int, default=400); ap.add_argument("--sim", type=float, default=.3)
    ap.add_argument("--rooms", type=int, default=240); ap.add_argument("--seeds", type=int, default=3); ap.add_argument("--first", type=int, default=0); ap.add_argument("--tag", default="")
    a = ap.parse_args()
    torch.backends.cudnn.benchmark = True
    print("device", DEV, flush=True)
    items = load_items()
    real = Bank([i for i in items if role(i[1]) == "train"], 2); va = Bank([i for i in items if role(i[1]) == "valid"], 5)
    sim = None
    if a.sim > 0:
        sims = [(f"sim{k}", f"sim{k}", pack(F.regular(f), f)) for k, f in enumerate(simulate.fleet(a.rooms, 7))]
        sim = Bank(sims, 3)
    print("windows: real", len(real), "valid", len(va), "sim", len(sim) if sim else 0, "params", sum(p.numel() for p in AirNet().parameters()), flush=True)
    runs = []
    for sd in range(a.first, a.first + a.seeds):
        best, hist = train_one(real, sim, va, a, sd); runs.append((best, hist))
    torch.save({"states": [b[1] for b, _ in runs], "valid": [b[0] for b, _ in runs], "epochs": [b[2] for b, _ in runs]}, ROOT / "models" / f"airnet{a.tag}.pt")
    (ROOT / "reports" / f"seq{a.tag}.json").write_text(json.dumps({"args": vars(a), "valid_best": [b[0] for b, _ in runs], "best_epoch": [b[2] for b, _ in runs], "history": [h for _, h in runs]}))
    print("DONE", [round(b[0], 3) for b, _ in runs])


if __name__ == "__main__":
    main()
