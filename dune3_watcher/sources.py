"""Sources that read the showtime data BookMyShow and District embed in their pages.

Neither site has a public API, but both ship their page state as JSON inside the
HTML (BookMyShow: `window.__INITIAL_STATE__`, District: `__NEXT_DATA__`), which
gives exact per-show data: venue, date, time, screen format and availability.

The bot targets one cinema (VENUE_PATTERN, default AMB Victory Cinemas, RTC X Roads):
  TARGET   - Dune shows on sale at that cinema (urgent, repeats as reminders)
  HEADS_UP - early signs: the cinema appears on a site, or BookMyShow lists an
             IMAX format for the city (AMB Victory is Hyderabad's IMAX screen)
"""
from __future__ import annotations

import html as htmllib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator
from urllib.parse import urljoin

import requests

from .config import Config

log = logging.getLogger(__name__)

BLOCK_MARKERS = ("you have been blocked", "just a moment", "attention required", "verify you are human")
IST = timezone(timedelta(hours=5, minutes=30))

HEADS_UP, TARGET = "heads_up", "target"


@dataclass
class Show:
    venue: str
    day: str  # YYYY-MM-DD
    time: str
    fmt: str = ""
    seats: str = ""

    def line(self) -> str:
        extra = ", ".join(x for x in (self.fmt, self.seats) if x)
        return f"{self.day} {self.time}" + (f" ({extra})" if extra else "")


@dataclass
class Finding:
    source: str
    level: str  # HEADS_UP | TARGET
    url: str
    detail: str = ""
    # What was found (e.g. venue|date pairs); something new re-alerts immediately.
    signature: list[str] = field(default_factory=list)
    topic: str = ""  # distinguishes several heads-ups from one source

    @property
    def key(self) -> str:
        return f"{self.source}:{self.level}:{self.topic}"


class BlockedError(RuntimeError):
    """The site served a bot-check page instead of content."""


class LayoutChangedError(RuntimeError):
    """The page loaded but its embedded JSON is no longer where we expect it."""


# ---------------------------------------------------------------- helpers

class Http:
    def __init__(self, cfg: Config, impersonate_browser: bool = False):
        self.cfg = cfg
        if impersonate_browser:
            # BookMyShow's Cloudflare rule 403s Python's default TLS fingerprint.
            # curl_cffi connects like Chrome does. Enabled only for BookMyShow, at
            # the owner's explicit request; keep the check interval gentle.
            from curl_cffi import requests as cffi_requests

            self.session = cffi_requests.Session(impersonate="chrome")
            self.session.headers.update({"Accept-Language": "en-IN,en;q=0.9"})
            return
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "dune3-imax-watcher/1.0 (personal ticket alert; checks every few minutes)",
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-IN,en;q=0.9",
        })

    def get(self, url: str, debug_name: str = "") -> tuple[str, str]:
        time.sleep(self.cfg.request_delay_seconds)  # be gentle with the sites
        resp = self.session.get(url, timeout=30, allow_redirects=True)
        text = resp.text
        if debug_name:
            save_debug(self.cfg.data_dir, debug_name, text)
        head = text[:3000].lower()
        if resp.status_code in (403, 429) or any(m in head for m in BLOCK_MARKERS):
            raise BlockedError(f"HTTP {resp.status_code} bot check at {url}")
        resp.raise_for_status()
        return text, str(resp.url)


def save_debug(data_dir: str, name: str, text: str) -> None:
    """Keep the last page fetched per source; handy if a site changes its layout."""
    try:
        out = Path(data_dir) / "debug"
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{name}.html").write_text(text, encoding="utf-8")
    except OSError:
        pass


def walk_dicts(obj) -> Iterator[dict]:
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            yield cur
            stack.extend(cur.values())
        elif isinstance(cur, list):
            stack.extend(cur)


def check_dates(cfg: Config) -> list[date]:
    start = max(datetime.now(IST).date(), cfg.start_date)
    return [start + timedelta(days=i) for i in range(cfg.days_to_check)]


def slug_words(path: str) -> str:
    return path.replace("-", " ").replace("/", " ")


def dedupe(shows: list[Show]) -> list[Show]:
    return list({(s.venue, s.day, s.time, s.fmt): s for s in shows}.values())


def _minutes(text: str) -> int:
    try:
        t = datetime.strptime(text.strip().upper(), "%I:%M %p")
        return t.hour * 60 + t.minute
    except ValueError:
        return 0


