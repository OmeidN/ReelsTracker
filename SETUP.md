# Setup

## Local

Requirements: Python 3.11+ and Node 20+. macOS ships Python 3.9 as `python3`, so install a newer
Python first, either from <https://www.python.org/downloads/macos/> or with `brew install python@3.12`.
Get Node LTS from <https://nodejs.org> (or `brew install node`). Then open a new Terminal window.
`make install` picks the newest Python 3.11+ it finds.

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

Meta has two setups for reading your own Reels. The sync supports both, and `make auth-instagram`
asks which one you used:

* **Unified Login** (`graph.facebook.com`). Meta's docs say new apps can't set up Instagram Login
  any more, so if your app's Instagram menu shows **API setup with Unified login** and **API setup
  with Facebook login**, use this one. You don't need a Facebook Page, but the app has to be owned
  by a business portfolio (the Unified login page only appears when it is).
* **Instagram Login** (`graph.instagram.com`), for older apps that still have **API setup with
  Instagram login**. See [Older apps](#older-apps-instagram-login) below.

**Account requirements:** your Instagram account must be a **professional account** (Business or
Creator). To switch, open the Instagram app and go to Settings → Account type and tools → Switch to
professional account. The account must be **public** to be added to a Meta app.

**1. Create the Meta app**

1. Log in at <https://developers.facebook.com> first (top right, with the Facebook account you'll
   use for development; register as a developer if asked). Then go to
   <https://developers.facebook.com/apps> and click **Create app**. If you're logged out, that
   link shows "Page Not Found".
2. Pick the use case **Manage messaging & content on Instagram** (or **Other**, then the
   **Business** app type). When asked, connect the app to your business portfolio; create one if
   you don't have it yet.
3. In the left menu, open **Instagram → API setup with Unified login**.

**2. Create the login configuration**

On **API setup with Unified login**, under **1. Configure your app**:

1. Click **Create new configuration**.
2. **Access token:** System-user access token. **Expiration:** choose **Never** if it's offered,
   so you don't have to reconnect.
3. **Assets:** your Instagram account. You don't need an ad account.
4. **Permissions:** open **Edit permissions** and add **`instagram_manage_insights`**. It isn't in
   the default set, and the sync can't read Reel insights without it. Keep `instagram_basic`
   (needed). `instagram_manage_messages` is marked required by Meta; leave it if you can't remove
   it. The sync never uses messages, comments, publishing or ads.
5. Click **Use this configuration**.
6. **Redirect URL:** enter `https://example.com/callback` and click **Save**. Meta rejects
   `localhost`. The URL doesn't matter, because you paste the token into `make auth-instagram`
   yourself and nothing is ever sent to it.

**3. Get a token**

1. Further down the same page, under **Generate access tokens**, click **Add account** and invite
   your Instagram account as an **Instagram tester**.
2. Accept the invite on instagram.com: Settings → Website permissions → Apps and websites →
   Tester invites.
