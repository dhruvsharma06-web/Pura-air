"""Create a device and print its key and claim code ONCE. Secrets are stored only as salted hashes.

Usage:  python scripts/provision_device.py --id PA-001 [--simulator]
Reads the same environment / .env as the server (STORE, SQLITE_PATH, FIREBASE_CREDENTIALS_PATH, ...).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pura_server.main import build_store  # noqa: E402
from pura_server.models import DEVICE_ID_RE  # noqa: E402
from pura_server.security import hash_secret, new_claim_code, new_device_key, normalize_code  # noqa: E402
from pura_server.settings import Settings  # noqa: E402
from pura_server.store.base import AlreadyExists, Store  # noqa: E402
from pura_server.timeutil import utcnow  # noqa: E402


def provision(store: Store, device_id: str, pepper: bytes, source: str = "device") -> tuple[str, str]:
    key, claim = new_device_key(), new_claim_code()
    store.create_device(
        device_id, hash_secret(pepper, key), hash_secret(pepper, normalize_code(claim)), source, utcnow()
    )
    return key, claim


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--id", required=True, help="device id, 3-40 chars of A-Z a-z 0-9 _ -")
    ap.add_argument("--simulator", action="store_true", help="mark as simulator (needs ALLOW_SIMULATOR=true to ingest)")
    args = ap.parse_args(argv)
    if not DEVICE_ID_RE.match(args.id):
        print("error: invalid device id", file=sys.stderr)
        return 2
    settings = Settings()
    store = build_store(settings)
    pepper = (
        settings.server_pepper.get_secret_value().encode() if settings.server_pepper else store.get_or_create_pepper()
    )
    try:
        key, claim = provision(store, args.id, pepper, "simulator" if args.simulator else "device")
    except AlreadyExists:
        print(f"error: device {args.id} already exists (secrets are never shown twice)", file=sys.stderr)
        return 1
    finally:
        store.close()
    print(f"device_id:   {args.id}")
    print(f"device_key:  {key}")
    print(f"claim_code:  {claim}")
    print("Store these now. They cannot be shown again.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
