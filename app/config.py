from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo


SETPOINT_MIN = 5
SETPOINT_MAX = 28


def _boolean(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean")


@dataclass(frozen=True, slots=True)
class Config:
    mode: str
    stove_host: str
    db_path: Path
    poll_interval: float
    request_timeout: float
    api_host: str
    api_port: int
    api_token: str
    web_password: str
    allow_writes: bool
    scheduler_enabled: bool
    ntfy_base_url: str | None
    ntfy_topic: str
    ntfy_token: str | None
    timezone: ZoneInfo
    thermostat_delta: float | None

    @classmethod
    def from_env(cls) -> "Config":
        mode = os.getenv("DOMOPOEL_MODE", "collector").strip().lower()
        if mode not in {"collector", "api", "once", "both"}:
            raise ValueError("DOMOPOEL_MODE must be collector, api, once or both")
        stove_host = os.getenv("STOVE_HOST", "127.0.0.1").strip()
        if not stove_host:
            raise ValueError("STOVE_HOST is required")
        poll_interval = float(os.getenv("POLL_INTERVAL", "30"))
        request_timeout = float(os.getenv("REQUEST_TIMEOUT", "5"))
        api_port = int(os.getenv("API_PORT", "8080"))
        if poll_interval <= 0 or request_timeout <= 0:
            raise ValueError("polling and timeout values must be positive")
        if not 1 <= api_port <= 65535:
            raise ValueError("API_PORT is invalid")
        api_token = os.getenv("API_TOKEN", "")
        web_password = os.getenv("WEB_PASSWORD", "")
        if mode in {"api", "both"} and not api_token:
            raise ValueError("API_TOKEN is required in api or both mode")
        if mode in {"api", "both"} and not web_password:
            raise ValueError("WEB_PASSWORD is required in api or both mode")
        ntfy_base_url = os.getenv("NTFY_BASE_URL", "").strip() or None
        ntfy_token = os.getenv("NTFY_TOKEN", "").strip() or None
        raw_delta = os.getenv("THERMOSTAT_DELTA", "").strip()
        thermostat_delta = None
        if raw_delta:
            try:
                thermostat_delta = float(raw_delta)
            except ValueError:
                raise ValueError("THERMOSTAT_DELTA must be a number") from None
            if not 0.5 <= thermostat_delta <= 10:
                raise ValueError("THERMOSTAT_DELTA must be within 0.5..10")
        return cls(
            mode=mode,
            stove_host=stove_host,
            db_path=Path(os.getenv("DB_PATH", "/data/domopoel.db")),
            poll_interval=poll_interval,
            request_timeout=request_timeout,
            api_host=os.getenv("API_HOST", "127.0.0.1"),
            api_port=api_port,
            api_token=api_token,
            web_password=web_password,
            allow_writes=_boolean("ALLOW_WRITES"),
            scheduler_enabled=_boolean("SCHEDULER_ENABLED"),
            ntfy_base_url=ntfy_base_url,
            ntfy_topic=os.getenv("NTFY_TOPIC", "domopoel-alerts"),
            ntfy_token=ntfy_token,
            timezone=ZoneInfo(os.getenv("TZ", "Europe/Paris")),
            thermostat_delta=thermostat_delta,
        )
