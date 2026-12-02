"""Run the server: python -m pura_server [--host 127.0.0.1] [--port 8000]

In sqlite (local dev) mode the static dev token is for testing only, so binding anything other than
loopback is refused unless ALLOW_LAN=true.
"""

from __future__ import annotations

import argparse
import ipaddress

from pura_server.settings import Settings

_LOOPBACK_NAMES = {"localhost"}


def is_loopback(host: str) -> bool:
    if host in _LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_bind(host: str, settings: Settings) -> None:
    if settings.store == "sqlite" and not is_loopback(host) and not settings.allow_lan:
        raise SystemExit(
            f"refusing to bind {host}: local mode uses a static dev token meant for testing only. "
            "Use 127.0.0.1, or set ALLOW_LAN=true if you accept that on a trusted network."
        )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)
    check_bind(args.host, Settings())
    import uvicorn

    uvicorn.run("pura_server.main:app_factory", factory=True, host=args.host, port=args.port, workers=1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
