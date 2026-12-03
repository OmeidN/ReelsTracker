"""Metric registry. Core retention metrics live as typed columns on `snapshots`;
anything else (engaged views, reach, later likes/comments/followers) goes into
`snapshot_metrics` keyed by a row in `metrics`. Adding a metric = adding a row here."""
from __future__ import annotations

from sqlalchemy.orm import Session

from ..models import Metric

REGISTRY: list[dict] = [
    # key, label, unit, kind
    {"key": "engaged_views", "label": "Engaged views (YouTube)", "unit": "count", "kind": "count"},
    {"key": "reach", "label": "Reach", "unit": "count", "kind": "count"},
    {"key": "total_time_watched_s", "label": "Total time watched", "unit": "seconds", "kind": "count"},
    {"key": "total_view_time_s", "label": "Total view time (IG)", "unit": "seconds", "kind": "count"},
    # Raw values as Instagram returned them, kept until their units are confirmed on real data.
    {"key": "ig_avg_watch_time_raw", "label": "IG avg watch time (raw)", "unit": "raw", "kind": "average"},
    {"key": "ig_skip_rate_raw", "label": "IG skip rate (raw)", "unit": "raw", "kind": "average"},
    {"key": "tiktok_completion_raw", "label": "TikTok full_video_watched_rate (raw)", "unit": "raw", "kind": "average"},
]


def ensure_metric_registry(session: Session) -> None:
    existing = {m.key for m in session.query(Metric).all()}
    for row in REGISTRY:
        if row["key"] not in existing:
            session.add(Metric(**row))
