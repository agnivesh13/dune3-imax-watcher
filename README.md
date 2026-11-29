# Dune: Part Three — AMB Victory (IMAX, Hyderabad) ticket watcher

A small Dockerized bot that watches **BookMyShow** and **District** for
*Dune: Part Three* (releasing 18 Dec 2026) shows at one cinema, **AMB Victory Cinemas,
RTC X Roads** (Hyderabad's IMAX screen for the film). It messages you on Telegram the
moment tickets go on sale there.

## How it works

Neither site has a public API, but both put their page data in the HTML as JSON
(BookMyShow: `window.__INITIAL_STATE__`, District: `__NEXT_DATA__`). The bot reads that
JSON over plain HTTP, with no browser. It gets exact per-show data: cinema, date,
time, screen format and seats left. A check takes about 30 seconds.

| Alert | When | Repeats |
|---|---|---|
| 🚨 **Tickets live at AMB Victory** | Any Dune show at the cinema, on either site, within the date window | every `IMAX_REMINDER_MINUTES`; a new date alerts immediately |
| ⚠️ Heads-up | AMB Victory appears in District's Hyderabad cinema list, **or** BookMyShow lists an IMAX format for Hyderabad | once |
| Trouble | `BLOCKED_ALERT_AFTER` checks in a row failed (blocked / page layout changed) | once per streak |
| Alive | Daily heartbeat | every `HEARTBEAT_HOURS` |

Per site:

- **BookMyShow** sells each format as a separate event (2D, 4DX, EPIQ, IMAX 2D…). The
  Hyderabad movie page lists the formats on sale in the city. The bot reads that list,
  then the showtimes of the 2D and any IMAX events for each date.
  BookMyShow's Cloudflare blocks Python's default HTTP client, so this source uses
  [`curl_cffi`](https://github.com/lexiforest/curl_cffi), which connects the way
  Chrome does. That goes around their bot protection and may conflict with their
  terms, so keep the interval gentle. To turn it off, set `ENABLE_BOOKMYSHOW=false`.
- **District** gets the Hyderabad movie page once per date (`?fromdate=YYYY-MM-DD`) and
  checks every session's cinema. It also watches the city's cinema list for AMB Victory.

## Quick start

```bash
cp .env.example .env        # fill in Telegram (or another channel)
docker compose up -d --build
docker compose logs -f
```

```bash
docker compose run --rm dune3-watcher --test-notify   # test your alerts
docker compose run --rm dune3-watcher --once          # one check, then exit
```

## Notifications

- **Telegram**: create a bot with [@BotFather](https://t.me/BotFather) (`/newbot`) and
  put the token in `TELEGRAM_BOT_TOKEN`. Send your bot a message, then open
  `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy `chat.id` into `TELEGRAM_CHAT_ID`.
- **Email (SMTP)**: for Gmail, set `SMTP_USER=you@gmail.com` and put an
  [App Password](https://myaccount.google.com/apppasswords) in `SMTP_PASSWORD`.
- **ntfy**: set `NTFY_TOPIC`. **Discord**: set `DISCORD_WEBHOOK_URL`.

## Configuration

Everything is in [`.env.example`](.env.example). The key settings:

| Variable | Default | Purpose |
|---|---|---|
| `VENUE_PATTERN` / `VENUE_LABEL` | AMB Victory | The cinema to watch (regex) and its display name |
| `START_DATE` / `DAYS_TO_CHECK` | `2026-12-16` / `7` | Show dates checked (from today, if later) |
| `CHECK_INTERVAL_SECONDS` | `300` | Time between checks (plus random jitter) |
| `FORMAT_PATTERN` | `\bimax\b` | Which BookMyShow format counts as an IMAX heads-up |
| `ENABLE_BOOKMYSHOW` / `ENABLE_DISTRICT` | `true` | Turn sources on or off |

The venue pattern deliberately doesn't match "RTC X Roads" alone. Devi, Sudarshan and
INOX Odeon are at RTC X Roads too.

## Operations

- `./data/state.json` records which alerts were already sent. Delete it to reset.
- `./data/debug/*.html` keeps the last page fetched from each site.
- The container has a healthcheck, and `docker ps` shows `unhealthy` if no check
  finished in 30 minutes.
- If a site changes its page layout, the bot warns you (Trouble alert) instead of
  failing silently.
