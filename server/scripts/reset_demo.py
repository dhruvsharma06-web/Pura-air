"""Wipe the LOCAL sqlite database and provision fresh demo devices (keys printed once).

Usage:  python scripts/reset_demo.py --yes [--devices 1] [--prefix PA-DEMO]
Refuses to run against Firestore.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from provision_device import provision  # noqa: E402

from pura_server.main import build_store  # noqa: E402
from pura_server.settings import Settings  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--yes", action="store_true", help="confirm that ALL local data will be deleted")
    ap.add_argument("--devices", type=int, default=1)
    ap.add_argument("--prefix", default="PA-DEMO")
    args = ap.parse_args(argv)
    settings = Settings()
    if settings.store != "sqlite":
        print("error: reset_demo only works with STORE=sqlite", file=sys.stderr)
        return 2
    if not args.yes:
        print(f"error: this deletes {settings.sqlite_path}; pass --yes to continue", file=sys.stderr)
        return 2
    if not 1 <= args.devices <= 20:
        print("error: --devices must be 1-20", file=sys.stderr)
        return 2
    for suffix in ("", "-wal", "-shm"):
        Path(settings.sqlite_path + suffix).unlink(missing_ok=True)
    store = build_store(settings)
    pepper = store.get_or_create_pepper()
    for i in range(1, args.devices + 1):
        device_id = f"{args.prefix}-{i}"
        key, claim = provision(store, device_id, pepper, "simulator")
        print(f"{device_id}  key={key}  claim={claim}  (simulator: set ALLOW_SIMULATOR=true)")
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
