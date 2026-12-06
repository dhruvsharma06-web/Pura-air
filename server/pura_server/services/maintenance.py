"""Background jobs: offline detection and 30-day retention."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

from pura_server.services.bridge_base import NullBridge
from pura_server.services.container import Services
from pura_server.services.events import EventService

log = logging.getLogger("pura.jobs")
RETENTION = timedelta(days=30)


async def run_retention(svc: Services) -> dict[str, int]:
    now = svc.clock()
    out = await svc.io(svc.store.purge_before, now - RETENTION, now)
    log.info("retention", extra=dict(out))
    return out


async def _loop(name: str, interval: float, fn: Any) -> None:
    while True:
        try:
            await fn()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.error("job failed", extra={"job": name, "error": type(exc).__name__})
        await asyncio.sleep(interval)


def start_jobs(svc: Services, events: EventService) -> list[asyncio.Task[None]]:
    loop = asyncio.get_running_loop()
    tasks = [
        loop.create_task(_loop("offline", 20, events.check_offline)),
        loop.create_task(_loop("retention", 6 * 3600, lambda: run_retention(svc))),
    ]
    if not isinstance(svc.bridge, NullBridge):
        tasks.append(loop.create_task(_loop("bridge", svc.settings.bridge_poll_s, svc.bridge.poll_once)))
    return tasks
