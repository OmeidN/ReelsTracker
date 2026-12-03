"""Instagram Reels via one of two Meta setups, picked by IG_LOGIN in .env:

* unified: Instagram API with Unified Login (graph.facebook.com). The only option for apps
  created after Meta's late-2026 change. Token: Business Integration System User access token
  from "API setup with Unified login > Generate token"; its expiry is set in the login
  configuration (pick "Never"). Permissions instagram_basic + instagram_manage_insights.
* instagram: Instagram API with Instagram Login (graph.instagram.com), for older apps.
  60-day user token, refreshed by the sync.

Per Reel (lifetime totals): views, ig_reels_avg_watch_time, reels_skip_rate,
ig_reels_video_view_total_time. plays/impressions/video_views are not used.
The API returns no video length; it comes from the linked YouTube/TikTok post or manual entry.

Meta's docs don't state the unit of ig_reels_avg_watch_time or the scale of reels_skip_rate.
Defaults (overridable in .env): watch time in milliseconds, skip rate in percent. The raw
values are stored too, and the first sync prints them so they can be checked against the app.
"""
from __future__ import annotations

import logging
import os
from datetime import timedelta

import httpx
from sqlalchemy.orm import Session

from .. import env_store
from ..models import Post
from ..services.linking import resolve_linked_durations
from ..services.snapshots import upsert_snapshot
from ..units import parse_datetime, to_float, to_int, utcnow
from .base import PlatformSync, SyncContext
from .http import ApiError, Http

log = logging.getLogger("reelstracker.instagram")

API_VERSION = os.getenv("IG_API_VERSION", "v26.0")
HOSTS = {"instagram": "https://graph.instagram.com", "unified": "https://graph.facebook.com"}
REFRESH_URL = "https://graph.instagram.com/refresh_access_token"
METRICS = ["views", "ig_reels_avg_watch_time", "reels_skip_rate", "ig_reels_video_view_total_time"]
# media_product_type is documented as Facebook-Login-only, so Unified Login doesn't ask for it.
MEDIA_FIELDS = {"instagram": "id,caption,media_type,media_product_type,permalink,timestamp",
                "unified": "id,caption,media_type,permalink,timestamp"}
# Meta error codes meaning "slow down": app/user/BUC rate limits.
RATE_LIMIT_CODES = {4, 17, 32, 613, 80002}


class InstagramClient:
    def __init__(self, transport: httpx.BaseTransport | None = None, sleep=None):
        # Instagram's limit is ~200 calls/hour per account; stay well under it.
        self.http = Http(transport=transport, min_interval=0.5, **({"sleep": sleep} if sleep else {}))

    @staticmethod
    def login() -> str:
        mode = (env_store.get("IG_LOGIN", "instagram") or "instagram").lower()
        if mode not in HOSTS:
            raise RuntimeError(f"IG_LOGIN must be 'unified' or 'instagram', not {mode!r}")
        return mode

    @staticmethod
    def token() -> str:
        t = env_store.get("IG_ACCESS_TOKEN")
        if not t:
            raise RuntimeError("IG_ACCESS_TOKEN missing; run `make auth-instagram`")
        return t

    def get(self, path: str, params: dict | None = None) -> dict:
        return self.http.get(f"{HOSTS[self.login()]}/{API_VERSION}/{path}", params={**(params or {}), "access_token": self.token()})

    def me(self) -> dict:
        return self.get("me", {"fields": "user_id,username,account_type"})

    def assigned_accounts(self) -> list[dict]:
        """Unified Login: /me is the system user, so list the Instagram accounts it can read."""
        return self.get("me/assigned_instagram_accounts", {"fields": "id,username"}).get("data", [])

    def maybe_refresh(self, now=None) -> bool:
        """Refresh the 60-day token once it's >24h old (Meta's minimum), so it keeps rolling.
        Returns True if refreshed."""
        now = now or utcnow()
        if self.login() == "unified":
            # System-user tokens aren't refreshed this way; their expiry comes from the
            # login configuration ("Never" recommended in SETUP.md).
            exp = parse_datetime(env_store.get("IG_TOKEN_EXPIRES_AT"))
            if exp and exp < now:
                raise RuntimeError("Instagram token expired; generate a new one and run `make auth-instagram`")
            return False
        last = parse_datetime(env_store.get("IG_TOKEN_REFRESHED_AT"))
        if last and now - last < timedelta(hours=24):
            return False
        exp = parse_datetime(env_store.get("IG_TOKEN_EXPIRES_AT"))
        if exp and exp < now:
            raise RuntimeError("Instagram token expired (not refreshed within 60 days); run `make auth-instagram`")
        try:
            r = self.http.get(REFRESH_URL, params={"grant_type": "ig_refresh_token", "access_token": self.token()})
        except ApiError as e:
            if last is None and e.status == 400:
                # Brand-new token (< 24h old) can't be refreshed yet; try again next sync.
                return False
            raise
        env_store.set_many({
            "IG_ACCESS_TOKEN": r["access_token"],
            "IG_TOKEN_REFRESHED_AT": now.isoformat(timespec="seconds"),
            "IG_TOKEN_EXPIRES_AT": (now + timedelta(seconds=int(r.get("expires_in", 5184000)))).isoformat(timespec="seconds"),
        })
        return True

    def media(self, user_id: str) -> list[dict]:
        out, params = [], {"fields": MEDIA_FIELDS[self.login()], "limit": 50}
        path = f"{user_id}/media"
        while True:
            r = self.get(path, params)
            out += r.get("data", [])
            after = (r.get("paging") or {}).get("cursors", {}).get("after")
            if not r.get("paging", {}).get("next") or not after:
                return out
            params = {**params, "after": after}

    def insights(self, media_id: str) -> tuple[dict[str, float | None], list[str]]:
        """Returns ({metric: value}, [metrics the API rejected for this media])."""
        try:
            return _parse_insights(self.get(f"{media_id}/insights", {"metric": ",".join(METRICS)})), []
        except ApiError as e:
            if e.status != 400 or _is_rate_limit(e):
                raise
        # One metric isn't supported for this media (e.g. older Reels): ask one at a time.
        vals, rejected = {}, []
        for m in METRICS:
            try:
                vals.update(_parse_insights(self.get(f"{media_id}/insights", {"metric": m})))
            except ApiError as e:
                if e.status != 400 or _is_rate_limit(e):
                    raise
                rejected.append(m)
        return vals, rejected