def target_findings(cfg: Config, source: str, url: str, shows: list[Show]) -> list[Finding]:
    """Shows at the target cinema."""
    hits = sorted((s for s in shows if cfg.venue_pattern.search(s.venue)),
                  key=lambda s: (s.day, _minutes(s.time)))
    if not hits:
        return []
    lines = [s.line() for s in hits[:25]]
    if len(hits) > 25:
        lines.append(f"...and {len(hits) - 25} more")
    venue = hits[0].venue
    signature = sorted({s.day for s in hits})
    return [Finding(source, TARGET, url,
                    f"{len(hits)} show(s) on sale at {venue}:\n" + "\n".join(lines), signature)]


def log_shows(source: str, shows: list[Show]) -> None:
    venues = sorted({s.venue for s in shows})
    log.info("[%s] %d shows at %d cinemas, days %s", source, len(shows), len(venues),
             ",".join(sorted({s.day[5:] for s in shows})) or "-")


# ---------------------------------------------------------------- BookMyShow

BMS_STATE_RE = re.compile(r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\})\s*;?\s*</script>", re.S)
BMS_LINK_RE = re.compile(r'/movies/(?:[a-z\-]+/)?([a-z0-9\-]+)/(ET\d+)', re.I)


class BookMyShowSource:
    """BookMyShow sells each format as its own event (2D, 4DX, IMAX 2D...), and the
    city movie page lists the formats on sale in that city. Showtimes are fetched
    for the 2D event and any IMAX events, and searched for the target cinema."""

    name = "BookMyShow"

    EVENT_CACHE_SECONDS = 6 * 3600

    def __init__(self, cfg: Config, http: Http):
        self.cfg = cfg
        self.http = http
        self._event: tuple[str, str] | None = None
        self._event_at = 0.0

    def check(self) -> list[Finding]:
        # The movie's event code doesn't change; re-discover only every few hours.
        if not self._event or time.time() - self._event_at > self.EVENT_CACHE_SECONDS:
            self._event = self._discover()
            self._event_at = time.time()
        event = self._event
        if not event:
            log.info("[%s] movie not listed for %s yet", self.name, self.cfg.city)
            return []
        slug, code = event
        movie_url = f"https://in.bookmyshow.com/movies/{self.cfg.city}/{slug}/{code}"
        formats = self._formats(movie_url)  # {dimension: event code}
        log.info("[%s] formats on sale in %s: %s", self.name, self.cfg.city, ", ".join(formats))

        findings: list[Finding] = []
        imax = {dim: c for dim, c in formats.items() if self.cfg.format_pattern.search(dim)}
        if imax:
            findings.append(Finding(
                self.name, HEADS_UP, movie_url,
                f"{', '.join(imax)} is now on sale in {self.cfg.city.title()} "
                f"(likely {self.cfg.venue_label}). Formats: {', '.join(formats)}",
                sorted(imax), topic="imax-format",
            ))

        # 2D plus IMAX events; other premium formats (4DX, EPIQ...) are other chains.
        wanted = {dim: c for dim, c in formats.items() if dim == "2D" or dim in imax}
        shows: list[Show] = []
        for dim, event_code in wanted.items():
            for day in check_dates(self.cfg):
                shows += self._shows(slug, event_code, day, dim)
        shows = dedupe(shows)
        log_shows(self.name, shows)
        return findings + target_findings(self.cfg, self.name, movie_url, shows)

    def _discover(self) -> tuple[str, str] | None:
        if self.cfg.bms_event:
            slug, _, code = self.cfg.bms_event.partition(":")
            return slug, code
        html, _ = self.http.get(self.cfg.bms_explore_url, "bookmyshow_listing")
        events = [(s.lower(), c) for s, c in BMS_LINK_RE.findall(html)
                  if self.cfg.movie_pattern.search(slug_words(s))]
        if not events:
            return None
        events.sort(key=lambda e: len(e[0]))  # plain title before "...-4dx" etc.
        return events[0]

    def _state(self, url: str) -> dict:
        html, _ = self.http.get(url, "bookmyshow")
        match = BMS_STATE_RE.search(html)
        if not match:
            raise LayoutChangedError("BookMyShow page has no __INITIAL_STATE__")
        return json.loads(match.group(1))

    def _formats(self, movie_url: str) -> dict[str, str]:
        formats: dict[str, str] = {}
        for d in walk_dicts(self._state(movie_url)):
            dim, code = d.get("dimension"), d.get("eventCode")
            if isinstance(dim, str) and isinstance(code, str) and code.startswith("ET"):
                formats.setdefault(dim, code)
        if not formats:
            raise LayoutChangedError("no format list (dimension/eventCode) on BookMyShow movie page")
        return formats

    def _shows(self, slug: str, code: str, day: date, dim: str) -> list[Show]:
        url = (f"https://in.bookmyshow.com/buytickets/{slug}-{self.cfg.city}/"
               f"movie-{self.cfg.bms_region_code}-{code}-MT/{day:%Y%m%d}")
        shows: list[Show] = []
        for card in walk_dicts(self._state(url)):
            if card.get("type") != "venue-card":
                continue
            venue = (card.get("additionalData") or {}).get("venueName", "?")
            for section in card.get("showtimesSections") or []:
                for st in section.get("showtimes") or []:
                    extra = st.get("additionalData") or {}
                    d = str(extra.get("showDateCode") or extra.get("cutOffDateTime") or f"{day:%Y%m%d}")
                    fmt = " ".join(x for x in (dim, st.get("screenAttr", "")) if x)
                    seats = "sold out" if str(extra.get("availStatus", "")) == "0" else ""
                    shows.append(Show(venue, f"{d[:4]}-{d[4:6]}-{d[6:8]}", st.get("title", "?"), fmt, seats))
        return shows


