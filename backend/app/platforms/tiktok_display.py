"""TikTok via the TikTok for Developers Display API (open.tiktokapis.com/v2), with Login Kit for
Desktop. Used when TIKTOK_API=display (the default).

No business verification needed, but the Display API only exposes public counts per video:
view_count, duration, like/comment/share counts. It has NO average watch time, completion
rate or retention curve, so those stay empty for TikTok (no stand-ins). For those numbers use
the TikTok API for Business (TIKTOK_API=business, see tiktok.py) or the CSV importer.

Tokens (per TikTok's token docs): access token 2 hours, refresh token 180 days. Each refresh
returns a new refresh token and the old one stops working, so the newest one is always saved;
as long as you sync at least every few months the login keeps rolling.
"""
from __future__ import annotations

import hashlib
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy.orm import Session

from .. import env_store
from ..models import Post
from ..services.linking import resolve_linked_durations
from ..services.snapshots import upsert_snapshot
from ..units import parse_datetime, to_float, to_int, utcnow
from .base import PlatformSync, SyncContext
from .http import ApiError, Http
from .oauth_local import catch_code

log = logging.getLogger("reelstracker.tiktok_display")

AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
API = os.getenv("TIKTOK_DISPLAY_API_BASE", "https://open.tiktokapis.com/v2")
SCOPES = "user.info.basic,video.list"
FIELDS = "id,title,video_description,duration,create_time,share_url,view_count"
REDIRECT_PORT = 8766
DEFAULT_REDIRECT = f"http://127.0.0.1:{REDIRECT_PORT}/callback/"
REFRESH_WARN_DAYS = 30


class TikTokDisplayError(RuntimeError):
    pass


def pkce_hex() -> tuple[str, str]:
    """TikTok's desktop Login Kit wants hex(SHA256(verifier)), not RFC 7636 base64url."""
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"
    verifier = "".join(secrets.choice(alphabet) for _ in range(64))
    return verifier, hashlib.sha256(verifier.encode()).hexdigest()


def _token_fields(r: dict) -> dict:
    # The reference docs show fields at the top level; one example wraps them in "data".
    d = r.get("data") if isinstance(r.get("data"), dict) and "access_token" in r["data"] else r
    if "access_token" not in d:
        raise TikTokDisplayError(f"TikTok token error: {r.get('error_description') or r.get('error') or r}")
    return d


class TikTokDisplayClient:
    def __init__(self, transport: httpx.BaseTransport | None = None, sleep=None):
        self.http = Http(transport=transport, min_interval=0.3, **({"sleep": sleep} if sleep else {}))

    def _token_request(self, form: dict) -> dict:
        form = {"client_key": env_store.get("TIKTOK_CLIENT_KEY"),
                "client_secret": env_store.get("TIKTOK_CLIENT_SECRET"), **form}
        try:
            r = self.http.post(f"{API}/oauth/token/", data=form,
                               headers={"Content-Type": "application/x-www-form-urlencoded"})
        except ApiError as e:
            raise TikTokDisplayError(f"TikTok token request failed: {e}") from e
        return _token_fields(r)

    @staticmethod
    def save_tokens(d: dict, now: datetime) -> None:
        values = {
            "TIKTOK_ACCESS_TOKEN": d["access_token"],
            "TIKTOK_ACCESS_EXPIRES_AT": (now + timedelta(seconds=int(d.get("expires_in", 7200)))).isoformat(timespec="seconds"),
        }
        if d.get("refresh_token"):
            values["TIKTOK_REFRESH_TOKEN"] = d["refresh_token"]
        if d.get("refresh_expires_in"):
            values["TIKTOK_REFRESH_EXPIRES_AT"] = (
                now + timedelta(seconds=int(d["refresh_expires_in"]))).isoformat(timespec="seconds")
        if d.get("open_id"):
            values["TIKTOK_OPEN_ID"] = d["open_id"]
        env_store.set_many(values)

    def exchange_code(self, code: str, redirect_uri: str, verifier: str, now: datetime | None = None) -> dict:
        d = self._token_request({"code": code, "grant_type": "authorization_code",
                                 "redirect_uri": redirect_uri, "code_verifier": verifier})
        self.save_tokens(d, now or utcnow())
        return d

    def ensure_token(self, now: datetime | None = None) -> tuple[str, str | None]:
        """Returns (access_token, warning). Refreshes when the 2h token has <10 min left."""
        now = now or utcnow()
        warning = None
        rexp = parse_datetime(env_store.get("TIKTOK_REFRESH_EXPIRES_AT"))
        if rexp and rexp <= now:
            raise TikTokDisplayError("TikTok login expired; run `make auth-tiktok`")
        token = env_store.get("TIKTOK_ACCESS_TOKEN")
        aexp = parse_datetime(env_store.get("TIKTOK_ACCESS_EXPIRES_AT"))
        if not (token and aexp and aexp - now > timedelta(minutes=10)):
            refresh = env_store.get("TIKTOK_REFRESH_TOKEN")
            if not refresh:
                raise TikTokDisplayError("TIKTOK_REFRESH_TOKEN missing; run `make auth-tiktok`")
            d = self._token_request({"grant_type": "refresh_token", "refresh_token": refresh})
            self.save_tokens(d, now)
            token = d["access_token"]
            rexp = parse_datetime(env_store.get("TIKTOK_REFRESH_EXPIRES_AT"))
        if rexp and rexp - now < timedelta(days=REFRESH_WARN_DAYS):
            warning = f"TikTok login expires on {rexp.date()}; run `make auth-tiktok` before then"
        return token, warning

    def videos(self, token: str) -> list[dict]:
        out, cursor = [], None
        while True:
            body: dict = {"max_count": 20}
            if cursor is not None:
                body["cursor"] = cursor
            r = self.http.post(f"{API}/video/list/", params={"fields": FIELDS}, json=body,
                               headers={"Authorization": f"Bearer {token}"})
            err = r.get("error") or {}
            if err.get("code") not in (None, "ok"):
                raise TikTokDisplayError(f"TikTok API error {err.get('code')}: {err.get('message')}")
            d = r.get("data") or {}
            out += d.get("videos") or []
            if not d.get("has_more") or d.get("cursor") in (None, cursor):
                return out
            cursor = d["cursor"]