def _parse_insights(r: dict) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for item in r.get("data", []):
        v = None
        if item.get("values"):
            v = item["values"][0].get("value")
        elif isinstance(item.get("total_value"), dict):
            v = item["total_value"].get("value")
        out[item["name"]] = to_float(v) if not isinstance(v, dict) else None
    return out


def _is_rate_limit(e: ApiError) -> bool:
    import json

    try:
        code = json.loads(e.body).get("error", {}).get("code")
    except ValueError:
        return False
    return code in RATE_LIMIT_CODES


def is_reel(m: dict) -> bool:
    # media_product_type is documented as Facebook-Login-only; when it's missing, every
    # video posted since 2022 is a Reel, so fall back to media_type == VIDEO.
    if m.get("media_product_type"):
        return m["media_product_type"] == "REELS"
    return m.get("media_type") == "VIDEO"


class InstagramSync(PlatformSync):
    name = "instagram"

    def __init__(self, client: InstagramClient | None = None):
        self.client = client or InstagramClient()

    def is_configured(self) -> tuple[bool, str]:
        missing = [k for k in ("IG_ACCESS_TOKEN", "IG_USER_ID") if not env_store.get(k)]
        if missing:
            return False, f"{', '.join(missing)} missing in .env; see SETUP.md (Instagram) and run `make auth-instagram`"
        return True, ""

    def sync(self, session: Session, ctx: SyncContext) -> None:
        c = self.client
        if c.maybe_refresh():
            ctx.notes.append("token refreshed")
        watch_unit = (env_store.get("IG_AVG_WATCH_TIME_UNIT", "ms") or "ms").lower()
        skip_scale = (env_store.get("IG_SKIP_RATE_SCALE", "percent") or "percent").lower()
        max_age = int(env_store.get("IG_MAX_AGE_DAYS", "730") or 730)
        known = {p.platform_video_id: p for p in session.query(Post).filter_by(platform="instagram")}
        first_sync = not known
        reels = [m for m in c.media(env_store.get("IG_USER_ID")) if is_reel(m)]

        for m in reels:
            published = parse_datetime(m.get("timestamp"))
            if published and (ctx.today - published.date()).days > max_age:
                continue  # Meta keeps media insights for 2 years
            mid = str(m["id"])
            if not ctx.claim("instagram", mid, ctx.today):
                continue
            try:
                vals, rejected = c.insights(mid)
            except ApiError as e:
                if _is_rate_limit(e):
                    ctx.notes.append("Instagram rate limit reached; remaining Reels next sync")
                    break
                raise
            post = known.get(mid)
            if post is None:
                post = Post(platform="instagram", platform_video_id=mid)
                session.add(post)
                known[mid] = post
            post.caption = m.get("caption")
            post.title = (m.get("caption") or "").split("\n")[0][:200] or None
            post.published_at = published
            session.flush()

            raw_watch = vals.get("ig_reels_avg_watch_time")
            raw_skip = vals.get("reels_skip_rate")
            avg_watch = None if raw_watch is None else raw_watch / (1000.0 if watch_unit == "ms" else 1.0)
            skip = None if raw_skip is None else raw_skip / (100.0 if skip_scale == "percent" else 1.0)
            total = vals.get("ig_reels_video_view_total_time")
            upsert_snapshot(
                session, post, ctx.today,
                views_lifetime=to_int(vals.get("views")),
                avg_view_duration_s=avg_watch,
                skip_rate=skip,
                extras={
                    "total_view_time_s": None if total is None else total / (1000.0 if watch_unit == "ms" else 1.0),
                    "ig_avg_watch_time_raw": raw_watch,
                    "ig_skip_rate_raw": raw_skip,
                },
                source="api",
            )
            ctx.written += 1
            if rejected:
                ctx.notes.append(f"{mid}: API rejected {', '.join(rejected)}")
            if first_sync and ctx.written == 1:
                ctx.notes.append(
                    f"check units: Reel {m.get('permalink') or mid} raw avg watch time={raw_watch} "
                    f"(read as {avg_watch:.2f}s), raw skip rate={raw_skip} (read as {skip})"
                    if avg_watch is not None else f"Reel {mid}: no avg watch time returned yet"
                )
            if post.content_item is not None:
                resolve_linked_durations(post.content_item)
            session.commit()


