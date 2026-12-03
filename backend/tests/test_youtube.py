"""YouTube sync against canned API responses (shapes follow the Data API v3 and Analytics API v2)."""
import json
from datetime import date

import httpx
import pytest

from app.models import Post, RetentionCurve
from app.platforms.base import SyncContext
from app.platforms.youtube import YouTubeClient, YouTubeSync

TODAY = date(2026, 12, 3)


def report(headers, rows):
    return {"kind": "youtubeAnalytics#resultTable",
            "columnHeaders": [{"name": h, "columnType": "METRIC", "dataType": "FLOAT"} for h in headers],
            "rows": rows}


class FakeGoogle:
    def __init__(self):
        self.calls = []
        self.reject_content_type = False
        self.reject_relative = False
        self.daily_rows = {
            "short1": [["2026-12-01", "SHORTS", 900, 700, 30.5, 101.7],
                       ["2026-12-02", "SHORTS", 400, 310, 29.0, 96.7]],
            "vod1": [["2026-12-01", "VIDEO_ON_DEMAND", 50, 45, 40.0, 60.0]],
            "new1": [],
            "odd1": [["2026-12-02", "creatorContentTypeUnspecified", 80, 60, 12.0, 70.0]],
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        q = dict(request.url.params)
        self.calls.append((request.url.path, q))
        if "oauth2.googleapis.com/token" in url:
            return httpx.Response(200, json={"access_token": "at", "expires_in": 3599, "token_type": "Bearer"})
        assert request.headers["authorization"] == "Bearer at"
        if request.url.path.endswith("/channels"):
            return httpx.Response(200, json={"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]})
        if request.url.path.endswith("/playlistItems"):
            if "pageToken" not in q:
                return httpx.Response(200, json={"items": [{"contentDetails": {"videoId": v}} for v in ("short1", "long1")],
                                                 "nextPageToken": "p2"})
            return httpx.Response(200, json={"items": [{"contentDetails": {"videoId": v}} for v in ("vod1", "new1")]})
        if request.url.path.endswith("/videos"):
            durs = {"short1": "PT30S", "long1": "PT12M3S", "vod1": "PT1M10S", "new1": "PT20S"}
            return httpx.Response(200, json={"items": [
                {"id": v, "snippet": {"title": f"T {v}", "description": "d", "publishedAt": "2026-12-01T10:00:00Z"},
                 "contentDetails": {"duration": durs[v]}} for v in q["id"].split(",")]})
        if request.url.path == "/v2/reports":
            vid = q["filters"].split("==")[1]
            if q["dimensions"] == "elapsedVideoTimeRatio":
                if "relativeRetentionPerformance" in q["metrics"] and self.reject_relative:
                    return httpx.Response(400, json={"error": {"message": "Unknown identifier"}})
                hdr = ["elapsedVideoTimeRatio", *q["metrics"].split(",")]
                rows = [[i / 100, 1.1 - i / 200] + ([0.6] if len(hdr) == 3 else []) for i in range(1, 101)]
                return httpx.Response(200, json=report(hdr, rows))
            if "creatorContentType" in q["dimensions"]:
                if self.reject_content_type:
                    return httpx.Response(400, json={"error": {"message": "unsupported"}})
                return httpx.Response(200, json=report(
                    ["day", "creatorContentType", "views", "engagedViews", "averageViewDuration", "averageViewPercentage"],
                    self.daily_rows[vid]))
            rows = [[r[0], *r[2:]] for r in self.daily_rows[vid]]
            return httpx.Response(200, json=report(
                ["day", "views", "engagedViews", "averageViewDuration", "averageViewPercentage"], rows))
        return httpx.Response(404, json={})


@pytest.fixture
def env(monkeypatch):
    for k, v in {"GOOGLE_CLIENT_ID": "cid", "GOOGLE_CLIENT_SECRET": "sec", "YOUTUBE_REFRESH_TOKEN": "rt"}.items():
        monkeypatch.setenv(k, v)


def make(fake, tmp_path):
    client = YouTubeClient(transport=httpx.MockTransport(fake.handler), sleep=lambda s: None)
    return YouTubeSync(client, non_shorts_cache=tmp_path / "ns.json")


def test_sync_imports_only_shorts_with_units_converted(session, env, tmp_path):
    fake = FakeGoogle()
    YouTubeSync_ = make(fake, tmp_path)
    ctx = SyncContext(today=TODAY)
    YouTubeSync_.sync(session, ctx)

    posts = session.query(Post).all()
    assert [p.platform_video_id for p in posts] == ["short1"]  # long1 >3min, vod1 not a Short, new1 no data yet
    p = posts[0]
    assert p.duration_s == 30 and p.duration_source == "api"
    s1, s2 = p.snapshots
    assert s1.views_delta == 900 and s2.views_delta == 400 and s2.views_lifetime == 1300
    assert s1.avg_pct_watched == pytest.approx(1.017)  # percent → ratio, not capped
    assert s1.avg_view_duration_s == 30.5
    assert {e.metric_key: e.value for e in s1.extras} == {"engaged_views": 700}
    assert not s1.is_baseline
    curve = session.query(RetentionCurve).filter_by(post_id=p.id).all()
    assert len(curve) == 100 and curve[0].relative_performance == 0.6
    assert ctx.written == 2
    assert any("new1" in n for n in ctx.notes)
    # non-Shorts remembered so they cost no Analytics calls next time
    assert set(json.loads((tmp_path / "ns.json").read_text())) == {"long1", "vod1"}


def test_second_sync_refetches_recent_days_without_duplicates(session, env, tmp_path):
    fake = FakeGoogle()
    sync = make(fake, tmp_path)
    sync.sync(session, SyncContext(today=TODAY))
    fake.calls.clear()
    sync.sync(session, SyncContext(today=TODAY))
    daily = [q for path, q in fake.calls if path == "/v2/reports" and q["dimensions"].startswith("day")]
    assert {q["filters"] for q in daily} == {"video==short1", "video==new1"}  # vod1 cached as non-Short
    short_q = next(q for q in daily if q["filters"] == "video==short1")
    assert short_q["startDate"] == "2026-12-01"  # publish date (last 2026-12-02 minus 3 days is earlier)
    p = session.query(Post).one()
    assert len(p.snapshots) == 2


def test_same_day_not_fetched_twice_in_one_run(session, env, tmp_path):
    fake = FakeGoogle()
    sync = make(fake, tmp_path)
    ctx = SyncContext(today=TODAY)
    sync.sync(session, ctx)
    sync.sync(session, ctx)  # same run context
    assert ctx.written == 2
    curve_calls = [q for p, q in fake.calls if q.get("dimensions") == "elapsedVideoTimeRatio"]
    assert len(curve_calls) == 1


def test_falls_back_to_duration_when_content_type_rejected(session, env, tmp_path):
    fake = FakeGoogle()
    fake.reject_content_type = True
    ctx = SyncContext(today=TODAY)
    make(fake, tmp_path).sync(session, ctx)
    ids = sorted(p.platform_video_id for p in session.query(Post))
    assert ids == ["new1", "short1", "vod1"]  # everything <= 3 min
    assert any("creatorContentType" in n for n in ctx.notes)


def test_relative_retention_optional(session, env, tmp_path):
    fake = FakeGoogle()
    fake.reject_relative = True
    make(fake, tmp_path).sync(session, SyncContext(today=TODAY))
    c = session.query(RetentionCurve).first()
    assert c.audience_watch_ratio is not None and c.relative_performance is None


def test_not_configured_without_token(monkeypatch, tmp_path):
    monkeypatch.delenv("YOUTUBE_REFRESH_TOKEN", raising=False)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "x")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "y")
    ok, why = YouTubeSync(non_shorts_cache=tmp_path / "x").is_configured()
    assert not ok and "YOUTUBE_REFRESH_TOKEN" in why


def test_revoked_refresh_token_gives_clear_error(env, tmp_path):
    def h(req):
        return httpx.Response(400, json={"error": "invalid_grant", "error_description": "Token has been expired or revoked."})
    c = YouTubeClient(transport=httpx.MockTransport(h), sleep=lambda s: None)
    with pytest.raises(RuntimeError, match="make auth-youtube"):
        c.access_token()


def test_retries_on_429(env):
    n = {"i": 0}

    def h(req):
        if "token" in str(req.url):
            return httpx.Response(200, json={"access_token": "at", "expires_in": 3600})
        n["i"] += 1
        if n["i"] < 3:
            return httpx.Response(429, headers={"retry-after": "1"}, json={})
        return httpx.Response(200, json={"items": [{"contentDetails": {"relatedPlaylists": {"uploads": "UU"}}}]})
    c = YouTubeClient(transport=httpx.MockTransport(h), sleep=lambda s: None)
    assert c.uploads_playlist() == "UU" and n["i"] == 3


def test_unrecognised_content_type_kept_by_length_and_non_shorts_reported(session, env, tmp_path):
    fake = FakeGoogle()
    orig = fake.handler

    def handler(req):
        if req.url.path.endswith("/playlistItems") and "pageToken" in dict(req.url.params):
            return httpx.Response(200, json={"items": [{"contentDetails": {"videoId": v}} for v in ("vod1", "odd1")]})
        if req.url.path.endswith("/videos"):
            ids = dict(req.url.params)["id"].split(",")
            durs = {"short1": "PT30S", "long1": "PT12M3S", "vod1": "PT1M10S", "odd1": "PT25S"}
            return httpx.Response(200, json={"items": [
                {"id": v, "snippet": {"title": v, "description": "", "publishedAt": "2026-12-01T10:00:00Z"},
                 "contentDetails": {"duration": durs[v]}} for v in ids]})
        return orig(req)

    client = YouTubeClient(transport=httpx.MockTransport(handler), sleep=lambda s: None)
    ctx = SyncContext(today=date(2026, 12, 3))
    YouTubeSync(client, non_shorts_cache=tmp_path / "ns.json").sync(session, ctx)
    vids = {p.platform_video_id for p in session.query(Post)}
    assert "odd1" in vids and "vod1" not in vids
    assert any("odd1" in n and "by length" in n for n in ctx.notes)
    assert any("not Shorts, skipped" in n and "vod1" in n for n in ctx.notes)
    assert "odd1" not in json.loads((tmp_path / "ns.json").read_text())
