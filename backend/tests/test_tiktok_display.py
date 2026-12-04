"""TikTok Display API sync against canned open.tiktokapis.com/v2 responses."""
import hashlib
import json
from datetime import date, datetime
from urllib.parse import parse_qs

import httpx
import pytest

from app.models import Post
from app.platforms.base import SyncContext
from app.platforms.tiktok_display import (TikTokDisplayClient, TikTokDisplayError, TikTokDisplaySync,
                                          pkce_hex)

TODAY = date(2026, 12, 3)


class FakeTT:
    def __init__(self):
        self.calls = []
        self.refreshes = 0
        self.views = {"v1": 1500, "v2": 40}

    def handler(self, req: httpx.Request):
        path = req.url.path
        self.calls.append((path, dict(req.url.params), req.content))
        if path.endswith("/oauth/token/"):
            form = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
            assert form["client_key"] == "ck" and form["client_secret"] == "cs"
            if form["grant_type"] == "refresh_token":
                self.refreshes += 1
                assert form["refresh_token"] == "rt"
                return httpx.Response(200, json={"access_token": "at2", "expires_in": 7200, "refresh_token": "rt-new",
                                                 "refresh_expires_in": 15552000, "open_id": "oid", "scope": "user.info.basic,video.list",
                                                 "token_type": "Bearer"})
            assert form["code"] == "CODE" and form["code_verifier"] == "VER"
            return httpx.Response(200, json={"access_token": "at1", "expires_in": 7200, "refresh_token": "rt",
                                             "refresh_expires_in": 15552000, "open_id": "oid", "scope": "user.info.basic,video.list"})
        if path.endswith("/video/list/"):
            assert req.headers["authorization"] == "Bearer at2"
            assert "view_count" in dict(req.url.params)["fields"]
            body = json.loads(req.content)
            assert body["max_count"] == 20
            if "cursor" not in body:
                vids = [{"id": "v1", "title": "", "video_description": "Leaf Vacuum Disaster 😂\n#fyp", "duration": 27,
                         "create_time": 1764612000, "view_count": self.views["v1"]}]
                return httpx.Response(200, json={"data": {"videos": vids, "cursor": 1764612000000, "has_more": True},
                                                 "error": {"code": "ok", "message": "", "log_id": "x"}})
            vids = [{"id": "v2", "title": "Old one", "duration": 15, "create_time": 1760000000, "view_count": self.views["v2"]}]
            return httpx.Response(200, json={"data": {"videos": vids, "cursor": 1760000000000, "has_more": False},
                                             "error": {"code": "ok", "message": "", "log_id": "y"}})
        return httpx.Response(404, json={})


@pytest.fixture
def env(monkeypatch, tmp_path):
    import app.env_store as es
    monkeypatch.setattr(es, "ENV_PATH", tmp_path / ".env")
    monkeypatch.setattr(es.set_many, "__defaults__", (tmp_path / ".env",))
    for k, v in {"TIKTOK_CLIENT_KEY": "ck", "TIKTOK_CLIENT_SECRET": "cs", "TIKTOK_REFRESH_TOKEN": "rt"}.items():
        monkeypatch.setenv(k, v)
    for k in ("TIKTOK_ACCESS_TOKEN", "TIKTOK_ACCESS_EXPIRES_AT", "TIKTOK_REFRESH_EXPIRES_AT", "TIKTOK_API"):
        monkeypatch.delenv(k, raising=False)
    return tmp_path / ".env"


def client(fake):
    return TikTokDisplayClient(transport=httpx.MockTransport(fake.handler), sleep=lambda s: None)


def test_sync_views_and_length_only(session, env):
    fake = FakeTT()
    ctx = SyncContext(today=TODAY)
    TikTokDisplaySync(client(fake)).sync(session, ctx)
    posts = {p.platform_video_id: p for p in session.query(Post)}
    assert set(posts) == {"v1", "v2"}  # both pages read
    p = posts["v1"]
    assert p.title == "Leaf Vacuum Disaster 😂" and p.duration_s == 27 and p.duration_source == "api"
    assert p.published_at == datetime(2025, 12, 1, 18, 0)
    s = p.snapshots[0]
    assert s.views_lifetime == 1500 and s.is_baseline
    assert s.avg_view_duration_s is None and s.completion_rate is None  # not in the Display API: no stand-ins
    text = env.read_text()
    assert "TIKTOK_REFRESH_TOKEN=rt-new" in text and "TIKTOK_ACCESS_TOKEN=at2" in text


