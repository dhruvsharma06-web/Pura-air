"""Push hook. LogNotifier for local mode, FcmNotifier for Firebase mode."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from typing import Any, Protocol

from pura_server.store.base import Store

log = logging.getLogger("pura.notify")


class Notifier(Protocol):
    async def notify(self, uid: str, event: dict[str, Any]) -> None: ...


def _short(uid: str) -> str:
    return hashlib.sha256(uid.encode()).hexdigest()[:8]


class LogNotifier:
    async def notify(self, uid: str, event: dict[str, Any]) -> None:
        log.info("notify", extra={"event_type": event["type"], "device_id": event["device_id"], "user": _short(uid)})


class FcmNotifier:
    """Sends an FCM message to the user's registered tokens. Failures are logged, never raised."""

    def __init__(self, store: Store) -> None:
        self._store = store

    async def notify(self, uid: str, event: dict[str, Any]) -> None:
        try:
            await asyncio.to_thread(self._send, uid, event)
        except Exception as exc:
            log.warning("fcm send failed", extra={"error": type(exc).__name__})

    def _send(self, uid: str, event: dict[str, Any]) -> None:
        from firebase_admin import messaging

        tokens = self._store.get_push_tokens(uid)
        if not tokens:
            return
        msg = messaging.MulticastMessage(
            tokens=tokens,
            notification=messaging.Notification(title=event["title"], body=event["body"]),
            data={"type": event["type"], "device_id": event["device_id"]},
        )
        resp = messaging.send_each_for_multicast(msg)
        log.info(
            "fcm sent", extra={"event_type": event["type"], "ok": resp.success_count, "failed": resp.failure_count}
        )
