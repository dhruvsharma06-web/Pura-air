"""Device bridge interface. NullBridge is used in local mode."""

from __future__ import annotations

from typing import Protocol


class DeviceBridge(Protocol):
    async def push(self, device_id: str) -> None:
        """Write the device's current controls (and forecast hint) to the hardware channel. Best effort."""

    async def poll_once(self) -> int:
        """Read new samples from the hardware channel. Returns the number of readings ingested."""


class NullBridge:
    async def push(self, device_id: str) -> None:
        return None

    async def poll_once(self) -> int:
        return 0
