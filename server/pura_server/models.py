"""Pydantic models: request bodies and response shapes from CONTRACT.md."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    field_validator,
    model_validator,
)

DEVICE_ID_PATTERN = r"^[A-Za-z0-9_-]{3,40}$"
DEVICE_ID_RE = re.compile(DEVICE_ID_PATTERN)
Room = Literal["bedroom", "living", "kitchen", "office", "other"]
ROOMS = ("bedroom", "living", "kitchen", "office", "other")


def _num(v: Any) -> Any:
    if isinstance(v, (bool, str)):
        raise ValueError("must be a number")
    return v


Num = Annotated[float, BeforeValidator(_num), Field(allow_inf_nan=False)]


def _clean_name(v: str) -> str:
    v = v.strip()
    if not 1 <= len(v) <= 40:
        raise ValueError("must be 1-40 characters")
    if any(ord(c) < 32 or ord(c) == 127 for c in v):
        raise ValueError("must not contain control characters")
    return v


# ---------------------------------------------------------------- requests (app: unknown fields rejected)
class AppModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ClaimIn(AppModel):
    device_id: str = Field(pattern=DEVICE_ID_PATTERN)
    claim_code: str = Field(min_length=4, max_length=32)
    name: str
    room: Room

    _name = field_validator("name")(_clean_name)


class JoinIn(AppModel):
    code: str = Field(min_length=8, max_length=8, pattern=r"^[A-Za-z0-9]{8}$")


Mode = Literal["SMART", "ECO", "POWER", "MANUAL"]


class ControlsIn(AppModel):
    mode: Mode
    fan: StrictBool | None = None
    mist: StrictBool | None = None

    @model_validator(mode="after")
    def _manual_needs_both(self) -> ControlsIn:
        if self.mode == "MANUAL" and (self.fan is None or self.mist is None):
            raise ValueError("fan and mist are required for MANUAL")
        return self


class DevicePatchIn(AppModel):
    name: str | None = None
    room: Room | None = None

    @field_validator("name")
    @classmethod
    def _n(cls, v: str | None) -> str | None:
        return None if v is None else _clean_name(v)

    @model_validator(mode="after")
    def _one(self) -> DevicePatchIn:
        if self.name is None and self.room is None:
            raise ValueError("provide name or room")
        return self


class AlertsModel(AppModel):
    enabled: StrictBool
    aqi_threshold: StrictInt = Field(ge=1, le=500)
    forecast_warnings: StrictBool
    offline: StrictBool


class PushTokenIn(AppModel):
    token: str = Field(min_length=1, max_length=512)
    platform: Literal["android"] = "android"


class PushTokenDeleteIn(AppModel):
    token: str | None = Field(default=None, min_length=1, max_length=512)


DEFAULT_ALERTS = {"enabled": True, "aqi_threshold": 150, "forecast_warnings": True, "offline": True}


# ---------------------------------------------------------------- device ingest (unknown fields ignored)
class ReadingIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    pm25: Num = Field(ge=0, le=1000)
    pm10: Num = Field(ge=0, le=2000)
    pm1: Num | None = Field(default=None, ge=0, le=1000)
    temperature: Num | None = Field(default=None, ge=-20, le=70)
    humidity: Num | None = Field(default=None, ge=0, le=100)
    co2: Num | None = Field(default=None, ge=0, le=10000)  # 0 = sensor not ready -> null
    mq135_raw: Num | None = Field(default=None, ge=0, le=4095)
    timestamp: Num | None = Field(default=None, ge=0, le=4_102_444_800_000)
    sequence: StrictInt | None = Field(default=None, ge=0, le=2**53)

    @field_validator("co2")
    @classmethod
    def _co2(cls, v: float | None) -> float | None:
        if v is not None and 0 < v < 250:
            raise ValueError("must be 0 (not ready) or 250-10000")
        return v


# ---------------------------------------------------------------- responses
class ReadingOut(BaseModel):
    ts: str
    pm1: float | None = None
    pm25: float
    pm10: float
    temperature_c: float | None = None
    humidity_pct: float | None = None
    co2_ppm: float | None = None
    gas_raw: float | None = None


class AqiOut(BaseModel):
    value: int = Field(ge=0, le=500)
    category: str
    dominant: Literal["pm25", "pm10"]
    scale: Literal["IN-NAQI"] = "IN-NAQI"
    basis: Literal["instant"] = "instant"


class ForecastPoint(BaseModel):
    horizon_min: int
    pm25: float
    pm25_low: float
    pm25_high: float
    aqi: int


class ThresholdOut(BaseModel):
    aqi: int
    eta_min: int | None = None


class ForecastOut(BaseModel):
    generated_at: str
    model_version: str
    trained_on: str
    trend: Literal["rising", "steady", "falling"]
    threshold: ThresholdOut
    points: list[ForecastPoint]


class CauseOut(BaseModel):
    label: Literal["normal", "cooking", "smoke", "dust", "outdoor"]
    confidence: float = Field(ge=0, le=1)
    uncertain: bool
    model_version: str
    probabilities: dict[str, float]
    explanation: str


class ControlsOut(BaseModel):
    mode: Mode
    fan: bool
    mist: bool
    reason: str | None = None
    updated_at: str
    updated_by: Literal["auto", "user", "device"]


class ReportedOut(BaseModel):
    """Relay state as reported by the hardware itself (real devices only)."""

    fan: bool
    mist: bool
    mode: Literal["ECO", "POWER", "SMART"] | None
    at: str


class SnapshotOut(BaseModel):
    device_id: str
    name: str
    room: Room
    online: bool
    last_seen: str | None
    role: Literal["owner", "member"]
    source: Literal["device", "simulator"]
    reading: ReadingOut | None
    aqi: AqiOut | None
    forecast: ForecastOut | None
    cause: CauseOut | None
    controls: ControlsOut
    reported: ReportedOut | None = None


class DevicesOut(BaseModel):
    devices: list[SnapshotOut]


class HistoryPoint(BaseModel):
    ts: str
    pm25: float | None
    pm10: float | None
    aqi: int | None
    co2_ppm: float | None
    temperature_c: float | None
    humidity_pct: float | None


class HistoryOut(BaseModel):
    range: Literal["1h", "24h", "7d"]
    bucket_s: int
    points: list[HistoryPoint]


class ShareOut(BaseModel):
    code: str
    expires_at: str


class MemberOut(BaseModel):
    uid: str
    role: Literal["owner", "member"]


class MembersOut(BaseModel):
    members: list[MemberOut]


class EventOut(BaseModel):
    id: str
    ts: str
    device_id: str
    type: Literal["aqi_high", "forecast_high", "offline", "control"]
    title: str
    body: str


class EventsOut(BaseModel):
    events: list[EventOut]


class IngestOut(BaseModel):
    status: Literal["accepted"] = "accepted"
    duplicate: bool
    warming_up: bool | None = None
    controls: dict[str, Any]
