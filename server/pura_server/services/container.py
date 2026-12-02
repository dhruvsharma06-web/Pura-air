"""Shared service container, per-device locks and async store access."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from dataclasses import dataclass, field
from functools import partial
from typing import Any, TypeVar

import anyio.to_thread

from pura_server.ratelimit import Limits, TokenBucketLimiter
from pura_server.services.ai import AiService
from pura_server.services.bridge_base import DeviceBridge, NullBridge
from pura_server.services.notifier import Notifier
from pura_server.settings import Settings
from pura_server.store.base import Store
from pura_server.timeutil import Clock

T = TypeVar("T")
log = logging.getLogger("pura.container")


class KeyedLocks:
    """One asyncio lock per key, discarded when idle."""

    def __init__(self) -> None:
        self._locks: dict[str, tuple[asyncio.Lock, int]] = {}

    @contextlib.asynccontextmanager
    async def hold(self, key: str) -> AsyncIterator[None]:
        lock, n = self._locks.get(key, (asyncio.Lock(), 0))
        self._locks[key] = (lock, n + 1)
        try:
            async with lock:
                yield
        finally:
            lock, n = self._locks[key]
            if n <= 1:
                del self._locks[key]
            else:
                self._locks[key] = (lock, n - 1)


@dataclass
class Services:
    settings: Settings
    store: Store
    ai: AiService
    notifier: Notifier
    clock: Clock
    pepper: bytes
    dummy_hash: str
    limiter: TokenBucketLimiter
    limits: Limits
    locks: KeyedLocks = field(default_factory=KeyedLocks)
    bridge: DeviceBridge = field(default_factory=NullBridge)
    _tasks: set[asyncio.Task[Any]] = field(default_factory=set)

    async def io(self, fn: Callable[..., T], *args: Any) -> T:
        """Run a blocking store call off the event loop."""
        return await anyio.to_thread.run_sync(partial(fn, *args))

    def spawn(self, coro: Coroutine[Any, Any, Any]) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
