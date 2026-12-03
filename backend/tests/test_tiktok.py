"""TikTok for Business sync against canned /business/video/list/ responses."""
import json
from datetime import date, datetime

import httpx
import pytest

from app.models import Post, RetentionCurve
from app.platforms.base import SyncContext
from app.platforms.tiktok import TikTokClient, TikTokError, TikTokSync

TODAY = date(2026, 12, 3)


def ok(data):
    return httpx.Response(200, json={"code": 0, "message": "OK", "request_id": "r", "data": data})


class FakeTT:
    def __init__(self):
        self.calls = []
        self.views = {"7301": 1200, "7302": 300}
        self.refresh_calls = 0
        self.refresh_expires_in = 31_000_000

    def handler(self, req: httpx.Request):
        path = req.url.path
        self.calls.append((path, dict(req.url.params)))
        if path.endswith("/tt_user/oauth2/refresh_token/"):
            self.refresh_calls += 1
            body = json.loads(req.content)
            assert body["grant_type"] == "refresh_token" and body["refresh_token"] == "rt"
            return ok({"access_token": "at2", "expires_in": 86400, "refresh_token": "rt",
                       "refresh_token_expires_in": self.refresh_expires_in, "open_id": "biz1", "scope": "video.list,video.insights"})
        if path.endswith("/tt_user/oauth2/token/"):
            body = json.loads(req.content)
            assert body["auth_code"] == "CODE"
            return ok({"access_token": "at1", "expires_in": 86400, "refresh_token": "rt",
                       "refresh_token_expires_in": 31536000, "open_id": "biz1", "scope": "user.info.basic,video.list,video.insights"})
        if path.endswith("/business/video/list/"):
            assert req.headers["access-token"] in ("at", "at2")
            q = dict(req.url.params)
            assert q["business_id"] == "biz1"
            fields = json.loads(q["fields"])
            assert "full_video_watched_rate" in fields and "item_id" in fields
            if "cursor" not in q:
                return ok({"videos": [self.video("7301", 20.001)], "cursor": 1700000000000, "has_more": True})
            return ok({"videos": [self.video("7302", 15.0, with_insights=False)], "cursor": 1600000000000, "has_more": False})
        return httpx.Response(404)

    def video(self, vid, dur, with_insights=True):
        v = {"item_id": vid, "create_time": "1764612000", "caption": "Ep 3 the rake 🍂\n#fyp",
             "video_duration": dur, "video_views": self.views[vid], "reach": 900, "share_url": f"https://tt/{vid}"}
        if with_insights:  # TikTok omits these for videos with no recent activity
            v.update({"average_time_watched": 12.5, "total_time_watched": 15000.0,
                      "full_video_watched_rate": 0.0395,
                      "video_view_retention": [{"second": str(s), "percentage": 1 - s / 25} for s in range(0, 21)]})
        return v


@pytest.fixture
def env(monkeypatch, tmp_path):
    import app.env_store as es
    monkeypatch.setattr(es.set_many, "__defaults__", (tmp_path / ".env",))
    vals = {"TIKTOK_APP_ID": "app", "TIKTOK_APP_SECRET": "sec", "TIKTOK_ACCESS_TOKEN": "at",
            "TIKTOK_ACCESS_EXPIRES_AT": "2026-12-04T00:00:00", "TIKTOK_REFRESH_TOKEN": "rt",
            "TIKTOK_REFRESH_EXPIRES_AT": "2027-10-01T00:00:00", "TIKTOK_BUSINESS_ID": "biz1"}
    for k, v in vals.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("TIKTOK_RATE_SCALE", raising=False)
    return tmp_path / ".env"


def client(fake):
    return TikTokClient(transport=httpx.MockTransport(fake.handler), sleep=lambda s: None)


