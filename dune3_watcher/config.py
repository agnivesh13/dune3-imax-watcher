"""Configuration loaded from environment variables (see .env.example)."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from datetime import date


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    return int(raw) if raw else default


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    return float(raw) if raw else default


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

# BookMyShow's short region codes used in its booking URLs.
BMS_REGION_CODES = {
    "hyderabad": "hyd", "bengaluru": "bang", "chennai": "chen", "mumbai": "mumbai",
    "national-capital-region-ncr": "ncr", "pune": "pune", "kolkata": "kolk",
}


@dataclass
class Config:
    city: str = "hyderabad"
    movie_pattern: re.Pattern = field(default=None)  # type: ignore[assignment]
    format_pattern: re.Pattern = field(default=None)  # type: ignore[assignment]
    venue_pattern: re.Pattern = field(default=None)  # type: ignore[assignment]
    venue_label: str = "AMB Victory Cinemas"

    # Which show dates to check: START_DATE (or today, if later) + DAYS_TO_CHECK days.
    start_date: date = date(2026, 12, 16)
    days_to_check: int = 7

    check_interval_seconds: int = 300
    jitter_seconds: int = 60
    request_delay_seconds: float = 1.5
    imax_reminder_minutes: int = 60
    heartbeat_hours: int = 24
    bms_interval_seconds: int = 900
    max_backoff_seconds: int = 3600
    trouble_after_minutes: int = 120

    enable_bookmyshow: bool = True
    bms_region_code: str = "hyd"
    bms_event: str = ""  # optional "slug:ETcode" to skip discovery
    enable_district: bool = True
    district_movie_url: str = ""

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    ntfy_server: str = "https://ntfy.sh"
    ntfy_topic: str = ""
    discord_webhook_url: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    email_from: str = ""
    email_to: list[str] = field(default_factory=list)

    data_dir: str = "/data"

    def source_interval(self, name: str) -> int:
        """BookMyShow rate-limits harder than District, so it is checked less often."""
        return self.bms_interval_seconds if name == "BookMyShow" else self.check_interval_seconds

    @property
    def bms_explore_url(self) -> str:
        return f"https://in.bookmyshow.com/explore/movies-{self.city}"

    @classmethod
    def from_env(cls) -> "Config":
        city = _env("CITY", "hyderabad").lower()
        venue = _env("VENUE_PATTERN") or DEFAULT_VENUES
        start = _env("START_DATE", "2026-12-16")
        smtp_user = _env("SMTP_USER")
        return cls(
            city=city,
            movie_pattern=re.compile(
                _env("MOVIE_PATTERN", r"dune[\s:\-]*(part[\s\-]*)?(three|3|iii)\b"), re.I
            ),
            format_pattern=re.compile(_env("FORMAT_PATTERN", r"\bimax\b"), re.I),
            venue_pattern=re.compile(venue, re.I),
            venue_label=_env("VENUE_LABEL", "AMB Victory Cinemas"),
            start_date=date.fromisoformat(start),
            days_to_check=_env_int("DAYS_TO_CHECK", 7),
            check_interval_seconds=_env_int("CHECK_INTERVAL_SECONDS", 300),
            jitter_seconds=_env_int("JITTER_SECONDS", 60),
            request_delay_seconds=_env_float("REQUEST_DELAY_SECONDS", 1.5),
            imax_reminder_minutes=_env_int("IMAX_REMINDER_MINUTES", 60),
            heartbeat_hours=_env_int("HEARTBEAT_HOURS", 24),
            bms_interval_seconds=_env_int("BMS_INTERVAL_SECONDS", 900),
            max_backoff_seconds=_env_int("MAX_BACKOFF_SECONDS", 3600),
            trouble_after_minutes=_env_int("TROUBLE_AFTER_MINUTES", 120),
            enable_bookmyshow=_env_bool("ENABLE_BOOKMYSHOW", True),
            bms_region_code=_env("BMS_REGION_CODE", BMS_REGION_CODES.get(city, city[:4])),
            bms_event=_env("BMS_EVENT"),
            enable_district=_env_bool("ENABLE_DISTRICT", True),
            district_movie_url=_env("DISTRICT_MOVIE_URL"),
            telegram_bot_token=_env("TELEGRAM_BOT_TOKEN"),
            telegram_chat_id=_env("TELEGRAM_CHAT_ID"),
            ntfy_server=_env("NTFY_SERVER", "https://ntfy.sh").rstrip("/"),
            ntfy_topic=_env("NTFY_TOPIC"),
            discord_webhook_url=_env("DISCORD_WEBHOOK_URL"),
            smtp_host=_env("SMTP_HOST", "smtp.gmail.com" if smtp_user.endswith("@gmail.com") else ""),
            smtp_port=_env_int("SMTP_PORT", 587),
            smtp_user=smtp_user,
            smtp_password=_env("SMTP_PASSWORD").replace(" ", ""),
            email_from=_env("EMAIL_FROM", smtp_user),
            email_to=_env_list("EMAIL_TO") or ([smtp_user] if smtp_user else []),
            data_dir=_env("DATA_DIR", "/data"),
        )
