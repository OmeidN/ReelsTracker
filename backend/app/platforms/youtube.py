"""YouTube Shorts: YouTube Data API v3 (uploads, titles, durations) + YouTube Analytics API v2
(daily views/engagedViews/averageViewDuration/averageViewPercentage, retention curve).

Units in: averageViewDuration seconds, averageViewPercentage percent (0-100+),
audienceWatchRatio ratio, relativeRetentionPerformance 0-1. Stored: seconds and 0-1.
"""
from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta

import httpx
from sqlalchemy.orm import Session

from .. import config, env_store
from ..models import Post, RetentionCurve
from ..services.snapshots import recompute_post, upsert_snapshot
from ..units import parse_datetime, parse_iso8601_duration, pct_to_ratio, to_float, to_int, utcnow
from .base import PlatformSync, SyncContext
from .http import ApiError, Http
from .oauth_local import catch_code, pkce_pair

log = logging.getLogger("reelstracker.youtube")

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
DATA_API = "https://www.googleapis.com/youtube/v3"
ANALYTICS_API = "https://youtubeanalytics.googleapis.com/v2/reports"
SCOPES = [
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
REDIRECT_PORT = 8765
# Shorts can be up to 3 minutes. Longer videos are never Shorts, so they're skipped
# without spending an Analytics call; shorter ones are confirmed via creatorContentType.
MAX_SHORT_SECONDS = 180
DAILY_METRICS = ["views", "engagedViews", "averageViewDuration", "averageViewPercentage"]
# v2: the first version also cached videos whose content type wasn't recognised; start fresh.
NON_SHORTS_CACHE = config.DB_PATH.parent / "youtube_non_shorts_v2.json"
# creatorContentType values that mean "definitely not a Short". Anything else that isn't
# SHORTS (e.g. an unspecified type on recent days) is kept and judged by duration instead.
NOT_SHORT_TYPES = {"VIDEO_ON_DEMAND", "LIVE_STREAM", "STORY"}


class YouTubeClient:
    def __init__(self, transport: httpx.BaseTransport | None = None, sleep=None):
        self.http = Http(transport=transport, **({"sleep": sleep} if sleep else {}))
        self._token: str | None = None
        self._token_exp: datetime | None = None

    # ---- auth ----
    def access_token(self) -> str:
        if self._token and self._token_exp and utcnow() < self._token_exp:
            return self._token
        refresh = env_store.get("YOUTUBE_REFRESH_TOKEN")
        if not refresh:
            raise RuntimeError("YOUTUBE_REFRESH_TOKEN missing; run `make auth-youtube`")
        try:
            tok = self.http.post(TOKEN_URL, data={
                "client_id": env_store.get("GOOGLE_CLIENT_ID"),
                "client_secret": env_store.get("GOOGLE_CLIENT_SECRET"),
                "refresh_token": refresh,
                "grant_type": "refresh_token",
            })
        except ApiError as e:
            if "invalid_grant" in e.body:
                raise RuntimeError(
                    "Google refresh token was revoked or expired (apps left in 'Testing' expire after 7 days). "
                    "Run `make auth-youtube` again; see SETUP.md"
                ) from e
            raise
        self._token = tok["access_token"]
        self._token_exp = utcnow() + timedelta(seconds=int(tok.get("expires_in", 3600)) - 120)
        return self._token

    def _get(self, url: str, params: dict) -> dict:
        return self.http.get(url, params=params, headers={"Authorization": f"Bearer {self.access_token()}"})

    # ---- Data API ----
    def uploads_playlist(self) -> str:
        r = self._get(f"{DATA_API}/channels", {"part": "contentDetails", "mine": "true"})
        items = r.get("items") or []
        if not items:
            raise RuntimeError(
                "This Google login has no YouTube channel. If your channel is a Brand Account, run "
                "`make auth-youtube` again and pick the channel's name (not your personal account) "
                "when Google asks which account to use")
        return items[0]["contentDetails"]["relatedPlaylists"]["uploads"]

    def upload_ids(self, playlist_id: str) -> list[str]:
        ids, token = [], None
        while True:
            params = {"part": "contentDetails", "playlistId": playlist_id, "maxResults": 50}
            if token:
                params["pageToken"] = token
            r = self._get(f"{DATA_API}/playlistItems", params)
            ids += [it["contentDetails"]["videoId"] for it in r.get("items", [])]
            token = r.get("nextPageToken")
            if not token:
                return ids

    def videos(self, ids: list[str]) -> list[dict]:
        out = []
        for i in range(0, len(ids), 50):
            r = self._get(f"{DATA_API}/videos", {"part": "snippet,contentDetails", "id": ",".join(ids[i:i + 50])})
            out += r.get("items", [])
        return out

    # ---- Analytics API ----
    def report(self, params: dict) -> list[dict]:
        r = self._get(ANALYTICS_API, {"ids": "channel==MINE", **params})
        names = [h["name"] for h in r.get("columnHeaders", [])]
        return [dict(zip(names, row)) for row in r.get("rows") or []]

    def daily(self, video_id: str, start: date, end: date, with_content_type: bool = True) -> list[dict]:
        return self.report({
            "startDate": start.isoformat(),
            "endDate": end.isoformat(),
            "metrics": ",".join(DAILY_METRICS),
            "dimensions": "day,creatorContentType" if with_content_type else "day",
            "filters": f"video=={video_id}",
            "sort": "day",
        })

    def retention(self, video_id: str, start: date, end: date) -> tuple[list[dict], bool]:
        """Returns (rows, has_relative). Retries without relativeRetentionPerformance if rejected."""
        base = {"startDate": start.isoformat(), "endDate": end.isoformat(),
                "dimensions": "elapsedVideoTimeRatio", "filters": f"video=={video_id}",
                "sort": "elapsedVideoTimeRatio"}
        try:
            return self.report({**base, "metrics": "audienceWatchRatio,relativeRetentionPerformance"}), True
        except ApiError as e:
            if e.status != 400:
                raise
            return self.report({**base, "metrics": "audienceWatchRatio"}), False


class YouTubeSync(PlatformSync):
    name = "youtube"

    def __init__(self, client: YouTubeClient | None = None, non_shorts_cache=None):
        self.client = client or YouTubeClient()
        self.cache_path = non_shorts_cache or NON_SHORTS_CACHE

    def is_configured(self) -> tuple[bool, str]:
        missing = [k for k in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN")
                   if not env_store.get(k)]
        if missing:
            return False, f"{', '.join(missing)} missing in .env; see SETUP.md (YouTube) and run `make auth-youtube`"
        return True, ""

    def sync(self, session: Session, ctx: SyncContext) -> None:
        c = self.client
        non_shorts = _load_non_shorts(self.cache_path)
        ids = c.upload_ids(c.uploads_playlist())
        known = {p.platform_video_id: p for p in session.query(Post).filter_by(platform="youtube")}
        to_check = [i for i in ids if i not in non_shorts]
        content_type_ok = True
        skipped: list[str] = []

        for v in c.videos(to_check):
            vid = v["id"]
            dur = parse_iso8601_duration(v["contentDetails"]["duration"])
            if dur > MAX_SHORT_SECONDS:
                non_shorts.add(vid)
                continue
            snip = v["snippet"]
            published = parse_datetime(snip["publishedAt"])
            post = known.get(vid)
            start = published.date()
            if post is not None:
                last = max((s.captured_on for s in post.snapshots if s.source == "api"), default=None)
                if last:
                    start = max(start, last - timedelta(days=config.YOUTUBE_REFETCH_DAYS))

            rows = []
            if content_type_ok:
                try:
                    rows = c.daily(vid, start, ctx.today)
                except ApiError as e:
                    if e.status != 400:
                        raise
                    content_type_ok = False
                    ctx.notes.append("creatorContentType rejected; using duration <= 3 min to identify Shorts")
            if content_type_ok:
                types = {str(r.get("creatorContentType") or "").upper() for r in rows}
                if not rows and post is None:
                    # No Analytics rows yet (data lags 1-3 days), so we can't tell if it's a Short.
                    ctx.notes.append(f"{vid}: no analytics yet, will check next sync")
                    continue
                if "SHORTS" in types:
                    rows = [r for r in rows if str(r.get("creatorContentType") or "").upper() == "SHORTS"]
                elif rows and types <= NOT_SHORT_TYPES:
                    non_shorts.add(vid)
                    skipped.append(f"{vid} ({'/'.join(sorted(types))})")
                    continue
                elif rows:
                    # Unrecognised type: <= 3 min, so keep it as a Short and say so.
                    ctx.notes.append(f"{vid}: YouTube content type {sorted(types)}; counted as a Short by length")
            else:
                rows = c.daily(vid, start, ctx.today, with_content_type=False)

            if post is None:
                post = Post(platform="youtube", platform_video_id=vid)
                session.add(post)
                known[vid] = post
            post.title = snip.get("title")
            post.caption = (snip.get("description") or "")[:2000] or None
            post.published_at = published
            post.duration_s = dur
            post.duration_source = "api"
            session.flush()

            for r in rows:
                day = date.fromisoformat(r["day"])
                if not ctx.claim("youtube", vid, day):
                    continue
                upsert_snapshot(
                    session, post, day,
                    views_daily=to_int(r.get("views")),
                    avg_view_duration_s=to_float(r.get("averageViewDuration")),
                    avg_pct_watched_reported=pct_to_ratio(r.get("averageViewPercentage")),
                    extras={"engaged_views": to_float(r.get("engagedViews"))},
                    source="api", recompute=False,
                )
                ctx.written += 1
            recompute_post(post)
            self._sync_curve(session, post, published.date(), ctx)
            session.commit()

        if skipped:
            ctx.notes.append(f"not Shorts, skipped: {', '.join(skipped)}")
        _save_non_shorts(self.cache_path, non_shorts)

    def _sync_curve(self, session: Session, post: Post, published: date, ctx: SyncContext) -> None:
        if not ctx.claim("youtube-curve", post.platform_video_id, ctx.today):
            return
        rows, has_rel = self.client.retention(post.platform_video_id, published, ctx.today)
        if not rows:
            ctx.notes.append(f"no retention curve returned for {post.platform_video_id}")
            return
        session.query(RetentionCurve).filter_by(post_id=post.id, captured_on=ctx.today).delete()
        for r in rows:
            session.add(RetentionCurve(
                post_id=post.id, captured_on=ctx.today,
                elapsed_ratio=float(r["elapsedVideoTimeRatio"]),
                audience_watch_ratio=to_float(r.get("audienceWatchRatio")),
                relative_performance=to_float(r.get("relativeRetentionPerformance")) if has_rel else None,
            ))


def _load_non_shorts(path) -> set[str]:
    try:
        return set(json.loads(path.read_text()))
    except (OSError, ValueError):
        return set()


def _save_non_shorts(path, ids: set[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(sorted(ids)))


def authorize() -> None:
    """`make auth-youtube`: loopback OAuth with PKCE, stores the refresh token in .env."""
    cid, secret = env_store.get("GOOGLE_CLIENT_ID"), env_store.get("GOOGLE_CLIENT_SECRET")
    if not cid or not secret:
        raise SystemExit("Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in .env first (see SETUP.md)")
    verifier, challenge = pkce_pair()
    redirect = f"http://127.0.0.1:{REDIRECT_PORT}/callback"
    res = catch_code(AUTH_URL, {
        "client_id": cid, "redirect_uri": redirect, "response_type": "code",
        "scope": " ".join(SCOPES), "access_type": "offline", "prompt": "consent",
        "code_challenge": challenge, "code_challenge_method": "S256",
    }, port=REDIRECT_PORT)
    tok = Http().post(TOKEN_URL, data={
        "client_id": cid, "client_secret": secret, "code": res["code"], "code_verifier": verifier,
        "grant_type": "authorization_code", "redirect_uri": redirect,
    })
    if "refresh_token" not in tok:
        raise SystemExit("Google returned no refresh token. Remove the app's access at "
                         "https://myaccount.google.com/permissions and run again.")
    granted = set(tok.get("scope", "").split())
    missing = [s for s in SCOPES if s not in granted]
    env_store.set_many({"YOUTUBE_REFRESH_TOKEN": tok["refresh_token"]})
    print("Saved YOUTUBE_REFRESH_TOKEN to .env")
    if missing:
        print(f"Warning: these scopes were not granted: {missing}. Run again and tick every box.")
