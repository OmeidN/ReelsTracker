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

Uses the **YouTube Data API v3** (to list your uploads, with titles, publish dates and lengths)
and the **YouTube Analytics API v2** (for daily metrics and the retention curve). Both are free.
Each sync uses a few calls per Short.

**Account requirements:** the Google account that owns the channel. Nothing else.

**1. Create the Google Cloud project and OAuth client**

1. Go to <https://console.cloud.google.com/> and create a new project, for example `reelstracker`.
2. Open **APIs & Services → Library** and enable **YouTube Data API v3** and
   **YouTube Analytics API**.
3. Open **Google Auth Platform → Audience** (the OAuth consent screen) and pick the user type.
   * **Personal**, if it's offered. This is the best choice: tokens don't expire after 7 days and
     there's no unverified-app screen. You can only pick it when the project is first set up, and
     it can't be changed later.
   * **External** otherwise. Add your own Google account under **Test users**. While the app is in
     **Testing**, Google expires the refresh token **7 days** after you sign in, so you'd have to
     run `make auth-youtube` again every week. To avoid that, click **Publish app** to move it to
     *In production*. Leave it unverified: you'll see an "unverified app" warning when you sign
     in, and you can click through it.
     Since October 2026, some people have found the Publish button greyed out with nothing to fix
     on the Branding page. If that happens to you, create a new project and pick **Personal**.
4. Under **Data access**, add the scopes
   `https://www.googleapis.com/auth/youtube.readonly` and
   `https://www.googleapis.com/auth/yt-analytics.readonly`.
5. Under **Clients**, create an **OAuth client ID** of type **Desktop app**. Copy the client ID and
   secret into `.env`:

   ```
   GOOGLE_CLIENT_ID=....apps.googleusercontent.com
   GOOGLE_CLIENT_SECRET=...
   ```

**2. Sign in locally**

```bash
make auth-youtube
```

This opens your browser. Sign in with the channel's Google account and tick both permissions.
The browser then redirects to `http://127.0.0.1:8765/callback`, where the app catches the code
and saves `YOUTUBE_REFRESH_TOKEN` in `.env`. Desktop-app clients allow loopback redirects, so
there's nothing to register. Access tokens last 1 hour and are refreshed automatically on every
sync.

**3. Sync**

```bash
make sync          # or `make schedule` to run it daily
```

What it does:

* It lists your uploads and skips anything longer than 3 minutes. Each remaining video is checked
  with the Analytics `creatorContentType` dimension, and only `SHORTS` are kept. Videos that turn
  out not to be Shorts are remembered in `data/youtube_non_shorts.json`, so they don't cost calls
  again.
* It fetches `views`, `engagedViews`, `averageViewDuration` and `averageViewPercentage` per day,
  starting from the publish date on the first sync. After that it re-fetches only the last
  `YOUTUBE_REFETCH_DAYS` (3) days, because YouTube's numbers settle late.
* It fetches the retention curve (`elapsedVideoTimeRatio` with `audienceWatchRatio` and
  `relativeRetentionPerformance`) for each Short, one video per call.
* If YouTube returns no curve for a Short, the detail page says so. Nothing is estimated.

A brand-new Short shows up once YouTube Analytics has data for it, usually 1 to 3 days after
publishing. If the sync says the refresh token was revoked or expired, run `make auth-youtube`
again.

**About the view count:** since March 2025, YouTube's `views` for Shorts counts every start and
replay. `engagedViews` (stored alongside it) uses the older, stricter method. The dashboard
shows `views`.

### Instagram

_Coming after YouTube._

### TikTok

_Coming after Instagram._
