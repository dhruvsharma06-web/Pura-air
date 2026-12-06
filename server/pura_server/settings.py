"""Environment-driven settings, validated at start-up."""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_TOKEN_LEN = 24
_ORIGIN_RE = re.compile(r"^https?://[A-Za-z0-9.\-]+(:\d{1,5})?$")
_REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    store: Literal["sqlite", "firestore"] = "sqlite"
    sqlite_path: str = "pura_air.db"
    local_dev_token: SecretStr | None = None
    local_dev_uid: str = "local-dev-user"
    # Optional second local user (used by IDOR tests and two-person demos).
    local_dev_token_2: SecretStr | None = None
    local_dev_uid_2: str | None = None
    firebase_credentials_path: str | None = None
    firebase_database_url: str | None = None  # Realtime Database, enables the hardware bridge
    # How often the bridge reads the device (it writes every 5 s). Lower = fresher readings, more RTDB reads.
    bridge_poll_s: float = Field(default=2.0, ge=0.5, le=60)
    use_mock_ai: bool = False
    models_dir: str = str(_REPO_ROOT / "ai" / "models")
    cors_origins: str = ""
    allow_simulator: bool = False
    # Optional: otherwise a random pepper is generated once and kept in the store.
    server_pepper: SecretStr | None = None
    ai_timeout_s: float = 3.0
    enable_docs: bool = False
    allow_lan: bool = False  # sqlite mode: allow binding a non-loopback address
    trusted_proxies: str = ""  # comma separated IPs/CIDRs allowed to set X-Forwarded-For
    log_level: str = "INFO"

    @field_validator("cors_origins")
    @classmethod
    def _check_cors(cls, v: str) -> str:
        for origin in [o.strip() for o in v.split(",") if o.strip()]:
            if origin == "*" or not _ORIGIN_RE.match(origin):
                raise ValueError(f"CORS origin must be an exact http(s) origin, got {origin!r}")
        return v

    @field_validator("trusted_proxies")
    @classmethod
    def _check_proxies(cls, v: str) -> str:
        for item in [p.strip() for p in v.split(",") if p.strip()]:
            ipaddress.ip_network(item, strict=False)  # raises ValueError on garbage
        return v

    @property
    def trusted_proxy_networks(self) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
        return [ipaddress.ip_network(p.strip(), strict=False) for p in self.trusted_proxies.split(",") if p.strip()]

    @model_validator(mode="after")
    def _check_auth(self) -> Self:
        if self.store == "sqlite":
            tok = self.local_dev_token.get_secret_value() if self.local_dev_token else ""
            if len(tok) < MIN_TOKEN_LEN:
                raise ValueError(
                    f"LOCAL_DEV_TOKEN is required in sqlite mode and must be at least {MIN_TOKEN_LEN} characters"
                )
            if not self.local_dev_uid.strip():
                raise ValueError("LOCAL_DEV_UID must not be empty")
            if self.local_dev_token_2 or self.local_dev_uid_2:
                tok2 = self.local_dev_token_2.get_secret_value() if self.local_dev_token_2 else ""
                if len(tok2) < MIN_TOKEN_LEN or not self.local_dev_uid_2:
                    raise ValueError("LOCAL_DEV_TOKEN_2 and LOCAL_DEV_UID_2 must be set together")
                if tok2 == tok or self.local_dev_uid_2 == self.local_dev_uid:
                    raise ValueError("second local user must differ from the first")
        if self.ai_timeout_s <= 0:
            raise ValueError("AI_TIMEOUT_S must be positive")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def local_users(self) -> dict[str, str]:
        """token -> uid for local auth mode."""
        users: dict[str, str] = {}
        if self.store == "sqlite" and self.local_dev_token:
            users[self.local_dev_token.get_secret_value()] = self.local_dev_uid
            if self.local_dev_token_2 and self.local_dev_uid_2:
                users[self.local_dev_token_2.get_secret_value()] = self.local_dev_uid_2
        return users