def authorize() -> None:
    """`make auth-instagram`: store a token generated in the Meta App Dashboard and check it."""
    import getpass

    ans = input("Which page in the Meta App Dashboard gave you the token?\n"
                "  [u] API setup with Unified login (new apps)\n"
                "  [i] API setup with Instagram login (older apps)\n"
                "Choose u or i [u]: ").strip().lower() or "u"
    mode = "instagram" if ans.startswith("i") else "unified"
    print("Paste the access token (see SETUP.md). It isn't shown on screen.")
    tok = getpass.getpass("Token: ").strip()
    if not tok:
        raise SystemExit("No token entered")
    env_store.set_many({"IG_LOGIN": mode, "IG_ACCESS_TOKEN": tok})
    c = InstagramClient()
    now = utcnow()
    if mode == "unified":
        accounts = c.assigned_accounts()
        if not accounts:
            raise SystemExit("This token can't see any Instagram account. Add your account under "
                             "'Generate access tokens > Add account', accept the tester invite, and generate the token again.")
        acct = accounts[0]
        if len(accounts) > 1:
            for n, a in enumerate(accounts, 1):
                print(f"  {n}. @{a.get('username')}")
            pick = input(f"Which account? [1-{len(accounts)}]: ").strip() or "1"
            acct = accounts[int(pick) - 1]
        exp_days = input("Token expiry shown in the configuration, in days (leave empty for Never): ").strip()
        env_store.set_many({
            "IG_USER_ID": str(acct["id"]),
            "IG_TOKEN_EXPIRES_AT": (now + timedelta(days=int(exp_days))).isoformat(timespec="seconds") if exp_days else "",
            "IG_TOKEN_REFRESHED_AT": "",
        })
        print(f"Connected @{acct.get('username')} (Unified Login). Saved IG_ACCESS_TOKEN and IG_USER_ID to .env")
        return
    me = c.me()
    info = (me.get("data") or [me])[0]
    env_store.set_many({
        "IG_USER_ID": str(info["user_id"]),
        # Dashboard tokens are long-lived (60 days); the sync refreshes them daily once >24h old.
        "IG_TOKEN_EXPIRES_AT": (now + timedelta(days=60)).isoformat(timespec="seconds"),
        "IG_TOKEN_REFRESHED_AT": "",
    })
    print(f"Connected @{info.get('username')} ({info.get('account_type')}). Saved IG_ACCESS_TOKEN and IG_USER_ID to .env")
    if info.get("account_type") not in ("BUSINESS", "MEDIA_CREATOR", "Business", "Media_Creator"):
        print("Warning: this doesn't look like a Business or Creator account; insights need a professional account.")
