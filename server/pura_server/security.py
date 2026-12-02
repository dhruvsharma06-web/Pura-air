"""Secret generation and hashing. Secrets are never stored in clear."""

from __future__ import annotations

import hashlib
import hmac
import secrets

# No 0/O/1/I/L to avoid mistakes when typing a printed code.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_VERSION = "v1"


def new_device_key() -> str:
    return "pak_" + secrets.token_urlsafe(32)


def _code(n: int) -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(n))


def new_claim_code() -> str:
    raw = _code(12)
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"


def new_share_code() -> str:
    return _code(8)


def normalize_code(code: str) -> str:
    return code.replace("-", "").replace(" ", "").upper()


def lookup_hash(pepper: bytes, secret: str) -> str:
    """Deterministic keyed hash, usable as a lookup key (share codes)."""
    return hmac.new(pepper, secret.encode(), hashlib.sha256).hexdigest()


def hash_secret(pepper: bytes, secret: str) -> str:
    """Salted keyed hash: `v1$salt$hmac`. Compare with verify_secret."""
    salt = secrets.token_hex(16)
    mac = hmac.new(pepper, f"{salt}:{secret}".encode(), hashlib.sha256).hexdigest()
    return f"{_VERSION}${salt}${mac}"


def verify_secret(pepper: bytes, secret: str, stored: str | None) -> bool:
    """Constant-time check. A missing/malformed hash still does the same work."""
    parts = (stored or "").split("$")
    if len(parts) != 3 or parts[0] != _VERSION:
        parts = [_VERSION, "0" * 32, "0" * 64]
        valid = False
    else:
        valid = True
    mac = hmac.new(pepper, f"{parts[1]}:{secret}".encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(mac, parts[2]) and valid
