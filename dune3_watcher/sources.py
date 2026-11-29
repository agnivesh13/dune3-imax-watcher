"""Sources that look for the movie on booking sites.

Detection is text-based (regexes over visible page text and link slugs) rather than
tied to CSS class names, so it survives most front-end redesigns.

To avoid false alarms from editorial copy ("shot on IMAX film..."), the format only
counts when it appears as a short label (e.g. "IMAX 2D", a format chip / filter) or
in a URL slug, or when one of the IMAX venues (VENUE_PATTERN) appears on the page.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlparse

from playwright.sync_api import BrowserContext, Page
from playwright.sync_api import TimeoutError as PWTimeout

from .config import Config

log = logging.getLogger(__name__)

BOOK_RE = re.compile(r"\b(book|buy)\s+tickets?\b", re.I)
BLOCK_MARKERS = (
    "just a moment",
    "attention required",
    "access denied",
    "verify you are human",
    "you have been blocked",
)
LABEL_MAX_LEN = 30  # a format chip is short; an editorial sentence is not

LISTED, BOOKING_OPEN, IMAX = "listed", "booking_open", "imax"

LINKS_JS = """els => els.map(a => ({
    href: a.href,
    text: (a.innerText || '') + ' ' + (a.getAttribute('aria-label') || '') + ' ' + (a.title || '')
}))"""


@dataclass
class Finding:
    source: str
    level: str  # LISTED | BOOKING_OPEN | IMAX
    url: str
    detail: str = ""

    @property
    def key(self) -> str:
        return f"{self.source}:{self.level}:{self.url}"


class BlockedError(RuntimeError):
    """The site served a bot-check / captcha page instead of content."""


# ---------------------------------------------------------------- page helpers

def load_text(page: Page, url: str, settle_ms: int = 3500) -> str:
    resp = page.goto(url, wait_until="domcontentloaded", timeout=45_000)
    page.wait_for_timeout(settle_ms)
    if _looks_blocked(page):
        # Cloudflare JS challenges often clear themselves after a few seconds.
        page.wait_for_timeout(10_000)
        if _looks_blocked(page):
            raise BlockedError(f"bot protection page at {url}")
    if resp is not None and resp.status >= 400:
        raise RuntimeError(f"HTTP {resp.status} for {url}")
    return body_text(page)


def body_text(page: Page) -> str:
    try:
        return page.inner_text("body", timeout=10_000)
    except PWTimeout:
        return ""


def _looks_blocked(page: Page) -> bool:
    title = (page.title() or "").lower()
    if any(marker in title for marker in BLOCK_MARKERS):
        return True
    head = body_text(page)[:400].lower()
    return any(marker in head for marker in BLOCK_MARKERS)


def scroll(page: Page, times: int = 6) -> None:
    for _ in range(times):
        page.mouse.wheel(0, 2500)
        page.wait_for_timeout(700)


def page_links(page: Page) -> list[dict]:
    return page.eval_on_selector_all("a[href]", LINKS_JS)


def save_debug(page: Page, data_dir: str, name: str) -> None:
    """Keep the last page the bot saw for each source; handy when tuning patterns."""
    try:
        out = Path(data_dir) / "debug"
        out.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(out / f"{name}.png"), full_page=False)
        (out / f"{name}.html").write_text(page.content(), encoding="utf-8")
    except Exception as exc:
        log.debug("Could not save debug snapshot: %s", exc)


# ---------------------------------------------------------------- text helpers

def _lines(text: str) -> list[str]:
    out: list[str] = []
    for line in (ln.strip() for ln in text.splitlines()):
        if line and line not in out:
            out.append(line)
    return out


def format_labels(text: str, fmt: re.Pattern) -> list[str]:
    """Short lines such as 'IMAX 2D' — format chips/filters, not prose."""
    return [ln for ln in _lines(text) if len(ln) <= LABEL_MAX_LEN and fmt.search(ln)][:8]


def venue_lines(text: str, venue: re.Pattern | None) -> list[str]:
    if not venue:
        return []
    return [ln for ln in _lines(text) if len(ln) <= 160 and venue.search(ln)][:8]


def slug_text(url: str) -> str:
    return urlparse(url).path.replace("-", " ").replace("/", " ")


def imax_evidence(cfg: Config, text: str) -> list[str]:
    return venue_lines(text, cfg.venue_pattern) + format_labels(text, cfg.format_pattern)


# ---------------------------------------------------------------- BookMyShow

class BookMyShowSource:
    """BookMyShow lists each format as its own title (e.g. 'dune-part-three-4dx'),
    so an IMAX entry on the Hyderabad listing is the main signal. Movie pages sit
    behind a stricter Cloudflare rule, so the click-through is best effort."""

    name = "BookMyShow"

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.explore_urls = [
            f"https://in.bookmyshow.com/explore/movies-{cfg.city}",
            f"https://in.bookmyshow.com/explore/upcoming-movies-{cfg.city}",
        ]

    def check(self, ctx: BrowserContext) -> list[Finding]:
        page = ctx.new_page()
        try:
            return self._check(page)
        finally:
            save_debug(page, self.cfg.data_dir, "bookmyshow")
            page.close()

    def _check(self, page: Page) -> list[Finding]:
        links = self._discover(page)
        if not links and not self.cfg.bms_movie_url:
            log.info("[%s] movie not listed for %s yet", self.name, self.cfg.city)
            return []

        findings: list[Finding] = []
        if links:
            titles = "\n".join(f"- {slug_text(u).split('movies')[-1].strip()}: {u}" for u in links)
            findings.append(Finding(self.name, LISTED, links[0], f"Listed in {self.cfg.city.title()}:\n{titles}"))

        fmt = self.cfg.format_pattern
        imax_links = [u for u in links if fmt.search(slug_text(u))]
        if imax_links:
            findings.append(Finding(
                self.name, IMAX, imax_links[0],
                f"An IMAX listing just appeared in {self.cfg.city.title()}:\n" + "\n".join(imax_links),
            ))

        # Best effort: open the movie page and click through to showtimes.
        target = self.cfg.bms_movie_url or (imax_links or links)[0]
        try:
            findings.extend(self._booking_page(page, target))
        except BlockedError:
            log.info("[%s] movie page is behind a bot check; relying on the listing", self.name)
        except Exception as exc:
            log.warning("[%s] movie page check failed: %s", self.name, exc)
        return findings

    def _discover(self, page: Page) -> list[str]:
        found: list[str] = []
        blocked = 0
        for url in self.explore_urls:
            try:
                load_text(page, url)
            except BlockedError as exc:
                log.info("[%s] %s", self.name, exc)
                blocked += 1
                continue
            except Exception as exc:
                log.warning("[%s] could not load %s: %s", self.name, url, exc)
                continue
            scroll(page)
            for link in page_links(page):
                href = link["href"].split("?")[0]
                if "/movies/" not in href or href in found:
                    continue
                if self.cfg.movie_pattern.search(slug_text(href)) or self.cfg.movie_pattern.search(link["text"]):
                    found.append(href)
            if found:
                break  # the "upcoming" page is only a fallback
        if blocked == len(self.explore_urls):
            raise BlockedError("all BookMyShow listing pages are behind a bot check")
        if found:
            log.info("[%s] movie listings: %s", self.name, ", ".join(found))
        return found

    def _booking_page(self, page: Page, movie_url: str) -> list[Finding]:
        text = load_text(page, movie_url)
        if not BOOK_RE.search(text):
            return []
        findings = [Finding(self.name, BOOKING_OPEN, movie_url, "'Book tickets' is live.")]
        try:
            page.get_by_text(BOOK_RE).first.click(timeout=10_000)
            page.wait_for_timeout(4000)
            if "buytickets" not in page.url:  # format picker shown
                page.get_by_text(self.cfg.format_pattern).first.click(timeout=8000)
                page.wait_for_timeout(5000)
        except PWTimeout:
            return findings
        if _looks_blocked(page):
            raise BlockedError(page.url)
        evidence = imax_evidence(self.cfg, body_text(page))
        if "buytickets" in page.url and evidence:
            findings.append(Finding(
                self.name, IMAX, page.url,
                "IMAX showtimes are bookable!\n" + "\n".join(evidence),
            ))
        return findings


# ---------------------------------------------------------------- District

class DistrictSource:
    """District (Zomato) — finds the city-scoped movie page from the city listing,
    then looks for IMAX format labels / IMAX venues among the showtimes."""

    name = "District"

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.listing_urls = [
            f"https://www.district.in/movies/{cfg.city}-movie-tickets",
            f"https://www.district.in/movies/upcoming-movies-in-{cfg.city}",
        ]

    def check(self, ctx: BrowserContext) -> list[Finding]:
        page = ctx.new_page()
        try:
            return self._check(page)
        finally:
            save_debug(page, self.cfg.data_dir, "district")
            page.close()

    def _check(self, page: Page) -> list[Finding]:
        movie_url = self.cfg.district_movie_url or self._discover(page)
        if not movie_url:
            log.info("[%s] movie not listed for %s yet", self.name, self.cfg.city)
            return []
        findings = [Finding(self.name, LISTED, movie_url, f"Listed in {self.cfg.city.title()} on District.")]

        text = load_text(page, movie_url)
        scroll(page, 4)
        text = body_text(page) or text
        evidence = imax_evidence(self.cfg, text)
        if evidence:
            findings.append(Finding(
                self.name, IMAX, movie_url,
                f"IMAX shows in {self.cfg.city.title()} on District!\n" + "\n".join(evidence),
            ))
        else:
            log.info("[%s] movie page has no IMAX shows yet", self.name)
        return findings

    def _discover(self, page: Page) -> str:
        city_tag = f"in-{self.cfg.city}"
        candidates: list[str] = []
        for url in self.listing_urls:
            try:
                load_text(page, url)
            except BlockedError:
                raise
            except Exception as exc:
                log.warning("[%s] could not load %s: %s", self.name, url, exc)
                continue
            scroll(page)
            for link in page_links(page):
                href = urljoin(url, link["href"]).split("?")[0]
                if "/movies/" in href and (
                    self.cfg.movie_pattern.search(slug_text(href))
                    or self.cfg.movie_pattern.search(link["text"])
                ):
                    candidates.append(href)
            if candidates:
                break
        # Prefer the city-scoped page: it shows that city's showtimes.
        candidates.sort(key=lambda h: city_tag not in h)
        if candidates:
            log.info("[%s] movie page: %s", self.name, candidates[0])
        return candidates[0] if candidates else ""


# ---------------------------------------------------------------- generic

class UrlWatchSource:
    """Watches any page (PVR, a cinema's own site...) for the movie + IMAX."""

    def __init__(self, cfg: Config, url: str):
        self.cfg = cfg
        self.url = url
        self.name = urlparse(url).netloc or url

    def check(self, ctx: BrowserContext) -> list[Finding]:
        page = ctx.new_page()
        try:
            text = load_text(page, self.url)
            scroll(page, 3)
            text = body_text(page) or text
        finally:
            save_debug(page, self.cfg.data_dir, re.sub(r"\W+", "_", self.name))
            page.close()

        if not self.cfg.movie_pattern.search(text):
            log.info("[%s] movie not mentioned yet", self.name)
            return []
        findings = [Finding(self.name, LISTED, self.url, "Movie appears on this page.")]
        evidence = imax_evidence(self.cfg, text)
        if evidence and BOOK_RE.search(text):
            findings.append(Finding(self.name, IMAX, self.url, "IMAX + booking:\n" + "\n".join(evidence)))
        return findings


def build_sources(cfg: Config) -> list:
    sources: list = []
    if cfg.enable_bookmyshow:
        sources.append(BookMyShowSource(cfg))
    if cfg.enable_district:
        sources.append(DistrictSource(cfg))
    sources.extend(UrlWatchSource(cfg, url) for url in cfg.watch_urls)
    return sources
