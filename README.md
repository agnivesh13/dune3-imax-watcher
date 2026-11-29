# Dune: Part Three — IMAX Hyderabad ticket watcher

A Dockerized bot that keeps checking **BookMyShow** and **District** for
*Dune: Part Three* (releasing 18 Dec 2026) **IMAX** shows in **Hyderabad**, and pings
your phone (Telegram / ntfy / Discord) when they go live.

It uses headless Chromium (Playwright) because both sites render with JavaScript and
block plain HTTP scrapers.

## Alerts

| Alert | When | Repeats |
|---|---|---|
| `listed` | The movie shows up on a site's Hyderabad listing | once |
| `booking_open` | "Book tickets" is live on BookMyShow's movie page | once |
| **`imax`** (urgent) | An IMAX listing, an IMAX format label, or an IMAX venue (AMB Victory Cinemas, RTC X Roads) appears | every `IMAX_REMINDER_MINUTES` |

How it decides it has found IMAX:

- **BookMyShow** lists each format as its own title (e.g. `dune-part-three-4dx`). The bot
  scans the Hyderabad listing and alerts when a Dune entry with `imax` in its URL appears.
  It also tries clicking through to showtimes, but BookMyShow's movie pages usually show
  a Cloudflare block to bots, so the listing is the dependable signal.
- **District**: the bot finds the Hyderabad movie page, then looks for a short IMAX
  format label (like `IMAX 2D`) or an IMAX venue name in the showtimes. The movie
  description also mentions "IMAX" in long sentences, and those are ignored.

## Quick start

```bash
cp .env.example .env        # then fill in a notification channel (see below)
docker compose up -d --build
docker compose logs -f
```

Test your notifications:

```bash
docker compose run --rm dune3-watcher --test-notify
```

Run a single check:

```bash
docker compose run --rm dune3-watcher --once
```

## Notifications (set any one or more in `.env`)

- **Telegram**: message [@BotFather](https://t.me/BotFather) and run `/newbot` to get
  `TELEGRAM_BOT_TOKEN`. Send your bot a message, then get your id from
  [@userinfobot](https://t.me/userinfobot) and put it in `TELEGRAM_CHAT_ID`.
- **ntfy** (easiest): install the ntfy app, subscribe to a hard-to-guess topic, and set
  `NTFY_TOPIC` to it. IMAX alerts are sent at urgent priority.
- **Discord**: Channel settings → Integrations → Webhooks → copy the URL into `DISCORD_WEBHOOK_URL`.

## Configuration

All settings are in [`.env.example`](.env.example). The main ones:

| Variable | Default | Purpose |
|---|---|---|
| `CITY` | `hyderabad` | City slug used in the site URLs |
| `MOVIE_PATTERN` | `dune…(three\|3\|iii)` | Regex for the movie title or URL slug |
| `FORMAT_PATTERN` | `\bimax\b` | Regex for the format you want |
| `VENUE_PATTERN` | AMB Victory | Regex for IMAX venues; a match on the showtimes page triggers an `imax` alert |
| `CHECK_INTERVAL_SECONDS` | `300` | Time between checks (plus random jitter) |
| `BMS_MOVIE_URL` / `DISTRICT_MOVIE_URL` | – | Use a fixed movie page instead of finding it on the listing |
| `WATCH_URLS` | – | Comma-separated extra pages to watch |

## Operations

- State (alerts already sent) is saved in `./data/state.json`, so a restart doesn't
  re-send old alerts. Delete that file to reset.
- `./data/debug/*.png|html` holds the last page the bot saw on each site. Look here
  if detection seems off.
- The container has a healthcheck, and `docker ps` shows `unhealthy` if no check has
  finished in 30 minutes.
- If a site shows bot-check pages `BLOCKED_ALERT_AFTER` times in a row, you get a
  warning so you know to check manually.
- Keep the interval at a few minutes. Checking more often increases the chance of
  being blocked.

## Limitations

The bot reads visible text and URLs, not private APIs, so it keeps working through
small site redesigns. Bot protection can still block it, especially from datacenter
IPs. It works best on a home connection or a Raspberry Pi. Treat it as an early
warning and not a guarantee.
