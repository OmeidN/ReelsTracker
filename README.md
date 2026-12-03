# ReelsTracker

A personal, local dashboard for how short-form videos perform on **YouTube Shorts, TikTok and
Instagram Reels**. Retention comes first, then views. The same video posted on all three platforms
is grouped into one *content item* so you can compare the platforms side by side.

## Quick start

```bash
make install     # Python venv + npm packages
make seed        # fake data so the dashboard works before any API is connected
make dev         # backend :8000 + frontend :5173 → open http://localhost:5173
make test
make auth-youtube     # once, after the YouTube steps in SETUP.md
make auth-instagram   # once, after the Instagram steps in SETUP.md
make auth-tiktok      # once, after the TikTok steps in SETUP.md
```

When you're ready for real data, run `make reset-db`, then import CSVs (Import page) or connect the
platforms (see [SETUP.md](SETUP.md)) and run `make sync`. Use `make schedule` to keep a process
running that syncs once a day at `SYNC_TIME` (default 06:00). A daily cron entry calling `make sync`
works too.

## Stack

Python + FastAPI backend. httpx (for the platform APIs), pandas/openpyxl (for the importer) and APScheduler cover
most of the work. SQLite for storage, and React + Vite + Recharts for the frontend.

```
backend/app/
  models.py            schema (SQLAlchemy)
  units.py             all unit conversion (seconds, 0–1 rates, ISO durations, % → ratio)
  services/snapshots.py  delta / baseline / gap logic
  services/importer.py   CSV/XLSX importer
  services/linking.py    content items, link suggestions, video-length fallback
  services/metrics.py    metric registry (add metrics here)
  platforms/           one module per platform API (youtube.py, instagram.py, tiktok_display.py, tiktok.py)
  sync.py              `make sync` / `make schedule`
  api/routes.py        JSON API for the frontend
  seed.py              fake data
backend/tests/         pytest
frontend/src/          React app (pages/, components/)
samples/               example import files
data/reels.db          the database (gitignored)
```

## Data rules

* **Units.** Durations are stored in seconds and rates as 0–1 floats. Conversion happens only at
  the edges (platform clients, importer, UI).
* **% watched** = average view duration ÷ video length. YouTube's own `averageViewPercentage` is
  used as-is; TikTok and Instagram are calculated. It is **not capped** at 100%, because loops and
  replays can push it above that.
* **Snapshots.** Each sync writes one row per video per day. Re-running a sync updates that day's
  row instead of adding another.
  * YouTube reports views per day, so its daily numbers are real values.
  * TikTok and Instagram only report lifetime totals. Their daily change is this snapshot minus
    the previous one. A video's first snapshot is marked **baseline** and has no daily change, so
    it never shows up as a spike.
* **Missed days.** The next snapshot's change covers the whole gap (`gap_days` > 1). Charts spread
  it evenly over the missed days and draw that part dashed.
* **Retention metrics** (avg view duration, % watched, completion, skip rate) are averages. They
  are stored as-is and charted as a trend, never subtracted.
* **Imports** are marked `IMP` in the UI and never overwrite data that came from an API.
* **Video length for Instagram.** Instagram's API doesn't return it, so it is copied from the
  linked YouTube/TikTok post (`LEN` marker) or entered by hand on the detail page.
* **Adding metrics later.** Add a row to `services/metrics.py` (`count` metrics get deltas,
  `average` metrics are stored as-is). Values go in `snapshot_metrics`, so no migration is needed.

## Overview numbers

For the selected range, retention averages use each video's latest snapshot inside the range, and
views are views gained inside the range. Under "All time", views are lifetime totals.
