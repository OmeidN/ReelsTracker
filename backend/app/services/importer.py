"""CSV/XLSX importer for any platform (backfills, TikTok Studio exports, or a platform
whose API isn't set up yet).

One row = one video on one day. Headers are matched case-insensitively against the
aliases below. Units:
* durations are seconds unless the header contains "ms" (e.g. `avg_watch_time_ms`);
  "mm:ss" strings are accepted.
* rates are 0-1 unless the header contains "%", "percent" or "percentage", or the
  value itself ends with "%". The scale is never guessed from the number, because
  % watched can legitimately go above 100%.
* `views` is a lifetime total (what platform exports show). Use `views_daily` for
  per-day numbers.
Rows written here are marked source="import" and never overwrite API rows.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import pandas as pd
from sqlalchemy.orm import Session

from .. import config
from ..models import ContentItem, Post, SyncRun
from ..units import parse_date, parse_datetime, parse_duration, parse_rate, to_float, to_int, utcnow
from .linking import link_post, resolve_linked_durations
from .snapshots import recompute_post, upsert_snapshot

ALIASES: dict[str, list[str]] = {
    "platform": ["platform", "network", "channel_type"],
    "video_id": ["platform_video_id", "video_id", "item_id", "media_id", "post_id", "id", "video", "content_id"],
    "captured_on": ["captured_on", "date", "snapshot_date", "day", "as_of"],
    "title": ["title", "video_title", "name"],
    "caption": ["caption", "description", "video_description"],
    "published_at": ["published_at", "publish_time", "video_publish_time", "create_time", "posted_at",
                     "date_posted", "post_time", "published"],
    "duration": ["duration", "duration_s", "video_duration", "length", "video_length", "duration_ms"],
    "views": ["views", "views_lifetime", "video_views", "total_views", "total_play", "plays_total"],
    "views_daily": ["views_daily", "daily_views", "views_per_day"],
    "avg_view_duration": ["avg_view_duration", "avg_view_duration_s", "average_view_duration",
                          "average_time_watched", "avg_watch_time", "average_watch_time",
                          "ig_reels_avg_watch_time", "avg_watch_time_ms", "average_view_duration_ms"],
    "avg_pct_watched": ["avg_pct_watched", "average_view_percentage", "averageviewpercentage",
                        "average_percentage_viewed", "avg_percent_watched", "pct_watched"],
    "completion_rate": ["completion_rate", "full_video_watched_rate", "watched_full_video",
                        "finish_rate", "completion"],
    "skip_rate": ["skip_rate", "reels_skip_rate"],
    "engaged_views": ["engaged_views", "engagedviews"],
    "reach": ["reach"],
    "total_time_watched": ["total_time_watched", "total_time_watched_s", "total_play_time"],
    "content_item": ["content_item", "content_item_name", "content"],
}

PLATFORM_ALIASES = {
    "youtube": "youtube", "yt": "youtube", "youtube shorts": "youtube", "shorts": "youtube",
    "tiktok": "tiktok", "tt": "tiktok", "tik tok": "tiktok",
    "instagram": "instagram", "ig": "instagram", "reels": "instagram", "instagram reels": "instagram",
}


def _norm_header(h: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(h).strip().lower()).strip("_")


@dataclass
class ColumnInfo:
    name: str
    is_percent: bool
    is_ms: bool


def map_columns(headers: list[str]) -> dict[str, ColumnInfo]:
    mapped: dict[str, ColumnInfo] = {}
    for raw in headers:
        raw_s = str(raw)
        n = _norm_header(raw_s)
        low = raw_s.lower()
        is_percent = "%" in raw_s or "percent" in low
        is_ms = bool(re.search(r"(^|[^a-z])ms([^a-z]|$)", low)) or "millisecond" in low
        n_stripped = re.sub(r"_(ms|s|seconds|percent|percentage|pct)$", "", n)
        for field_name, aliases in ALIASES.items():
            if field_name in mapped:
                continue
            if n in aliases or n_stripped in aliases:
                mapped[field_name] = ColumnInfo(raw_s, is_percent, is_ms)
                break
    return mapped


@dataclass
class ImportResult:
    rows: int = 0
    created_posts: int = 0
    created: int = 0
    updated: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    unmapped_columns: list[str] = field(default_factory=list)


def read_table(data: bytes | str | Path, filename: str | None = None) -> pd.DataFrame:
    if isinstance(data, (str, Path)):
        filename = filename or str(data)
        data = Path(data).read_bytes()
    name = (filename or "").lower()
    if name.endswith((".xlsx", ".xlsm", ".xls")):
        return pd.read_excel(io.BytesIO(data), dtype=object)
    text = data.decode("utf-8-sig", errors="replace")
    sep = "\t" if name.endswith(".tsv") or text.split("\n", 1)[0].count("\t") > text.split("\n", 1)[0].count(",") else ","
    return pd.read_csv(io.StringIO(text), dtype=str, sep=sep, keep_default_na=False)


def _get(row, cols: dict[str, ColumnInfo], key: str):
    c = cols.get(key)
    return None if c is None else row[c.name]


def import_table(
    session: Session,
    df: pd.DataFrame,
    *,
    platform: str | None = None,
    default_date: date | None = None,
    filename: str = "upload",
) -> ImportResult:
    res = ImportResult()
    cols = map_columns(list(df.columns))
    used = {c.name for c in cols.values()}
    res.unmapped_columns = [str(c) for c in df.columns if str(c) not in used]

    if "video_id" not in cols:
        res.errors.append("No video id column found (expected one of: " + ", ".join(ALIASES["video_id"]) + ")")
        return res
    if "platform" not in cols and not platform:
        res.errors.append("No platform column; choose the platform for this file")
        return res

    default_date = default_date or date.today()
    touched: dict[int, Post] = {}
    platforms_seen: set[str] = set()

    for i, row in df.iterrows():
        line = int(i) + 2  # header is line 1
        res.rows += 1
        try:
            plat_raw = _get(row, cols, "platform") or platform
            plat = PLATFORM_ALIASES.get(str(plat_raw).strip().lower())
            if plat not in config.PLATFORMS:
                raise ValueError(f"unknown platform {plat_raw!r}")
            vid = str(_get(row, cols, "video_id") or "").strip()
            if not vid or vid.lower() == "nan":
                raise ValueError("empty video id")
            if vid.endswith(".0") and vid[:-2].isdigit():  # Excel turned an id into a float
                vid = vid[:-2]

            captured_on = parse_date(_get(row, cols, "captured_on")) or default_date

            post = session.query(Post).filter_by(platform=plat, platform_video_id=vid).one_or_none()
            if post is None:
                post = Post(platform=plat, platform_video_id=vid)
                session.add(post)
                res.created_posts += 1
            title = _get(row, cols, "title")
            if title and not post.title:
                post.title = str(title).strip()
            caption = _get(row, cols, "caption")
            if caption and not post.caption:
                post.caption = str(caption).strip()
            pub = parse_datetime(_get(row, cols, "published_at"))
            if pub and not post.published_at:
                post.published_at = pub
            dur_col = cols.get("duration")
            dur = parse_duration(_get(row, cols, "duration"), unit="ms" if dur_col and dur_col.is_ms else "s")
            if dur and (not post.duration_s or post.duration_source in (None, "linked")):
                post.duration_s = dur
                post.duration_source = "import"
            session.flush()

            item_name = _get(row, cols, "content_item")
            if item_name and str(item_name).strip() and post.content_item_id is None:
                name = str(item_name).strip()
                item = session.query(ContentItem).filter_by(name=name).one_or_none()
                if item is None:
                    item = ContentItem(name=name)
                    session.add(item)
                    session.flush()
                link_post(session, post, item)

            avd_col = cols.get("avg_view_duration")
            avd = parse_duration(_get(row, cols, "avg_view_duration"), unit="ms" if avd_col and avd_col.is_ms else "s")

            def rate(key: str) -> float | None:
                c = cols.get(key)
                return None if c is None else parse_rate(row[c.name], is_percent=c.is_percent)

            pct = rate("avg_pct_watched")
            ttw_col = cols.get("total_time_watched")
            extras = {
                "engaged_views": to_float(_get(row, cols, "engaged_views")),
                "reach": to_float(_get(row, cols, "reach")),
                "total_time_watched_s": parse_duration(
                    _get(row, cols, "total_time_watched"), unit="ms" if ttw_col and ttw_col.is_ms else "s"
                ),
            }
            extras = {k: v for k, v in extras.items() if v is not None}

            r = upsert_snapshot(
                session,
                post,
                captured_on,
                views_lifetime=to_int(_get(row, cols, "views")),
                views_daily=to_int(_get(row, cols, "views_daily")),
                avg_view_duration_s=avd,
                avg_pct_watched_reported=pct,
                completion_rate=rate("completion_rate"),
                skip_rate=rate("skip_rate"),
                extras=extras or None,
                source="import",
                import_file=filename,
                recompute=False,
            )
            setattr(res, r.status, getattr(res, r.status) + 1)
            touched[post.id] = post
            platforms_seen.add(plat)
        except Exception as e:  # noqa: BLE001 - report per row and keep going
            res.errors.append(f"line {line}: {e}")

    for post in touched.values():
        recompute_post(post)
        if post.content_item is not None:
            resolve_linked_durations(post.content_item)

    now = utcnow()
    for plat in platforms_seen:
        session.add(SyncRun(platform=plat, kind="import", started_at=now, finished_at=now, status="ok",
                            detail=f"{filename}: {res.created} new, {res.updated} updated, {res.skipped} skipped"))
    session.commit()
    return res


def import_file(session: Session, path: str | Path, **kw) -> ImportResult:
    path = Path(path)
    return import_table(session, read_table(path), filename=path.name, **kw)