def test_next_day_delta_and_no_double_fetch(session, env):
    fake = FakeTT()
    sync = TikTokDisplaySync(client(fake))
    sync.sync(session, SyncContext(today=date(2026, 12, 2)))
    fake.views["v1"] = 2100
    import os
    os.environ["TIKTOK_REFRESH_TOKEN"] = "rt"  # keep the fake's expected token
    sync.sync(session, SyncContext(today=TODAY))
    p = session.query(Post).filter_by(platform_video_id="v1").one()
    latest = max(p.snapshots, key=lambda s: s.captured_on)
    assert latest.views_lifetime == 2100 and latest.views_delta == 600 and latest.delta_source == "derived"
    ctx = SyncContext(today=TODAY)
    ctx.claim("tiktok", "v1", TODAY)
    before = len(p.snapshots)
    sync.sync(session, ctx)
    assert len(p.snapshots) == before


def test_token_reused_while_valid_and_expiry_warning(env, monkeypatch):
    fake = FakeTT()
    c = client(fake)
    now = datetime(2026, 12, 3, 8, 0)
    monkeypatch.setenv("TIKTOK_ACCESS_TOKEN", "at2")
    monkeypatch.setenv("TIKTOK_ACCESS_EXPIRES_AT", "2026-12-03T09:00:00")
    monkeypatch.setenv("TIKTOK_REFRESH_EXPIRES_AT", "2026-12-20T00:00:00")
    tok, warn = c.ensure_token(now)
    assert tok == "at2" and fake.refreshes == 0 and "2026-12-20" in warn
    monkeypatch.setenv("TIKTOK_REFRESH_EXPIRES_AT", "2026-12-01T00:00:00")
    with pytest.raises(TikTokDisplayError, match="make auth-tiktok"):
        c.ensure_token(now)


def test_exchange_code_and_pkce_hex(env):
    fake = FakeTT()
    client(fake).exchange_code("CODE", "http://127.0.0.1:8766/callback/", "VER", now=datetime(2026, 12, 3))
    assert "TIKTOK_OPEN_ID=oid" in env.read_text()
    v, c = pkce_hex()
    assert 43 <= len(v) <= 128 and c == hashlib.sha256(v.encode()).hexdigest()


def test_api_error_surfaces(session, env):
    def handler(req):
        if req.url.path.endswith("/oauth/token/"):
            return httpx.Response(200, json={"access_token": "at2", "expires_in": 7200, "refresh_token": "rt"})
        return httpx.Response(200, json={"data": {}, "error": {"code": "scope_not_authorized", "message": "no video.list"}})
    c = TikTokDisplayClient(transport=httpx.MockTransport(handler), sleep=lambda s: None)
    with pytest.raises(TikTokDisplayError, match="scope_not_authorized"):
        TikTokDisplaySync(c).sync(session, SyncContext(today=TODAY))


def test_registry_picks_display_by_default(monkeypatch):
    from app.platforms.tiktok import TikTokSync
    from app.sync import tiktok_sync
    monkeypatch.delenv("TIKTOK_API", raising=False)
    assert isinstance(tiktok_sync(), TikTokDisplaySync)
    monkeypatch.setenv("TIKTOK_API", "business")
    assert isinstance(tiktok_sync(), TikTokSync)


def test_scrape_sync_writes_same_snapshots(session, monkeypatch):
    from app.platforms.tiktok_scrape import TikTokScrapeSync
    monkeypatch.setenv("TIKTOK_USERNAME", "@folklore")
    asked = []

    def fetch(user):
        asked.append(user)
        return [
            {"id": "v1", "title": "Leaf Vacuum…", "description": "Leaf Vacuum Disaster\n#fyp", "duration": 27,
             "timestamp": 1764612000, "view_count": 1500},
            {"id": "v2", "description": "no stats", "view_count": None},
        ]

    ctx = SyncContext(today=TODAY)
    TikTokScrapeSync(fetch).sync(session, ctx)
    assert asked == ["folklore"]
    p = session.query(Post).filter_by(platform="tiktok").one()
    assert p.platform_video_id == "v1" and p.title == "Leaf Vacuum Disaster" and p.duration_s == 27
    s = p.snapshots[0]
    assert s.views_lifetime == 1500 and s.is_baseline and s.avg_view_duration_s is None
    assert any("1 videos had no view count" in n for n in ctx.notes)


def test_registry_scrape_mode(monkeypatch):
    from app.platforms.tiktok_scrape import TikTokScrapeSync
    from app.sync import tiktok_sync
    monkeypatch.setenv("TIKTOK_API", "scrape")
    assert isinstance(tiktok_sync(), TikTokScrapeSync)
    monkeypatch.delenv("TIKTOK_USERNAME", raising=False)
    assert tiktok_sync().is_configured()[0] is False