def test_sync_paginates_and_stores_units(session, env, monkeypatch):
    monkeypatch.setattr("app.platforms.tiktok.utcnow", lambda: datetime(2026, 12, 3, 8))
    fake = FakeTT()
    ctx = SyncContext(today=TODAY)
    TikTokSync(client(fake)).sync(session, ctx)
    posts = {p.platform_video_id: p for p in session.query(Post)}
    assert set(posts) == {"7301", "7302"}
    p = posts["7301"]
    assert p.duration_s == pytest.approx(20.001) and p.duration_source == "api"
    assert p.published_at == datetime(2025, 12, 1, 18, 0)
    assert p.title == "Ep 3 the rake 🍂"
    s = p.snapshots[0]
    assert s.is_baseline and s.views_lifetime == 1200
    assert s.avg_view_duration_s == 12.5
    assert s.completion_rate == pytest.approx(0.0395)
    assert s.avg_pct_watched == pytest.approx(12.5 / 20.001)
    extras = {e.metric_key: e.value for e in s.extras}
    assert extras["reach"] == 900 and extras["total_time_watched_s"] == 15000
    # missing insights stay missing, not 0
    s2 = posts["7302"].snapshots[0]
    assert s2.avg_view_duration_s is None and s2.completion_rate is None and s2.views_lifetime == 300
    curve = session.query(RetentionCurve).filter_by(post_id=p.id).order_by(RetentionCurve.elapsed_ratio).all()
    assert len(curve) == 21 and curve[0].elapsed_ratio == 0 and curve[-1].elapsed_ratio == pytest.approx(1.0, abs=1e-3)
    assert curve[10].audience_watch_ratio == pytest.approx(0.6)
    assert any("check units" in n for n in ctx.notes)
    assert fake.refresh_calls == 0  # access token still valid for 16h


def test_daily_deltas(session, env, monkeypatch):
    monkeypatch.setattr("app.platforms.tiktok.utcnow", lambda: datetime(2026, 12, 3, 8))
    fake = FakeTT()
    sync = TikTokSync(client(fake))
    sync.sync(session, SyncContext(today=date(2026, 12, 1)))
    fake.views["7301"] = 2000
    sync.sync(session, SyncContext(today=TODAY))  # missed Dec 2
    s = session.query(Post).filter_by(platform_video_id="7301").one().snapshots[-1]
    assert s.views_delta == 800 and s.gap_days == 2


def test_refreshes_expiring_access_token(session, env, monkeypatch):
    monkeypatch.setenv("TIKTOK_ACCESS_EXPIRES_AT", "2026-12-03T08:30:00")
    fake = FakeTT()
    tok, warn = client(fake).ensure_token(now=datetime(2026, 12, 3, 8))
    assert tok == "at2" and fake.refresh_calls == 1 and warn is None
    text = env.read_text()
    assert "TIKTOK_ACCESS_TOKEN=at2" in text and "TIKTOK_ACCESS_EXPIRES_AT=2026-12-04T08:00:00" in text
    assert "TIKTOK_REFRESH_EXPIRES_AT=" in text  # stored as TikTok reports it, not reset to a year


def test_warns_before_refresh_token_expiry(env, monkeypatch):
    monkeypatch.setenv("TIKTOK_REFRESH_EXPIRES_AT", "2026-12-20T00:00:00")
    tok, warn = client(FakeTT()).ensure_token(now=datetime(2026, 12, 3, 8))
    assert "make auth-tiktok" in warn and "2026-12-20" in warn


def test_expired_refresh_token_errors(env, monkeypatch):
    monkeypatch.setenv("TIKTOK_REFRESH_EXPIRES_AT", "2026-12-01T00:00:00")
    with pytest.raises(TikTokError, match="make auth-tiktok"):
        client(FakeTT()).ensure_token(now=datetime(2026, 12, 3))


def test_exchange_code_saves_business_id(env):
    d = client(FakeTT()).exchange_code("CODE", "http://127.0.0.1:8766/callback", now=datetime(2026, 12, 3))
    assert d["open_id"] == "biz1"
    text = env.read_text()
    assert "TIKTOK_BUSINESS_ID=biz1" in text and "TIKTOK_REFRESH_EXPIRES_AT=2027-12-03T00:00:00" in text


def test_api_error_code_raises(env):
    def h(req):
        return httpx.Response(200, json={"code": 40001, "message": "Access token is invalid", "data": {}})
    c = TikTokClient(transport=httpx.MockTransport(h), sleep=lambda s: None)
    with pytest.raises(TikTokError, match="40001"):
        c.videos("at", "biz1")


def test_percent_scale_override(session, env, monkeypatch):
    monkeypatch.setenv("TIKTOK_RATE_SCALE", "percent")
    monkeypatch.setattr("app.platforms.tiktok.utcnow", lambda: datetime(2026, 12, 3, 8))
    TikTokSync(client(FakeTT())).sync(session, SyncContext(today=TODAY))
    s = session.query(Post).filter_by(platform_video_id="7301").one().snapshots[0]
    assert s.completion_rate == pytest.approx(0.000395)
