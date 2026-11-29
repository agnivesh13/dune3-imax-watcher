"""Entry point: `python -m dune3_watcher [--once] [--test-notify]`."""
from __future__ import annotations

import argparse
import logging
import random
import signal
import sys
import time
from pathlib import Path

from .config import Config
from .notifier import Notifier
from .sources import HEADS_UP, TARGET, BlockedError, Finding, LayoutChangedError, build_sources
from .state import State

log = logging.getLogger("dune3_watcher")

def _title(cfg: Config, level: str) -> str:
    if level == TARGET:
        return f"DUNE: PART THREE TICKETS LIVE AT {cfg.venue_label.upper()}"
    return f"Heads-up: {cfg.venue_label} booking is close"

_stop = False


def _handle_stop(*_):
    global _stop
    _stop = True
    log.info("Stop requested, finishing current cycle...")


def run_cycle(cfg: Config, notifier: Notifier, state: State) -> list[Finding]:
    findings: list[Finding] = []
    problems: list[str] = []
    for source in build_sources(cfg):
        try:
            findings.extend(source.check())
        except BlockedError as exc:
            problems.append(f"{source.name}: blocked ({exc})")
            log.warning("[%s] blocked: %s", source.name, exc)
        except LayoutChangedError as exc:
            problems.append(f"{source.name}: page layout changed ({exc})")
            log.error("[%s] %s", source.name, exc)
        except Exception as exc:
            problems.append(f"{source.name}: {exc}")
            log.exception("[%s] check failed: %s", source.name, exc)

    _handle_problems(cfg, notifier, state, problems)
    for finding in findings:
        _maybe_alert(cfg, notifier, state, finding)
    return findings


def _handle_problems(cfg: Config, notifier: Notifier, state: State, problems: list[str]) -> None:
    streak = state.data.get("blocked_streak", 0) + 1 if problems else 0
    state.data["blocked_streak"] = streak
    state.save()
    if problems and streak == cfg.blocked_alert_after:
        notifier.send(
            "Dune watcher is having trouble",
            f"{streak} checks in a row had problems:\n" + "\n".join(problems)
            + "\n\nIt keeps retrying, but check the sites manually for now.",
        )


def _maybe_alert(cfg: Config, notifier: Notifier, state: State, f: Finding) -> None:
    last = state.last_alert(f.key)
    seen = set(state.data.setdefault("signatures", {}).get(f.key, []))
    new_items = set(f.signature) - seen
    if last and not new_items:
        # Only target alerts repeat (as reminders); heads-ups fire once.
        if f.level != TARGET or cfg.imax_reminder_minutes <= 0:
            return
        if time.time() - last < cfg.imax_reminder_minutes * 60:
            return
    title = _title(cfg, f.level)
    if last and new_items:
        title = f"NEW: {title}"
    notifier.send(f"{title} ({f.source})", f.detail, f.url, urgent=f.level == TARGET)
    state.data["signatures"][f.key] = sorted(seen | set(f.signature))
    state.mark_alert(f.key)


def _heartbeat(cfg: Config, notifier: Notifier, state: State) -> None:
    Path(cfg.data_dir, "heartbeat").write_text(str(int(time.time())))
    if cfg.heartbeat_hours <= 0:
        return
    if time.time() - state.data.get("last_heartbeat", 0) >= cfg.heartbeat_hours * 3600:
        notifier.send("Dune watcher is alive", f"Still checking BookMyShow and District for {cfg.venue_label}.")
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
    log.info("Watching for Dune: Part Three at %s (channels: %s)",
             cfg.venue_label, ", ".join(n for n, _ in notifier.channels) or "none")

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
