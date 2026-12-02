"""Store interface. Two implementations (SQLite, Firestore) share one contract test suite."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


class AlreadyExists(Exception):
    """Device id already used."""


class AlreadyClaimed(Exception):
    """Device already has an owner."""


@dataclass
class DeviceRec:
    id: str
    name: str
    room: str
    owner_uid: str | None
    member_uids: list[str]  # includes the owner
    source: str
    created_at: datetime
    last_seen: datetime | None
    offline_notified: bool
    controls: dict[str, Any] = field(default_factory=dict)


@dataclass
class DeviceSecrets:
    key_hash: str
    claim_hash: str


DEFAULT_NAME = "Unclaimed"
DEFAULT_ROOM = "other"


def default_controls(now: datetime) -> dict[str, Any]:
    from pura_server.timeutil import iso

    return {
        "mode": "SMART",
        "fan": False,
        "mist": False,
        "reason": "Waiting for first reading",
        "updated_at": iso(now),
        "updated_by": "auto",
    }


class Store(ABC):
    name: str = "abstract"

    # ---- lifecycle
    @abstractmethod
    def ping(self) -> None:
        """Raise if the backend is unreachable."""

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def get_or_create_pepper(self) -> bytes: ...

    # ---- devices
    @abstractmethod
    def create_device(self, device_id: str, key_hash: str, claim_hash: str, source: str, now: datetime) -> DeviceRec:
        """Raises AlreadyExists."""

    @abstractmethod
    def get_device(self, device_id: str) -> DeviceRec | None: ...

    @abstractmethod
    def get_secrets(self, device_id: str) -> DeviceSecrets | None: ...

    @abstractmethod
    def list_devices_for(self, uid: str) -> list[DeviceRec]: ...

    @abstractmethod
    def claim_device(self, device_id: str, uid: str, name: str, room: str) -> DeviceRec:
        """Atomic. Raises AlreadyClaimed if owned. Returns the updated record."""

    @abstractmethod
    def update_device(self, device_id: str, name: str | None, room: str | None) -> DeviceRec: ...

    @abstractmethod
    def release_device(self, device_id: str, now: datetime) -> None:
        """Remove owner and members, wipe readings/live/history/share codes, reset controls."""

    @abstractmethod
    def add_member(self, device_id: str, uid: str) -> DeviceRec:
        """Raises KeyError when the device does not exist or has no owner (released)."""

    @abstractmethod
    def remove_member(self, device_id: str, uid: str) -> DeviceRec: ...

    @abstractmethod
    def set_controls(self, device_id: str, controls: dict[str, Any]) -> None: ...

    @abstractmethod
    def list_device_ids(self, source: str | None = None) -> list[str]: ...

    # ---- readings
    @abstractmethod
    def touch_last_seen(self, device_id: str, seen_at: datetime) -> None:
        """Mark the device alive (e.g. warm-up pings) without storing a reading."""

    @abstractmethod
    def insert_reading(self, device_id: str, reading: dict[str, Any], seen_at: datetime) -> bool:
        """Store a reading and update last_seen (and clear offline flag) atomically.
        Returns False (storing nothing) on duplicate device+ts+sequence."""

    @abstractmethod
    def recent_readings(self, device_id: str, since: datetime, until: datetime) -> list[dict[str, Any]]:
        """Readings with since <= ts <= until, oldest first."""

    @abstractmethod
    def history_buckets(self, device_id: str, since: datetime, until: datetime, bucket_s: int) -> list[dict[str, Any]]:
        """Mean per bucket: ts (bucket start), pm25, pm10, co2_ppm, temperature_c, humidity_pct."""

    @abstractmethod
    def get_live(self, device_id: str) -> dict[str, Any] | None:
        """Live snapshot parts incl. integer `ts_ms` of the reading it came from."""

    @abstractmethod
    def set_live_if_newer(self, device_id: str, live: dict[str, Any]) -> bool:
        """Atomically replace live only if live['ts_ms'] is greater than the stored one."""

    # ---- sharing
    @abstractmethod
    def create_share_code(
        self, code_hash: str, device_id: str, created_by: str, expires_at: datetime, now: datetime, max_active: int
    ) -> None:
        """Store a code; expired codes of the device are dropped and, if max_active codes are already live,
        the oldest are revoked so that at most max_active remain including the new one."""

    @abstractmethod
    def consume_share_code(self, code_hash: str, now: datetime) -> str | None:
        """Atomic single use. Returns device_id, or None if unknown, used or expired."""

    # ---- users, alerts, events
    @abstractmethod
    def get_alert_prefs(self, uid: str) -> dict[str, Any] | None: ...

    @abstractmethod
    def set_alert_prefs(self, uid: str, prefs: dict[str, Any]) -> None: ...

    @abstractmethod
    def get_push_tokens(self, uid: str) -> list[str]: ...

    @abstractmethod
    def set_push_tokens(self, uid: str, tokens: list[str]) -> None: ...

    @abstractmethod
    def get_alert_state(self, uid: str, device_id: str) -> dict[str, Any]: ...

    @abstractmethod
    def set_alert_state(self, uid: str, device_id: str, state: dict[str, Any]) -> None: ...

    @abstractmethod
    def add_event(self, uid: str, event: dict[str, Any]) -> None:
        """event: id, ts (datetime), device_id, type, title, body."""

    @abstractmethod
    def list_events(self, uid: str, limit: int) -> list[dict[str, Any]]:
        """Newest first."""

    # ---- background jobs
    @abstractmethod
    def find_newly_offline(self, cutoff: datetime) -> list[DeviceRec]:
        """Owned devices with last_seen < cutoff and offline_notified false."""

    @abstractmethod
    def set_offline_notified(self, device_id: str, value: bool) -> None: ...

    @abstractmethod
    def purge_before(self, cutoff: datetime, now: datetime) -> dict[str, int]:
        """Delete readings, history and events older than cutoff plus expired share codes."""
