# Setup

## Local

Requirements: Python 3.11+ and Node 20+. macOS ships Python 3.9 as `python3`, so install a newer one first with `brew install python@3.12 node`. `make install` picks the newest Python 3.11+ it finds.

```bash
make install
cp .env.example .env    # .env is gitignored. Secrets and tokens live only there.
make seed && make dev   # try it with fake data
make reset-db           # then start clean for real data
```

## Importing data (works without any API)

Go to **Import** in the dashboard and upload a CSV or XLSX file: one row per video per day.
See `samples/` for two examples (a TikTok Studio-style export and a generic template), and the
Import page for the column list. Rules:

* `views` is a lifetime total. Use `views_daily` for per-day numbers.
* Rates are 0–1 unless the header contains `%` / `percent` or the value ends in `%`.
* Durations are in seconds, or `mm:ss`. A header containing `ms` means milliseconds.
* An optional `content_item` column links each row's post to a content item with that name.

## Platform APIs

Each platform gets its own section here as it is connected, in this order: YouTube, then
Instagram, then TikTok. Each section covers creating the developer app, the scopes to request,
account requirements, and running the OAuth flow locally.

### YouTube

_Coming in the next stage._

### Instagram

_Coming after YouTube._

### TikTok

_Coming after Instagram._