class TikTokDisplaySync(PlatformSync):
    name = "tiktok"

    def __init__(self, client: TikTokDisplayClient | None = None):
        self.client = client or TikTokDisplayClient()

    def is_configured(self) -> tuple[bool, str]:
        missing = [k for k in ("TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET", "TIKTOK_REFRESH_TOKEN")
                   if not env_store.get(k)]
        if missing:
            return False, f"{', '.join(missing)} missing in .env; see SETUP.md (TikTok) and run `make auth-tiktok`"
        return True, ""

    def sync(self, session: Session, ctx: SyncContext) -> None:
        token, warning = self.client.ensure_token()
        if warning:
            ctx.notes.append("WARNING: " + warning)
        known = {p.platform_video_id: p for p in session.query(Post).filter_by(platform="tiktok")}
        for v in self.client.videos(token):
            vid = str(v["id"])
            if not ctx.claim("tiktok", vid, ctx.today):
                continue
            post = known.get(vid)
            if post is None:
                post = Post(platform="tiktok", platform_video_id=vid)
                session.add(post)
                known[vid] = post
            desc = v.get("video_description")
            post.caption = desc
            post.title = (v.get("title") or (desc or "").split("\n")[0])[:200] or None
            ts = to_int(v.get("create_time"))
            if ts:
                post.published_at = datetime.fromtimestamp(ts, tz=timezone.utc).replace(tzinfo=None)
            dur = to_float(v.get("duration"))
            if dur and post.duration_source != "manual":
                post.duration_s = dur
                post.duration_source = "api"
            session.flush()
            # Display API: lifetime views only. Watch time / completion aren't available.
            upsert_snapshot(session, post, ctx.today, views_lifetime=to_int(v.get("view_count")), source="api")
            ctx.written += 1
            if post.content_item is not None:
                resolve_linked_durations(post.content_item)
            session.commit()
        if ctx.written:
            ctx.notes.append("Display API: views only (no avg watch time from this API)")


def authorize() -> None:
    """`make auth-tiktok` (Display API): desktop Login Kit with PKCE on a local port."""
    for k in ("TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET"):
        if not env_store.get(k):
            raise SystemExit(f"Set {k} in .env first (see SETUP.md, TikTok)")
    redirect = env_store.get("TIKTOK_DISPLAY_REDIRECT_URI") or DEFAULT_REDIRECT
    path = "/" + redirect.split("/", 3)[3] if redirect.count("/") >= 3 else "/"
    verifier, challenge = pkce_hex()
    res = catch_code(AUTH_URL, {
        "client_key": env_store.get("TIKTOK_CLIENT_KEY"), "scope": SCOPES, "response_type": "code",
        "redirect_uri": redirect, "code_challenge": challenge, "code_challenge_method": "S256",
    }, port=REDIRECT_PORT, path=path)
    d = TikTokDisplayClient().exchange_code(res["code"], redirect, verifier)
    print("Saved TikTok tokens to .env")
    if "video.list" not in (d.get("scope") or ""):
        print(f"Warning: video.list wasn't granted (got: {d.get('scope')}). Add it to the app and authorize again.")
