"""Stream the DALTON indoor air dataset and keep 1-minute means.

Source: https://github.com/prasenjit52282/dalton-dataset (AGPL-3.0,
non-commercial research). Raw 1 Hz files are never kept: each one is reduced
to minute rows as it arrives. Resumable.
"""
import concurrent.futures as cf, csv, io, json, sys, time
from pathlib import Path
import httpx, numpy as np, pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "raw" / "dalton"; PARTS = OUT / "parts"
REPO = "prasenjit52282/dalton-dataset"
COLS = ["ts","T","H","PMS1","PMS2_5","PMS10","CO2","NO2","CO","VoC","C2H5OH","Valid","Valid_CO2"]
H = {"User-Agent": "research-fetch/1.0"}

def reduce(raw: bytes) -> pd.DataFrame:
    d = pd.read_csv(io.BytesIO(raw), usecols=COLS)
    d["ts"] = pd.to_datetime(d["ts"], errors="coerce")
    for c in COLS[1:]:
        d[c] = pd.to_numeric(d[c], errors="coerce")
    # The publisher fills gaps over 15 min with zeros; T and H both 0 marks them.
    d = d[(d["ts"].notna()) & ~((d["T"] == 0) & (d["H"] == 0)) & (d["Valid"] == 1)]
    if d.empty: return d
    d.loc[d["Valid_CO2"] != 1, "CO2"] = np.nan
    g = d.set_index("ts").drop(columns=["Valid","Valid_CO2"]).resample("1min")
    m = g.mean(); n = g["PMS2_5"].count()
    return m[n >= 20].astype("float32")

def one(path: str) -> str:
    _, site, day, name = path.split("/")
    out = PARTS / f"{site}__{day}__{name[:-4]}.parquet"
    if out.exists(): return "skip"
    url = f"https://media.githubusercontent.com/media/{REPO}/main/{path}"
    for k in range(5):
        try:
            r = httpx.get(url, headers=H, timeout=180, follow_redirects=True)
            if r.status_code in (403, 429): time.sleep(30 * (k + 1)); continue
            r.raise_for_status()
            d = reduce(r.content).reset_index()
            d["site"], d["sensor"] = site, name[:-4]
            tmp = out.with_suffix(".tmp"); d.to_parquet(tmp); tmp.replace(out)
            return "ok"
        except Exception as e:
            err = e; time.sleep(4 * (k + 1))
    return f"fail {path}"

if __name__ == "__main__":
    PARTS.mkdir(parents=True, exist_ok=True)
    tree = httpx.get(f"https://api.github.com/repos/{REPO}/git/trees/main?recursive=1", headers=H, timeout=60).json()
    if tree.get("truncated"): sys.exit("tree truncated")
    paths = [t["path"] for t in tree["tree"] if t["path"].startswith("Processed/") and t["path"].endswith(".csv")]
    for m in ("Annotations_cleaned.csv","Site_wise_details.csv","Occupants.csv"):
        (OUT / m).write_bytes(httpx.get(f"https://media.githubusercontent.com/media/{REPO}/main/Metadata/{m}", headers=H, timeout=60, follow_redirects=True).content)
    # Homes first; then the food kitchens and apartments; labs/classes last.
    rank = {"H": 0, "F": 1, "A": 2, "R": 3, "C": 4}
    import random; random.seed(7); random.shuffle(paths)
    paths.sort(key=lambda p: rank.get(p.split("/")[1][0], 9))
    stats = {}
    with cf.ThreadPoolExecutor(10) as ex:
        for i, r in enumerate(ex.map(one, paths)):
            k = r.split()[0]; stats[k] = stats.get(k, 0) + 1
            if k == "fail": print(r, flush=True)
            if i % 25 == 0: print(i, len(paths), stats, time.strftime("%H:%M:%S"), flush=True)
    print("DONE", stats)
