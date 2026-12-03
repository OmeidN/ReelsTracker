from __future__ import annotations

from datetime import date, timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import config
from ..db import get_session
from ..models import ContentItem, Post, RetentionCurve, Snapshot, SyncRun
from ..services.importer import import_table, read_table
from ..services.linking import link_post, set_manual_duration, suggest_links
from ..services.snapshots import daily_views, latest_value, views_between

router = APIRouter(prefix="/api")

RANGES = {"7d": 7, "28d": 28, "90d": 90, "all": None}
RETENTION_FIELDS = ("avg_pct_watched", "avg_view_duration_s", "completion_rate", "skip_rate")


def _range_start(rng: str, today: date) -> date | None:
    if rng not in RANGES:
        raise HTTPException(400, f"range must be one of {list(RANGES)}")
    days = RANGES[rng]
    return None if days is None else today - timedelta(days=days - 1)


# ---------- serializers ----------

def post_brief(p: Post) -> dict:
    return {
        "id": p.id,
        "platform": p.platform,
        "platform_video_id": p.platform_video_id,
        "content_item_id": p.content_item_id,
        "title": p.title,
        "caption": p.caption,
        "published_at": p.published_at.isoformat() if p.published_at else None,
        "duration_s": p.duration_s,
        "duration_source": p.duration_source,
    }


def post_latest(p: Post) -> dict:
    """Latest value of each metric, with where it came from (for the UI markers)."""
    out = post_brief(p)
    views, vsnap = latest_value(p, "views_lifetime")
    out["views"] = views
    out["views_flags"] = _flags(vsnap)
    for f in RETENTION_FIELDS:
        v, snap = latest_value(p, f)
        out[f] = v
        out[f + "_flags"] = _flags(snap)
    last = max((s.captured_on for s in p.snapshots), default=None)
    out["captured_on"] = last.isoformat() if last else None
    out["snapshot_count"] = len(p.snapshots)
    return out


def _flags(snap: Snapshot | None) -> dict | None:
    if snap is None:
        return None
    return {
        "source": snap.source,
        "import_file": snap.import_file,
        "is_baseline": snap.is_baseline,
        "captured_on": snap.captured_on.isoformat(),
    }


def snapshot_row(s: Snapshot) -> dict:
    return {
        "captured_on": s.captured_on.isoformat(),
        "views_lifetime": s.views_lifetime,
        "views_delta": s.views_delta,
        "delta_source": s.delta_source,
        "gap_days": s.gap_days,
        "is_baseline": s.is_baseline,
        "avg_view_duration_s": s.avg_view_duration_s,
        "avg_pct_watched": s.avg_pct_watched,
        "completion_rate": s.completion_rate,
        "skip_rate": s.skip_rate,
        "source": s.source,
        "import_file": s.import_file,
        "extras": {e.metric_key: e.value for e in s.extras},
    }


# ---------- status / overview ----------

def _status(session: Session) -> dict:
    out = {}
    for plat in config.PLATFORMS:
        api = (
            session.query(SyncRun).filter_by(platform=plat, kind="api")
            .order_by(SyncRun.started_at.desc()).first()
        )
        api_ok = (
            session.query(func.max(SyncRun.finished_at)).filter_by(platform=plat, kind="api", status="ok").scalar()
        )
        imp = session.query(func.max(SyncRun.finished_at)).filter_by(platform=plat, kind="import").scalar()
        out[plat] = {
            "last_synced": api_ok.isoformat() if api_ok else None,
            "last_run_status": api.status if api else None,
            "last_run_detail": api.detail if api else None,
            "last_import": imp.isoformat() if imp else None,
        }
    return out


@router.get("/status")
def status(session: Session = Depends(get_session)):
    seeded = session.query(SyncRun).filter(SyncRun.detail == "seed data").count() > 0
    return {"platforms": _status(session), "seed_data": seeded}


