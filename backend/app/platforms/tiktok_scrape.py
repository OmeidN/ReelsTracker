"""TikTok without a developer app: read your own public profile's video list with yt-dlp.
Used when TIKTOK_API=scrape and TIKTOK_USERNAME is set.

Unofficial. It reads the same public data anyone sees on your profile, one profile listing per
sync, no login. TikTok changes its site often, so this can break until yt-dlp is updated
(`.venv/bin/pip install -U yt-dlp`). It gives views and length per public video only; no
average watch time. Snapshots are the same as the Display API's, so switching later keeps
the history.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Callable

from sqlalchemy.orm import Session

from .. import env_store
from ..models import Post
from ..services.linking import resolve_linked_durations
from ..services.snapshots import upsert_snapshot
from ..units import to_float, to_int
from .base import PlatformSync, SyncContext

log = logging.getLogger("reelstracker.tiktok_scrape")

MAX_VIDEOS = 500


class TikTokScrapeError(RuntimeError):
    pass


def fetch_profile(username: str, limit: int = MAX_VIDEOS, sec_uid: str | None = None) -> list[dict]:
    """List a public profile's videos with view counts, without downloading anything."""
    import yt_dlp

    opts = {"quiet": True, "no_warnings": True, "skip_download": True,
            "extract_flat": "in_playlist", "playlistend": limit, "sleep_interval_requests": 1}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            # yt-dlp sometimes can't find the profile's internal id ("secondary user ID") from the
            # page; TIKTOK_SEC_UID skips that step (see SETUP.md).
            url = f"tiktokuser:{sec_uid}" if sec_uid else f"https://www.tiktok.com/@{username}"
            info = ydl.extract_info(url, download=False)
    except Exception as e:  # yt-dlp raises its own DownloadError/ExtractorError
        raise TikTokScrapeError(
            f"Couldn't read @{username}'s TikTok profile ({e}). Check the username and that the account "
            "is public; if it still fails, update yt-dlp: .venv/bin/pip install -U yt-dlp") from e
    return list((info or {}).get("entries") or [])


class TikTokScrapeSync(PlatformSync):
    name = "tiktok"

    def __init__(self, fetch: Callable[..., list[dict]] | None = None):
        self.fetch = fetch or fetch_profile

    def is_configured(self) -> tuple[bool, str]:
        if not env_store.get("TIKTOK_USERNAME"):
            return False, "TIKTOK_USERNAME missing in .env; see SETUP.md (TikTok)"
        return True, ""

    def sync(self, session: Session, ctx: SyncContext) -> None:
        username = env_store.get("TIKTOK_USERNAME").lstrip("@").strip()
        sec_uid = (env_store.get("TIKTOK_SEC_UID") or "").strip() or None
        entries = self.fetch(username, sec_uid=sec_uid) if sec_uid else self.fetch(username)
        if not entries:
            ctx.notes.append(f"no videos found on @{username} (private account, or TikTok blocked the request)")
            return
        known = {p.platform_video_id: p for p in session.query(Post).filter_by(platform="tiktok")}
        missing_views = 0
        for v in entries:
            vid = str(v.get("id") or "")
            if not vid or not ctx.claim("tiktok", vid, ctx.today):
                continue
            views = to_int(v.get("view_count"))
            if views is None:
                missing_views += 1
                continue
            post = known.get(vid)
            if post is None:
                post = Post(platform="tiktok", platform_video_id=vid)
                session.add(post)
                known[vid] = post
            desc = v.get("description")
            post.caption = desc
            post.title = ((desc or "").split("\n")[0] or v.get("title") or "")[:200] or None
            ts = to_int(v.get("timestamp"))
            if ts:
                post.published_at = datetime.fromtimestamp(ts, tz=timezone.utc).replace(tzinfo=None)
            dur = to_float(v.get("duration"))
            if dur and post.duration_source != "manual":
                post.duration_s = dur
                post.duration_source = "api"
            session.flush()
            upsert_snapshot(session, post, ctx.today, views_lifetime=views, source="api")
            ctx.written += 1
            if post.content_item is not None:
                resolve_linked_durations(post.content_item)
            session.commit()
        if missing_views:
            ctx.notes.append(f"{missing_views} videos had no view count and were skipped")
        ctx.notes.append("unofficial profile read: views only")
