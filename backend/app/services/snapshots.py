"""Snapshot writing and the delta / baseline / gap logic.

Rules (from the spec):
* One snapshot row per post per captured day; re-running a sync updates the row.
* YouTube reports views per day, so its delta is the reported value ("reported").
* TikTok/Instagram report lifetime totals only. Their delta is this snapshot's
  lifetime minus the previous snapshot's ("derived"). A post's first lifetime
  snapshot is the baseline: it has no delta, so it never shows up as a spike.
* Retention metrics are averages: stored as-is per snapshot, never subtracted.
* If days were missed, the delta covers the whole gap (gap_days > 1). Daily
  series spread it evenly across the missed days and flag those points as
  estimated so the UI can draw them differently.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy.orm import Session

from ..models import Metric, Post, Snapshot, SnapshotMetric
from ..units import avg_pct_watched


@dataclass
class UpsertResult:
    snapshot: Snapshot | None
    status: str  # created | updated | skipped


def upsert_snapshot(
    session: Session,
    post: Post,
    captured_on: date,
    *,
    views_lifetime: int | None = None,
    views_daily: int | None = None,
    avg_view_duration_s: float | None = None,
    avg_pct_watched_reported: float | None = None,
    completion_rate: float | None = None,
    skip_rate: float | None = None,
    extras: dict[str, float | None] | None = None,
    source: str = "api",
    import_file: str | None = None,
    recompute: bool = True,
) -> UpsertResult:
    """Insert or update the (post, captured_on) snapshot.

    `views_daily` is for platforms that report a per-day number (YouTube);
    `views_lifetime` is for platforms that report running totals.
    An import never overwrites a snapshot that came from the API.
    """
    existing = session.query(Snapshot).filter_by(post_id=post.id, captured_on=captured_on).one_or_none()
    if existing is not None and existing.source == "api" and source == "import":
        return UpsertResult(existing, "skipped")

    snap = existing or Snapshot(captured_on=captured_on)
    status = "updated" if existing else "created"

    if views_daily is not None:
        snap.views_delta = views_daily
        snap.delta_source = "reported"
    elif views_lifetime is not None:
        snap.views_lifetime = views_lifetime
        snap.delta_source = "derived"  # final value decided in recompute_post
    snap.avg_view_duration_s = avg_view_duration_s
    snap.avg_pct_watched = avg_pct_watched_reported
    snap.completion_rate = completion_rate
    snap.skip_rate = skip_rate
    snap.source = source
    snap.import_file = import_file

    if existing is None:
        post.snapshots.append(snap)  # cascades the insert; don't also session.add()

    if extras:
        _set_extras(session, snap, extras)

    session.flush()
    if recompute:
        recompute_post(post)
    return UpsertResult(snap, status)


def _set_extras(session: Session, snap: Snapshot, extras: dict[str, float | None]) -> None:
    known = {m.key for m in session.query(Metric.key).all()}
    by_key = {e.metric_key: e for e in snap.extras}
    for key, value in extras.items():
        if key not in known:
            raise ValueError(f"Unknown metric {key!r}; add it to services/metrics.py REGISTRY first")
        if key in by_key:
            by_key[key].value = value
        else:
            snap.extras.append(SnapshotMetric(metric_key=key, value=value))


def recompute_post(post: Post) -> None:
    """Recompute lifetime/delta/baseline/gap and derived % watched for every snapshot
    of a post. Idempotent, and safe after back-filled (out-of-order) imports."""
    snaps = sorted(post.snapshots, key=lambda s: s.captured_on)
    prev_with_lifetime: Snapshot | None = None
    running_total: int | None = None

    for s in snaps:
        if s.delta_source == "reported":
            # Per-day number from the platform: lifetime is the running sum.
            running_total = (running_total or 0) + (s.views_delta or 0)
            s.views_lifetime = running_total
            s.gap_days = 1
            s.is_baseline = False
            prev_with_lifetime = s
        elif s.views_lifetime is not None:
            if prev_with_lifetime is None:
                s.is_baseline = True
                s.views_delta = None
                s.gap_days = None
                s.delta_source = "derived"
            else:
                s.is_baseline = False
                s.views_delta = s.views_lifetime - (prev_with_lifetime.views_lifetime or 0)
                s.gap_days = (s.captured_on - prev_with_lifetime.captured_on).days
                s.delta_source = "derived"
            running_total = s.views_lifetime
            prev_with_lifetime = s
        else:
            s.views_delta = None
            s.gap_days = None
            s.is_baseline = False
            s.delta_source = None

        _fill_pct_watched(post, s)


def _fill_pct_watched(post: Post, s: Snapshot) -> None:
    """YouTube: keep the reported averageViewPercentage. Others (or YouTube rows
    without it): avg view duration / video length, when both are known."""
    if post.platform == "youtube" and s.avg_pct_watched is not None:
        return
    computed = avg_pct_watched(s.avg_view_duration_s, post.duration_s)
    if computed is not None:
        s.avg_pct_watched = computed


def recompute_all(session: Session) -> None:
    for post in session.query(Post).all():
        recompute_post(post)


@dataclass
class DailyPoint:
    day: date
    views: float
    estimated: bool  # True when spread across a missed-day gap
    source: str


def daily_views(post: Post) -> list[DailyPoint]:
    """Per-day views, baseline excluded. Gaps are spread evenly across the missed days
    (integer split; the remainder goes to the latest days) and flagged estimated."""
    out: list[DailyPoint] = []
    for s in sorted(post.snapshots, key=lambda x: x.captured_on):
        if s.views_delta is None or s.is_baseline:
            continue
        gap = max(s.gap_days or 1, 1)
        if gap == 1:
            out.append(DailyPoint(s.captured_on, float(s.views_delta), False, s.source))
            continue
        base, rem = divmod(s.views_delta, gap)
        for i in range(gap):
            d = s.captured_on - timedelta(days=gap - 1 - i)
            extra = 1 if i >= gap - rem else 0
            out.append(DailyPoint(d, float(base + extra), True, s.source))
    return out


def views_between(post: Post, start: date | None, end: date | None) -> float:
    return sum(
        p.views for p in daily_views(post) if (start is None or p.day >= start) and (end is None or p.day <= end)
    )


def latest_snapshot(post: Post, until: date | None = None) -> Snapshot | None:
    snaps = [s for s in post.snapshots if until is None or s.captured_on <= until]
    return max(snaps, key=lambda s: s.captured_on) if snaps else None


def latest_value(post: Post, attr: str) -> tuple[float | None, Snapshot | None]:
    """Most recent non-null value of a snapshot attribute, with the row it came from."""
    for s in sorted(post.snapshots, key=lambda x: x.captured_on, reverse=True):
        v = getattr(s, attr)
        if v is not None:
            return v, s
    return None, None