@router.get("/overview")
def overview(range: str = Query("28d"), session: Session = Depends(get_session)):  # noqa: A002
    today = date.today()
    start = _range_start(range, today)
    posts = session.query(Post).all()
    result = {}
    for plat in config.PLATFORMS:
        pp = [p for p in posts if p.platform == plat]
        pcts, durs = [], []
        views = 0.0
        has_import = has_baseline_only = False
        for p in pp:
            snaps = [s for s in p.snapshots if start is None or s.captured_on >= start]
            if not snaps:
                continue
            latest_pct = next((s for s in sorted(snaps, key=lambda s: s.captured_on, reverse=True)
                               if s.avg_pct_watched is not None), None)
            latest_dur = next((s for s in sorted(snaps, key=lambda s: s.captured_on, reverse=True)
                               if s.avg_view_duration_s is not None), None)
            if latest_pct:
                pcts.append(latest_pct.avg_pct_watched)
            if latest_dur:
                durs.append(latest_dur.avg_view_duration_s)
            if start is None:
                lv, _ = latest_value(p, "views_lifetime")
                views += lv or 0
            else:
                views += views_between(p, start, today)
                if all(s.is_baseline for s in snaps if s.views_lifetime is not None) and any(
                        s.views_lifetime is not None for s in snaps):
                    has_baseline_only = True
            has_import = has_import or any(s.source == "import" for s in snaps)
        result[plat] = {
            "videos": len([p for p in pp if any(start is None or s.captured_on >= start for s in p.snapshots)]),
            "avg_pct_watched": sum(pcts) / len(pcts) if pcts else None,
            "avg_view_duration_s": sum(durs) / len(durs) if durs else None,
            "views": views,
            "includes_import": has_import,
            "baseline_excluded": has_baseline_only,
        }
    return {
        "range": range,
        "start": start.isoformat() if start else None,
        "end": today.isoformat(),
        "platforms": result,
        "total_views": sum(r["views"] for r in result.values()),
        "status": _status(session),
    }


# ---------- content items ----------

@router.get("/content")
def list_content(session: Session = Depends(get_session)):
    items = session.query(ContentItem).all()
    rows = []
    for it in items:
        by_plat = {p.platform: post_latest(p) for p in it.posts}
        pubs = [p.published_at for p in it.posts if p.published_at]
        rows.append({
            "id": it.id,
            "name": it.name,
            "notes": it.notes,
            "published_at": min(pubs).isoformat() if pubs else None,
            "platforms": by_plat,
        })
    rows.sort(key=lambda r: r["published_at"] or "", reverse=True)
    # Posts not linked to a content item yet get a single-platform row of their own, so a
    # synced video shows up straight away; linking merges them later.
    unlinked_rows = []
    for p in session.query(Post).filter(Post.content_item_id.is_(None)):
        unlinked_rows.append({
            "id": None,
            "post_id": p.id,
            "name": p.title or (p.caption or "").split("\n")[0][:200] or p.platform_video_id,
            "notes": None,
            "published_at": p.published_at.isoformat() if p.published_at else None,
            "platforms": {p.platform: post_latest(p)},
        })
    return {"items": rows, "unlinked_rows": unlinked_rows, "unlinked_posts": len(unlinked_rows)}


class ContentIn(BaseModel):
    name: str
    notes: str | None = None
    post_ids: list[int] = []


class ContentPatch(BaseModel):
    name: str | None = None
    notes: str | None = None


@router.post("/content")
def create_content(body: ContentIn, session: Session = Depends(get_session)):
    item = ContentItem(name=body.name.strip(), notes=body.notes)
    session.add(item)
    session.flush()
    for pid in body.post_ids:
        p = session.get(Post, pid)
        if p is None:
            raise HTTPException(404, f"post {pid} not found")
        if any(sib.platform == p.platform and sib.id != p.id for sib in item.posts):
            raise HTTPException(409, f"content item already has a {p.platform} post")
        link_post(session, p, item)
    session.commit()
    return {"id": item.id}


@router.patch("/content/{item_id}")
def update_content(item_id: int, body: ContentPatch, session: Session = Depends(get_session)):
    item = session.get(ContentItem, item_id) or _404("content item")
    if body.name is not None:
        item.name = body.name.strip()
    if body.notes is not None:
        item.notes = body.notes
    session.commit()
    return {"ok": True}