# ---------------------------------------------------------------- District

NEXT_DATA_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
DISTRICT_CINEMA_RE = re.compile(r'/movies/([a-z0-9\-]+-CD\d+)', re.I)


class DistrictSource:
    name = "District"

    def __init__(self, cfg: Config, http: Http):
        self.cfg = cfg
        self.http = http

    def check(self) -> list[Finding]:
        findings = self._cinema_listed()
        movie_url = self.cfg.district_movie_url or self._discover()
        if not movie_url:
            log.info("[%s] movie not listed for %s yet", self.name, self.cfg.city)
            return findings
        shows: list[Show] = []
        for day in check_dates(self.cfg):
            html, _ = self.http.get(f"{movie_url}?fromdate={day:%Y-%m-%d}", "district")
            shows += self._parse_shows(html)
        shows = dedupe(shows)
        log_shows(self.name, shows)
        return findings + target_findings(self.cfg, self.name, movie_url, shows)

    def _cinema_listed(self) -> list[Finding]:
        """Early sign: the target cinema shows up in the city's cinema list."""
        url = f"https://www.district.in/movies/cinemas-in-{self.cfg.city}"
        html, _ = self.http.get(url)
        hits = sorted({c for c in DISTRICT_CINEMA_RE.findall(html)
                       if self.cfg.venue_pattern.search(slug_words(c))})
        if not hits:
            log.info("[%s] %s not in the cinema list yet", self.name, self.cfg.venue_label)
            return []
        links = "\n".join(f"https://www.district.in/movies/{c}" for c in hits)
        return [Finding(self.name, HEADS_UP, url,
                        f"{self.cfg.venue_label} now appears on District:\n{links}",
                        hits, topic="cinema-listed")]

    def _discover(self) -> str:
        listing = f"https://www.district.in/movies/{self.cfg.city}-movie-tickets"
        html, _ = self.http.get(listing, "district_listing")
        city_re = re.compile(rf'href="(/movies/[^"]*-movie-tickets-in-{self.cfg.city}-MV\d+)"', re.I)
        for path in city_re.findall(html):
            if self.cfg.movie_pattern.search(slug_words(path)):
                return urljoin(listing, htmllib.unescape(path))
        return ""

    def _parse_shows(self, html: str) -> list[Show]:
        match = NEXT_DATA_RE.search(html)
        if not match:
            raise LayoutChangedError("District page has no __NEXT_DATA__")
        shows: list[Show] = []
        for cinema in walk_dicts(json.loads(match.group(1))):
            if "cinemaInfo" not in cinema or "sessions" not in cinema:
                continue
            venue = (cinema.get("cinemaInfo") or {}).get("name", "?")
            for s in (cinema.get("sessions") or []) + (cinema.get("extraSessions") or []):
                fmt = " ".join(x for x in (s.get("scrnFmt", ""), s.get("premiumLabel") or "") if x)
                avail, total = s.get("avail"), s.get("total")
                seats = f"{avail}/{total} seats left" if avail is not None and total else ""
                shows.append(Show(venue, s.get("showDate", "?"), s.get("showTimeText", "?"), fmt, seats))
        return shows


def build_sources(cfg: Config) -> list:
    sources: list = []
    if cfg.enable_bookmyshow:
        sources.append(BookMyShowSource(cfg, Http(cfg, impersonate_browser=True)))
    if cfg.enable_district:
        sources.append(DistrictSource(cfg, Http(cfg)))
    return sources
