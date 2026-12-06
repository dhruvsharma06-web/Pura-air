"""Device bridge interface. NullBridge is used in local mode."""

from __future__ import annotations

from typing import Any, Protocol


class DeviceBridge(Protocol):
    async def push(self, device_id: str) -> None:
        """Write the device's current controls (and forecast hint) to the hardware channel. Best effort."""

    async def poll_once(self) -> int:
        """Read new samples from the hardware channel. Returns the number of readings ingested."""

    def reported(self, device_id: str) -> dict[str, Any] | None:
        """What the hardware itself last said its relays are doing, or None when unknown."""

    async def close(self) -> None:
        """Leave the hardware in a safe state when the server stops. Best effort."""


class NullBridge:
    async def push(self, device_id: str) -> None:
        return None

    async def poll_once(self) -> int:
        return 0

    def reported(self, device_id: str) -> dict[str, Any] | None:
        return None

    async def close(self) -> None:
        return None
