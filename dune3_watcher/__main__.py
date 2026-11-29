"""Entry point: `python -m dune3_watcher [--once] [--test-notify]`."""
from __future__ import annotations

import argparse
import logging
import random
import signal
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

from .config import Config
from .notifier import Notifier
from .sources import BOOKING_OPEN, IMAX, LISTED, BlockedError, Finding, build_sources
from .state import State

log = logging.getLogger("dune3_watcher")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TITLES = {
    LISTED: "Dune: Part Three is listed",
    BOOKING_OPEN: "Dune: Part Three booking is OPEN",
    IMAX: "DUNE PART THREE IMAX TICKETS ARE LIVE",
}

_stop = False


def _handle_stop(*_):
    global _stop
    _stop = True
    log.info("Stop requested, finishing current cycle...")


def run_cycle(cfg: Config, notifier: Notifier, state: State) -> list[Finding]:
    findings: list[Finding] = []
    blocked = False
    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            headless=cfg.headless,
            args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
        )
        ctx = browser.new_context(
            user_agent=USER_AGENT,
            locale="en-IN",
            timezone_id="Asia/Kolkata",
            viewport={"width": 1366, "height": 900},
        )
        ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
        for source in build_sources(cfg):
            try:
                findings.extend(source.check(ctx))
            except BlockedError as exc:
                blocked = True
                log.warning("[%s] blocked: %s", source.name, exc)
            except Exception as exc:
                log.exception("[%s] check failed: %s", source.name, exc)
        browser.close()

    _handle_blocked(cfg, notifier, state, blocked)
    for finding in findings:
        _maybe_alert(cfg, notifier, state, finding)
    return findings


def _handle_blocked(cfg: Config, notifier: Notifier, state: State, blocked: bool) -> None:
    streak = state.data.get("blocked_streak", 0) + 1 if blocked else 0
    state.data["blocked_streak"] = streak
    state.save()
    if blocked and streak == cfg.blocked_alert_after:
        notifier.send(
            "Dune watcher is being blocked",
            f"The booking site has shown a bot-check page {streak} checks in a row. "
            "The watcher keeps trying, but check manually for now.",
        )


def _maybe_alert(cfg: Config, notifier: Notifier, state: State, f: Finding) -> None:
    last = state.last_alert(f.key)
    if last:
        # Only IMAX alerts repeat (as reminders); everything else fires once.
        if f.level != IMAX or cfg.imax_reminder_minutes <= 0:
            return
        if time.time() - last < cfg.imax_reminder_minutes * 60:
            return
    notifier.send(f"{TITLES[f.level]} ({f.source})", f.detail, f.url, urgent=f.level == IMAX)
    state.mark_alert(f.key)


def _heartbeat(cfg: Config, notifier: Notifier, state: State) -> None:
    Path(cfg.data_dir, "heartbeat").write_text(str(int(time.time())))
    if cfg.heartbeat_hours <= 0:
        return
    if time.time() - state.data.get("last_heartbeat", 0) >= cfg.heartbeat_hours * 3600:
        notifier.send("Dune watcher is alive", f"Still checking {cfg.city.title()} for IMAX shows.")
        state.data["last_heartbeat"] = time.time()
        state.save()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="run a single check and exit")
    parser.add_argument("--test-notify", action="store_true", help="send a test alert and exit")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    cfg = Config.from_env()
    Path(cfg.data_dir).mkdir(parents=True, exist_ok=True)
    notifier = Notifier(cfg)
    state = State(Path(cfg.data_dir) / "state.json")

    if args.test_notify:
        notifier.send("Dune watcher test", "Notifications are working.", urgent=True)
        return 0

    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)
    log.info("Watching for Dune: Part Three IMAX shows in %s", cfg.city.title())

    while not _stop:
        started = time.time()
        try:
            found = run_cycle(cfg, notifier, state)
            log.info("Cycle done in %.0fs: %s", time.time() - started,
                     ", ".join(f"{f.source}:{f.level}" for f in found) or "nothing yet")
        except Exception:
            log.exception("Cycle crashed; will retry next interval")
        _heartbeat(cfg, notifier, state)
        if args.once:
            break
        delay = cfg.check_interval_seconds + random.randint(0, max(cfg.jitter_seconds, 0))
        log.info("Sleeping %ss", delay)
        for _ in range(delay):
            if _stop:
                break
            time.sleep(1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