@router.delete("/content/{item_id}")
def delete_content(item_id: int, session: Session = Depends(get_session)):
    item = session.get(ContentItem, item_id) or _404("content item")
    for p in list(item.posts):
        link_post(session, p, None)
    session.delete(item)
    session.commit()
    return {"ok": True}


@router.get("/content/{item_id}")
def content_detail(item_id: int, session: Session = Depends(get_session)):
    item = session.get(ContentItem, item_id) or _404("content item")
    posts = []
    for p in sorted(item.posts, key=lambda p: config.PLATFORMS.index(p.platform)):
        posts.append(_post_detail(session, p))
    return {"id": item.id, "name": item.name, "notes": item.notes, "posts": posts}


@router.get("/posts/{post_id}")
def post_detail(post_id: int, session: Session = Depends(get_session)):
    p = session.get(Post, post_id) or _404("post")
    return _post_detail(session, p)


def _post_detail(session: Session, p: Post) -> dict:
    d = post_latest(p)
    d["snapshots"] = [snapshot_row(s) for s in sorted(p.snapshots, key=lambda s: s.captured_on)]
    d["daily_views"] = [
        {"day": pt.day.isoformat(), "views": pt.views, "estimated": pt.estimated, "source": pt.source}
        for pt in daily_views(p)
    ]
    curve_day = (
        session.query(func.max(RetentionCurve.captured_on)).filter_by(post_id=p.id).scalar()
    )
    d["retention_curve"] = None
    if curve_day:
        pts = (
            session.query(RetentionCurve).filter_by(post_id=p.id, captured_on=curve_day)
            .order_by(RetentionCurve.elapsed_ratio).all()
        )
        d["retention_curve"] = {
            "captured_on": curve_day.isoformat(),
            "points": [
                {"elapsed_ratio": c.elapsed_ratio, "audience_watch_ratio": c.audience_watch_ratio,
                 "relative_performance": c.relative_performance}
                for c in pts
            ],
        }
    return d


# ---------- posts / linking ----------

@router.get("/posts")
def list_posts(unlinked: bool = False, session: Session = Depends(get_session)):
    q = session.query(Post)
    if unlinked:
        q = q.filter(Post.content_item_id.is_(None))
    posts = q.order_by(Post.published_at.desc()).all()
    return [post_latest(p) for p in posts]


class PostPatch(BaseModel):
    content_item_id: int | None = None
    unlink: bool = False
    duration_s: float | None = None
    clear_duration: bool = False


@router.patch("/posts/{post_id}")
def update_post(post_id: int, body: PostPatch, session: Session = Depends(get_session)):
    p = session.get(Post, post_id) or _404("post")
    if body.unlink:
        link_post(session, p, None)
    elif body.content_item_id is not None:
        item = session.get(ContentItem, body.content_item_id) or _404("content item")
        if any(sib.platform == p.platform and sib.id != p.id for sib in item.posts):
            raise HTTPException(409, f"{item.name!r} already has a {p.platform} post; unlink it first")
        link_post(session, p, item)
    if body.duration_s is not None or body.clear_duration:
        set_manual_duration(p, None if body.clear_duration else body.duration_s)
    session.commit()
    return post_latest(p)


@router.get("/link-suggestions")
def link_suggestions(session: Session = Depends(get_session)):
    out = []
    for s in suggest_links(session):
        post = session.get(Post, s.post_id)
        if s.target_kind == "post":
            target = post_brief(session.get(Post, s.target_id))
        else:
            it = session.get(ContentItem, s.target_id)
            target = {"id": it.id, "name": it.name, "platforms": sorted(p.platform for p in it.posts)}
        out.append({
            "post": post_brief(post),
            "target_kind": s.target_kind,
            "target": target,
            "score": s.score,
            "hours_apart": s.hours_apart,
            "title_similarity": s.title_similarity,
        })
    return out


# ---------- import ----------

@router.post("/import")
async def import_upload(
    file: UploadFile = File(...),
    platform: str | None = Form(None),
    session: Session = Depends(get_session),
):
    data = await file.read()
    try:
        df = read_table(data, file.filename)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Could not read file: {e}") from e
    res = import_table(session, df, platform=platform or None, filename=file.filename or "upload")
    return res.__dict__


def _404(what: str):
    raise HTTPException(404, f"{what} not found")