3. Back on the page, click **Generate token**, log in, and copy the token. Meta shows it only once.
4. Run:

   ```bash
   make auth-instagram
   ```

   Choose **u** (Unified login), paste the token (it isn't shown on screen), and enter the token's
   expiry in days if the configuration showed one, or leave it empty for Never. The command finds
   your Instagram account with `/me/assigned_instagram_accounts` and saves `IG_LOGIN=unified`,
   `IG_ACCESS_TOKEN` and `IG_USER_ID` to `.env`.

You don't need App Review or Live mode for this. Meta's App Review and Advanced Access apply when
other people's accounts log in to your app.

#### Older apps: Instagram Login

If your app still shows **API setup with Instagram login**: add your account there under
**Generate access tokens → Add account**, check that the permissions include
`instagram_business_basic` and `instagram_business_manage_insights`, click **Generate token**, then
run `make auth-instagram` and choose **i**. These tokens last **60 days**. Each sync refreshes the
token once it's at least 24 hours old, so it keeps rolling as long as you sync at least once every
60 days.

**3. Sync**

`make sync` lists your media, keeps only Reels (under Unified Login Meta doesn't return
`media_product_type`, so every video counts as a Reel), and reads these per-Reel insights, all of which
are **lifetime totals**:

| API metric | Stored as |
|---|---|
| `views` | views (the daily change is the difference between snapshots, and the first snapshot is the baseline) |
| `ig_reels_avg_watch_time` | avg view duration, in seconds |
| `reels_skip_rate` | skip rate: share of views that skipped in the first 3 seconds, 0 to 1 |
| `ig_reels_video_view_total_time` | total view time (stored, not shown yet) |

The old `plays`, `impressions` and `video_views` metrics are not used.

**Units to confirm on your first sync.** Meta's docs don't say what unit
`ig_reels_avg_watch_time` uses, or whether `reels_skip_rate` is 42.5 or 0.425. The defaults are
milliseconds and percent. The first sync prints one Reel's raw values next to how they were read.
Compare them with that Reel's insights in the Instagram app. If they don't match, set
`IG_AVG_WATCH_TIME_UNIT=s` or `IG_SKIP_RATE_SCALE=ratio` in `.env`. The raw values are kept, so
the snapshots can be corrected.

**Video length:** Instagram's API doesn't return it. % watched for a Reel appears once you link it
to the same video's YouTube or TikTok post (on the Link page), or enter the length on its detail
page. Until then it shows "—".

**Limits:** Instagram allows about 200 calls per hour per account. The sync spaces its calls out
and stops cleanly if Meta reports a rate limit. Reels older than `IG_MAX_AGE_DAYS` (730, Meta's
insights retention) are skipped. Insights can lag by up to 48 hours.

### TikTok

There are two ways to connect TikTok. `TIKTOK_API` in `.env` picks one:

* **Display API** (`TIKTOK_API=display`, the default) from TikTok for Developers
  (`developers.tiktok.com`). No business verification. It gives each video's **views** and
  **length** only. It has no average watch time, completion rate or retention curve, so those stay
  empty for TikTok.
* **API for Business** (`TIKTOK_API=business`, `business-api.tiktok.com`). It adds average watch
  time, completion rate and the retention curve, but TikTok asks for business verification (for
  example an IRS document showing an EIN). See [Option B](#option-b-tiktok-api-for-business).
* **Profile read** (`TIKTOK_API=scrape`). No developer app at all. Unofficial; see
  [Option C](#option-c-read-your-public-profile-no-app).

#### Option A: Display API (default)

Checked against TikTok's Login Kit for Desktop, token and video list docs (Dec 2026). Portal
labels may differ a little.

**1. Create the app**

1. Log in at <https://developers.tiktok.com> with your TikTok account, then open **Manage apps** and
   create an app (any name, such as ReelsTracker; you can register as an individual).
2. Add the products **Login Kit** and **Display API**.
3. In Login Kit, choose the **Desktop** platform and add the redirect URI
   `http://127.0.0.1:8766/callback/` exactly, including the trailing slash.
4. Make sure the scopes **`user.info.basic`** and **`video.list`** are added.

**2. Sandbox first, review if needed**

TikTok's sandbox lets you try an app without submitting it for review:

1. In the app, create a **Sandbox** and add your own TikTok account as a **target user** (it can
   take up to an hour to show up).
2. Copy the sandbox's **Client key** and **Client secret** into `.env`:

   ```
   TIKTOK_API=display
   TIKTOK_CLIENT_KEY=...
   TIKTOK_CLIENT_SECRET=...
   ```

TikTok's docs don't say whether `video.list` works in the sandbox. If `make sync` reports an
error about scopes or authorization, submit the production app for review (Login Kit + Display
API, scopes `user.info.basic` and `video.list`), then use the production client key and secret.

**3. Authorize and sync**

```bash
make auth-tiktok
make sync
```

`make auth-tiktok` opens TikTok in your browser. Log in and approve, and the tokens are saved to
`.env`. The access token lasts 2 hours and the refresh token 180 days. Each sync refreshes and
saves the newest refresh token, so the login keeps rolling as long as you sync at least every few
months. The sync warns 30 days before it would run out.

Each sync stores each public video's lifetime **views** (the daily change is the difference
between snapshots, and the first snapshot is the baseline) and its **length**. Only public posts
are returned.

#### Option B: TikTok API for Business

Set `TIKTOK_API=business` in `.env`. Uses **TikTok API for Business** (`business-api.tiktok.com`,
v1.3) and its TikTok Accounts (organic) endpoints. TikTok's portal docs only load in a browser, so
the endpoint and field names here were checked against a copy of the docs and an SDK.

**Account requirements**

* Switch your TikTok account to a **Business account** (TikTok app → Settings → Account →
  Switch to Business Account). It should have at least one published video and Analytics turned on.
* A TikTok for Business developer account at <https://business-api.tiktok.com/portal>. It's free;
  sign up with the same email.

**1. Create the developer app**

1. In the portal, go to **My Apps → Create app**.
2. Under permissions/scopes, add the **TikTok Accounts** scopes **`video.list`** and
   **`video.insights`**. `user.info.basic` is fine to add too.
3. Since March 20, 2026, TikTok asks you to fill in an **Accounts API permission application**
   before the app can be submitted or granted TikTok Accounts permissions. Do this early, because
   approval takes time. Say it's a private analytics tool that reads your own account's video
   metrics.
4. Set the **redirect URL** to `http://127.0.0.1:8766/callback`. If the portal only accepts
   HTTPS, use any HTTPS page you control, or `https://localhost/`. The auth step then asks you to
   paste the URL you land on.
5. Once the app has the TikTok Accounts permission, copy these from the app's
   **Basic Information** page into `.env`:

   ```
   TIKTOK_APP_ID=...
   TIKTOK_APP_SECRET=...
   TIKTOK_AUTH_URL=...        # the "TikTok account holder authorization URL"
   TIKTOK_REDIRECT_URI=http://127.0.0.1:8766/callback   # exactly as set in the app
   ```

**2. Authorize your account**

```bash
make auth-tiktok
```

This opens the authorization URL. Log in with your TikTok Business account and approve. The app
then exchanges the `auth_code` at `POST /tt_user/oauth2/token/` (codes are single-use and expire
after about 10 minutes) and saves these to `.env`:

* the access token, which lasts **24 hours** and is refreshed automatically through
  `/tt_user/oauth2/refresh_token/`
* the refresh token, which lasts **about 1 year**. Refreshing does **not** extend it, so you'll need
  to run `make auth-tiktok` again about once a year. The sync starts warning 30 days before it
  expires (hover the TikTok status at the top of the dashboard).
* your `open_id`, which the API uses as `business_id`

**3. Sync**

`make sync` calls `GET /business/video/list/` (20 videos per page) and stores these lifetime
totals:

| API field | Stored as |
|---|---|
| `video_views` | views (the daily change is the difference between snapshots, and the first snapshot is the baseline) |
| `average_time_watched` | avg view duration, in seconds |
| `video_duration` | video length, in seconds (also used for linked Instagram Reels) |
| `full_video_watched_rate` | completion rate, 0 to 1 |
| `total_time_watched`, `reach` | stored, not shown yet |
| `video_view_retention` | the per-second retention curve, shown next to YouTube's on the detail page |

% watched is calculated as `average_time_watched ÷ video_duration`. It isn't capped, so loops can
push it above 100%.

**Units to confirm:** TikTok's examples (such as `0.0395`) suggest `full_video_watched_rate` is a
0–1 ratio, but the docs don't say so. The first sync prints one video's raw value. Compare it with
"Watched full video" in TikTok Studio, and if it's 100× off, set `TIKTOK_RATE_SCALE=percent`.

**Gaps to expect:**

* Metrics arrive 24–48 hours late.
* TikTok may leave out `average_time_watched`, `full_video_watched_rate` and `reach` for videos
  with no plays, likes, comments or shares in the last 7 days. Those are stored as missing, not 0.
* Post data stops updating 365 days after publishing.
* For older history, or if the API isn't approved yet, use a TikTok Studio export on the Import
  page.

#### Option C: read your public profile (no app)

Unofficial. The sync uses [yt-dlp](https://github.com/yt-dlp/yt-dlp) to read your public
profile's video list once per sync, the same data anyone sees on your profile, with no login.
It stores each public video's **views** and **length**, in the same snapshots the Display API
uses, so you can switch to Option A later and keep the history. No average watch time.

TikTok changes its site often and blocks some networks, so this can stop working. When it does,
update yt-dlp first: `.venv/bin/pip install -U yt-dlp`. Reading TikTok this way isn't something
TikTok's terms allow, so keep it to your own account and the once-a-day sync.

1. Your account must be public.
2. Install the new dependency: `.venv/bin/pip install -r backend/requirements.txt`
3. In `.env`:

   ```
   TIKTOK_API=scrape
   TIKTOK_USERNAME=yourname      # without the @
   ```

4. Run `make sync`. No `make auth-tiktok` needed.

If the sync says **"Unable to extract secondary user ID"**, give it your profile's internal id:
open one of your videos in a desktop browser, choose View → Developer → View Source, search for
`secUid`, and copy the value after it (a long string starting `MS4wLjABAAAA`). Put it in `.env` as
`TIKTOK_SEC_UID=...` and sync again.
