"""Authentication: local bearer tokens (sqlite mode) or Firebase ID tokens (firestore mode)."""

from __future__ import annotations

import asyncio
import hmac
import logging
from dataclasses import dataclass
from typing import Protocol

from pura_server.errors import unauthorized, upstream_unavailable

log = logging.getLogger("pura.auth")


@dataclass(frozen=True)
class User:
    uid: str


class TokenVerifier(Protocol):
    async def verify(self, token: str) -> User: ...


class LocalTokenVerifier:
    def __init__(self, users: dict[str, str]) -> None:
        self._users = users  # token -> uid

    async def verify(self, token: str) -> User:
        found: str | None = None
        for known, uid in self._users.items():  # no early exit: constant work per known token
            if hmac.compare_digest(known.encode(), token.encode()):
                found = uid
        if found is None:
            raise unauthorized("Invalid or missing credentials")
        return User(found)


class FirebaseTokenVerifier:
    """Verifies Firebase ID tokens, including revocation."""

    async def verify(self, token: str) -> User:
        return await asyncio.to_thread(self._verify, token)

    @staticmethod
    def _verify(token: str) -> User:
        from firebase_admin import auth
        from firebase_admin import exceptions as fexc

        try:
            decoded = auth.verify_id_token(token, check_revoked=True)
        except (
            auth.InvalidIdTokenError,
            auth.ExpiredIdTokenError,
            auth.RevokedIdTokenError,
            auth.UserDisabledError,
            ValueError,
        ) as exc:
            raise unauthorized("Invalid or missing credentials") from exc
        except (auth.CertificateFetchError, fexc.FirebaseError, OSError) as exc:
            log.warning("firebase verify unavailable", extra={"error": type(exc).__name__})
            raise upstream_unavailable("Sign-in service is unavailable, try again shortly") from exc
        provider = (decoded.get("firebase") or {}).get("sign_in_provider")
        if provider == "anonymous":
            raise unauthorized("Invalid or missing credentials")
        uid = decoded.get("uid")
        if not isinstance(uid, str) or not uid:
            raise unauthorized("Invalid or missing credentials")
        return User(uid)
