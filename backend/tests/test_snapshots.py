from datetime import date

import pytest

from app.models import Post
from app.services.snapshots import daily_views, upsert_snapshot, views_between

D = lambda d: date(2026, 11, d)  # noqa: E731


def make_post(session, platform="tiktok", duration=30.0):
    p = Post(platform=platform, platform_video_id=f"{platform}-1", duration_s=duration, duration_source="api")
    session.add(p)
    session.flush()
    return p


def test_first_lifetime_snapshot_is_baseline(session):
    p = make_post(session)
    s = upsert_snapshot(session, p, D(1), views_lifetime=5000).snapshot
    assert s.is_baseline is True
    assert s.views_delta is None
    assert daily_views(p) == []  # baseline never shows as a spike


def test_lifetime_deltas(session):
    p = make_post(session)
    upsert_snapshot(session, p, D(1), views_lifetime=1000)
    upsert_snapshot(session, p, D(2), views_lifetime=1500)
    s3 = upsert_snapshot(session, p, D(3), views_lifetime=1600).snapshot
    snaps = p.snapshots
    assert [s.views_delta for s in snaps] == [None, 500, 100]
    assert [s.is_baseline for s in snaps] == [True, False, False]
    assert s3.gap_days == 1


def test_gap_spread_evenly_and_flagged(session):
    p = make_post(session)
    upsert_snapshot(session, p, D(1), views_lifetime=1000)
    s = upsert_snapshot(session, p, D(4), views_lifetime=1301).snapshot  # missed 2nd and 3rd
    assert s.views_delta == 301
    assert s.gap_days == 3
    pts = daily_views(p)
    assert [pt.day for pt in pts] == [D(2), D(3), D(4)]
    assert [pt.views for pt in pts] == [100, 100, 101]  # remainder on the latest day
    assert all(pt.estimated for pt in pts)
    assert sum(pt.views for pt in pts) == 301
    assert views_between(p, D(3), D(4)) == 201


def test_backfill_out_of_order_recomputes(session):
    p = make_post(session)
    upsert_snapshot(session, p, D(5), views_lifetime=2000)
    upsert_snapshot(session, p, D(3), views_lifetime=1200)  # older import arrives later
    snaps = sorted(p.snapshots, key=lambda s: s.captured_on)
    assert snaps[0].is_baseline and snaps[0].captured_on == D(3)
    assert snaps[1].is_baseline is False
    assert snaps[1].views_delta == 800
    assert snaps[1].gap_days == 2


def test_rerun_same_day_updates_not_duplicates(session):
    p = make_post(session)
    upsert_snapshot(session, p, D(1), views_lifetime=100)
    r = upsert_snapshot(session, p, D(1), views_lifetime=150)
    assert r.status == "updated"
    assert len(p.snapshots) == 1
    assert p.snapshots[0].views_lifetime == 150


def test_retention_metrics_stored_not_subtracted(session):
    p = make_post(session, duration=20.0)
    upsert_snapshot(session, p, D(1), views_lifetime=100, avg_view_duration_s=10, completion_rate=0.3)
    s2 = upsert_snapshot(session, p, D(2), views_lifetime=200, avg_view_duration_s=12, completion_rate=0.25).snapshot
    assert s2.avg_view_duration_s == 12
    assert s2.completion_rate == pytest.approx(0.25)
    assert s2.avg_pct_watched == pytest.approx(0.6)


def test_pct_computed_for_tiktok_and_not_capped(session):
    p = make_post(session, duration=10.0)
    s = upsert_snapshot(session, p, D(1), views_lifetime=100, avg_view_duration_s=13).snapshot
    assert s.avg_pct_watched == pytest.approx(1.3)


def test_youtube_keeps_reported_pct_and_uses_daily_views(session):
    p = make_post(session, platform="youtube", duration=30.0)
    upsert_snapshot(session, p, D(1), views_daily=400, avg_view_duration_s=20, avg_pct_watched_reported=0.71)
    s2 = upsert_snapshot(session, p, D(2), views_daily=250, avg_view_duration_s=21,
                         avg_pct_watched_reported=0.74).snapshot
    first = p.snapshots[0]
    assert first.is_baseline is False  # YouTube's daily numbers are real per-day values
    assert first.views_delta == 400 and first.views_lifetime == 400
    assert s2.views_delta == 250 and s2.views_lifetime == 650
    assert s2.avg_pct_watched == pytest.approx(0.74)  # reported value kept, not recomputed


def test_import_does_not_overwrite_api_row(session):
    p = make_post(session)
    upsert_snapshot(session, p, D(1), views_lifetime=100, source="api")
    r = upsert_snapshot(session, p, D(1), views_lifetime=999, source="import")
    assert r.status == "skipped"
    assert p.snapshots[0].views_lifetime == 100


def test_snapshot_without_views_keeps_chain(session):
    p = make_post(session)
    upsert_snapshot(session, p, D(1), views_lifetime=100)
    upsert_snapshot(session, p, D(2), avg_view_duration_s=5)  # metric-only row
    s3 = upsert_snapshot(session, p, D(3), views_lifetime=160).snapshot
    assert s3.views_delta == 60 and s3.gap_days == 2


def test_extras_and_unknown_metric(session):
    p = make_post(session)
    s = upsert_snapshot(session, p, D(1), views_lifetime=1, extras={"reach": 50}).snapshot
    assert {e.metric_key: e.value for e in s.extras} == {"reach": 50}
    with pytest.raises(ValueError):
        upsert_snapshot(session, p, D(2), views_lifetime=2, extras={"likes": 3})
