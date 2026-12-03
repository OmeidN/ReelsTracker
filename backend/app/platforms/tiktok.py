"""TikTok via TikTok API for Business (business-api.tiktok.com), TikTok Accounts / organic
endpoints, v1.3. Not the Display API.

GET /business/video/list/ returns lifetime-only metrics per video: video_views,
average_time_watched (s), full_video_watched_rate, total_time_watched (s), reach,
video_duration (s), create_time, caption, item_id, and video_view_retention (per-second curve).

Tokens: access token lasts 24h, refresh token ~1 year and refreshing does NOT extend it,
so a fresh `make auth-tiktok` is needed about once a year (the sync warns 30 days ahead).
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta

import httpx
from sqlalchemy.orm import Session

from .. import env_store
from ..models import Post, RetentionCurve
from ..services.linking import resolve_linked_durations
from ..services.snapshots import upsert_snapshot
from ..units import parse_datetime, to_float, to_int, utcnow
from .base import PlatformSync, SyncContext
from .http import Http
from .oauth_local import catch_code

log = logging.getLogger("reelstracker.tiktok")

BASE = os.getenv("TIKTOK_API_BASE", "https://business-api.tiktok.com/open_api/v1.3")
FIELDS = [
    "item_id", "create_time", "caption", "share_url", "video_duration", "video_views", "reach",
    "average_time_watched", "total_time_watched", "full_video_watched_rate", "video_view_retention",
]
REDIRECT_PORT = 8766
REFRESH_WARN_DAYS = 30


class TikTokError(RuntimeError):
    pass


class TikTokClient:
    def __init__(self, transport: httpx.BaseTransport | None = None, sleep=None):
        self.http = Http(transport=transport, min_interval=0.3, **({"sleep": sleep} if sleep else {}))

    @staticmethod
    def _unwrap(r: dict) -> dict:
        # Business API answers HTTP 200 with {"code": 0, "message": "OK", "data": {...}} on success.
        if r.get("code") not in (0, None):
            raise TikTokError(f"TikTok API error {r.get('code')}: {r.get('message')}")
        return r.get("data") or {}

    def _token_request(self, path: str, body: dict) -> dict:
        body = {"client_id": env_store.get("TIKTOK_APP_ID"), "client_secret": env_store.get("TIKTOK_APP_SECRET"), **body}
        return self._unwrap(self.http.post(f"{BASE}/{path}", json=body))

    def save_tokens(self, d: dict, now: datetime) -> None:
        values = {
            "TIKTOK_ACCESS_TOKEN": d["access_token"],
            "TIKTOK_ACCESS_EXPIRES_AT": (now + timedelta(seconds=int(d.get("expires_in", 86400)))).isoformat(timespec="seconds"),
        }
        if d.get("refresh_token"):
            values["TIKTOK_REFRESH_TOKEN"] = d["refresh_token"]
        if d.get("refresh_token_expires_in"):
            # Store what TikTok says: the refresh token's lifetime is NOT reset by refreshing.
            values["TIKTOK_REFRESH_EXPIRES_AT"] = (
                now + timedelta(seconds=int(d["refresh_token_expires_in"]))).isoformat(timespec="seconds")
        if d.get("open_id"):
            values["TIKTOK_BUSINESS_ID"] = d["open_id"]
        env_store.set_many(values)

    def exchange_code(self, code: str, redirect_uri: str, now: datetime | None = None) -> dict:
        d = self._token_request("tt_user/oauth2/token/", {
            "grant_type": "authorization_code", "auth_code": code, "redirect_uri": redirect_uri})
        self.save_tokens(d, now or utcnow())
        return d

    def ensure_token(self, now: datetime | None = None) -> tuple[str, str | None]:
        """Returns (access_token, warning). Refreshes when the 24h token has <1h left."""
        now = now or utcnow()
        warning = None
        rexp = parse_datetime(env_store.get("TIKTOK_REFRESH_EXPIRES_AT"))
        if rexp:
            if rexp <= now:
                raise TikTokError("TikTok refresh token expired (they last ~1 year); run `make auth-tiktok`")
            if rexp - now < timedelta(days=REFRESH_WARN_DAYS):
                warning = (f"TikTok login expires on {rexp.date()}; run `make auth-tiktok` before then")
        aexp = parse_datetime(env_store.get("TIKTOK_ACCESS_EXPIRES_AT"))
        token = env_store.get("TIKTOK_ACCESS_TOKEN")
        if token and aexp and aexp - now > timedelta(hours=1):
            return token, warning
        refresh = env_store.get("TIKTOK_REFRESH_TOKEN")
        if not refresh:
            raise TikTokError("TIKTOK_REFRESH_TOKEN missing; run `make auth-tiktok`")
        d = self._token_request("tt_user/oauth2/refresh_token/", {
            "grant_type": "refresh_token", "refresh_token": refresh})
        self.save_tokens(d, now)
        return d["access_token"], warning

    def videos(self, token: str, business_id: str) -> list[dict]:
        out, cursor = [], None
        while True:
            params = {"business_id": business_id, "fields": json.dumps(FIELDS), "max_count": 20}
            if cursor is not None:
                params["cursor"] = cursor
            d = self._unwrap(self.http.get(f"{BASE}/business/video/list/", params=params,
                                           headers={"Access-Token": token}))
            out += d.get("videos") or []
            if not d.get("has_more") or d.get("cursor") in (None, cursor):
                return out
            cursor = d["cursor"]


class TikTokSync(PlatformSync):
    name = "tiktok"

    def __init__(self, client: TikTokClient | None = None):
        self.client = client or TikTokClient()

    def is_configured(self) -> tuple[bool, str]:
        missing = [k for k in ("TIKTOK_APP_ID", "TIKTOK_APP_SECRET", "TIKTOK_REFRESH_TOKEN", "TIKTOK_BUSINESS_ID")
                   if not env_store.get(k)]
        if missing:
            return False, f"{', '.join(missing)} missing in .env; see SETUP.md (TikTok) and run `make auth-tiktok`"
        return True, ""

    def sync(self, session: Session, ctx: SyncContext) -> None:
        token, warning = self.client.ensure_token()
        if warning:
            ctx.notes.append("WARNING: " + warning)
        rate_is_percent = (env_store.get("TIKTOK_RATE_SCALE", "ratio") or "ratio").lower() == "percent"
        scale = 100.0 if rate_is_percent else 1.0
        known = {p.platform_video_id: p for p in session.query(Post).filter_by(platform="tiktok")}
        first_sync = not known

        for v in self.client.videos(token, env_store.get("TIKTOK_BUSINESS_ID")):
            vid = str(v["item_id"])
            if not ctx.claim("tiktok", vid, ctx.today):
                continue
            post = known.get(vid)
            if post is None:
                post = Post(platform="tiktok", platform_video_id=vid)
                session.add(post)
                known[vid] = post
            cap = v.get("caption")
            post.caption = cap
            post.title = (cap or "").split("\n")[0][:200] or None
            post.published_at = parse_datetime(v.get("create_time")) or post.published_at
            dur = to_float(v.get("video_duration"))
            if dur and post.duration_source != "manual":
                post.duration_s = dur
                post.duration_source = "api"
            session.flush()

            raw_rate = to_float(v.get("full_video_watched_rate"))
            upsert_snapshot(
                session, post, ctx.today,
                views_lifetime=to_int(v.get("video_views")),
                avg_view_duration_s=to_float(v.get("average_time_watched")),
                completion_rate=None if raw_rate is None else raw_rate / scale,
                extras={
                    "reach": to_float(v.get("reach")),
                    "total_time_watched_s": to_float(v.get("total_time_watched")),
                    "tiktok_completion_raw": raw_rate,
                },
                source="api",
            )
            ctx.written += 1
            self._store_curve(session, post, v.get("video_view_retention"), scale, ctx)
            if first_sync and ctx.written == 1:
                ctx.notes.append(f"check units: video {v.get('share_url') or vid} raw full_video_watched_rate="
                                 f"{raw_rate} (read as {pct_str(raw_rate, scale)})")
            if post.content_item is not None:
                resolve_linked_durations(post.content_item)
            session.commit()

    @staticmethod
    def _store_curve(session: Session, post: Post, points, scale: float, ctx: SyncContext) -> None:
        if not points or not post.duration_s:
            return
        session.query(RetentionCurve).filter_by(post_id=post.id, captured_on=ctx.today).delete()
        seen = set()
        for pt in points:
            sec, val = to_float(pt.get("second")), to_float(pt.get("percentage"))
            if sec is None:
                continue
            ratio = round(min(sec / post.duration_s, 1.0), 4)
            if ratio in seen:
                continue
            seen.add(ratio)
            session.add(RetentionCurve(post_id=post.id, captured_on=ctx.today, elapsed_ratio=ratio,
                                       audience_watch_ratio=None if val is None else val / scale,
                                       relative_performance=None))


def pct_str(raw, scale):
    return "—" if raw is None else f"{raw / scale * 100:.1f}%"


def authorize() -> None:
    """`make auth-tiktok`: open the app's authorization URL, catch (or paste) the auth_code,
    exchange it for tokens and store them in .env."""
    for k in ("TIKTOK_APP_ID", "TIKTOK_APP_SECRET", "TIKTOK_AUTH_URL", "TIKTOK_REDIRECT_URI"):
        if not env_store.get(k):
            raise SystemExit(f"Set {k} in .env first (see SETUP.md, TikTok)")
    auth_url = env_store.get("TIKTOK_AUTH_URL")
    redirect = env_store.get("TIKTOK_REDIRECT_URI")
    loopback = redirect.startswith((f"http://127.0.0.1:{REDIRECT_PORT}", f"http://localhost:{REDIRECT_PORT}"))
    if loopback:
        base, _, query = auth_url.partition("?")
        params = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
        from urllib.parse import unquote

        params = {k: unquote(v) for k, v in params.items()}
        res = catch_code(base, params, port=REDIRECT_PORT)
        code = res.get("auth_code") or res.get("code")
    else:
        import webbrowser
        from urllib.parse import parse_qs, urlparse

        print(f"\nOpening the TikTok authorization page. If it doesn't open, visit:\n\n  {auth_url}\n")
        webbrowser.open(auth_url)
        pasted = input("After approving, paste the full URL you were redirected to: ").strip()
        q = parse_qs(urlparse(pasted).query)
        code = (q.get("auth_code") or q.get("code") or [pasted])[0]
    if not code:
        raise SystemExit("No auth_code received")
    d = TikTokClient().exchange_code(code, redirect)
    scopes = d.get("scope", "")
    print("Saved TikTok tokens to .env")
    for need in ("video.list", "video.insights"):
        if need not in scopes:
            print(f"Warning: scope {need} not granted (got: {scopes}). Add it to the app and authorize again.")
