"""Configuration loaded from environment variables (see .env.example)."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    return int(raw) if raw else default


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name).lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _env_list(name: str) -> list[str]:
    return [item.strip() for item in _env(name).split(",") if item.strip()]


# Hyderabad's IMAX screen for Dune: Part Three is AMB Victory Cinemas, RTC X Roads.
# Deliberately not "RTC X Roads" alone: Sandhya, Sudarshan, Devi etc. are there too.
DEFAULT_VENUES = r"amb\s*(cinemas)?\s*[:\-,]?\s*victory|victory\s*cinemas"


@dataclass
class Config:
    city: str = "hyderabad"
    movie_pattern: re.Pattern = field(default=None)  # type: ignore[assignment]
    format_pattern: re.Pattern = field(default=None)  # type: ignore[assignment]
    venue_pattern: re.Pattern | None = None

    check_interval_seconds: int = 300
    jitter_seconds: int = 60
    imax_reminder_minutes: int = 60
    heartbeat_hours: int = 24
    blocked_alert_after: int = 6

    enable_bookmyshow: bool = True
    bms_movie_url: str = ""
    enable_district: bool = True
    district_movie_url: str = ""
    watch_urls: list[str] = field(default_factory=list)

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    ntfy_server: str = "https://ntfy.sh"
    ntfy_topic: str = ""
    discord_webhook_url: str = ""

    data_dir: str = "/data"
    headless: bool = True

    @classmethod
    def from_env(cls) -> "Config":
        venue = _env("VENUE_PATTERN", DEFAULT_VENUES)
        return cls(
            city=_env("CITY", "hyderabad").lower(),
            movie_pattern=re.compile(
                _env("MOVIE_PATTERN", r"dune[\s:\-]*(part[\s\-]*)?(three|3|iii)\b"), re.I
            ),
            format_pattern=re.compile(_env("FORMAT_PATTERN", r"\bimax\b"), re.I),
            venue_pattern=re.compile(venue, re.I) if venue else None,
            check_interval_seconds=_env_int("CHECK_INTERVAL_SECONDS", 300),
            jitter_seconds=_env_int("JITTER_SECONDS", 60),
            imax_reminder_minutes=_env_int("IMAX_REMINDER_MINUTES", 60),
            heartbeat_hours=_env_int("HEARTBEAT_HOURS", 24),
            blocked_alert_after=_env_int("BLOCKED_ALERT_AFTER", 6),
            enable_bookmyshow=_env_bool("ENABLE_BOOKMYSHOW", True),
            bms_movie_url=_env("BMS_MOVIE_URL"),
            enable_district=_env_bool("ENABLE_DISTRICT", True),
            district_movie_url=_env("DISTRICT_MOVIE_URL"),
            watch_urls=_env_list("WATCH_URLS"),
            telegram_bot_token=_env("TELEGRAM_BOT_TOKEN"),
            telegram_chat_id=_env("TELEGRAM_CHAT_ID"),
            ntfy_server=_env("NTFY_SERVER", "https://ntfy.sh").rstrip("/"),
            ntfy_topic=_env("NTFY_TOPIC"),
            discord_webhook_url=_env("DISCORD_WEBHOOK_URL"),
            data_dir=_env("DATA_DIR", "/data"),
            headless=_env_bool("HEADLESS", True),
        )
