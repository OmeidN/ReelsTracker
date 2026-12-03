"""Instagram sync against canned graph.instagram.com responses."""
import json
from datetime import date, datetime

import httpx
import pytest

from app.models import ContentItem, Post
from app.platforms.base import SyncContext
from app.platforms.instagram import InstagramClient, InstagramSync, is_reel
from app.services.linking import link_post
from app.services.snapshots import upsert_snapshot

TODAY = date(2026, 12, 3)


def insight(name, value):
    return {"name": name, "period": "lifetime", "values": [{"value": value}], "title": name, "id": f"x/insights/{name}/lifetime"}


class FakeIG:
    def __init__(self):
        self.calls = []
        self.views = {"r1": 1000, "r2": 50}
        self.reject_skip_for = set()
        self.rate_limit_after = None
        self.refresh_status = 200

    def handler(self, req: httpx.Request):
        q = dict(req.url.params)
        path = req.url.path
        self.calls.append((path, q))
        self.hosts = getattr(self, "hosts", set()) | {req.url.host}
        assert q.get("access_token")
        if path.endswith("/refresh_access_token"):
            if self.refresh_status != 200:
                return httpx.Response(400, json={"error": {"message": "too new", "code": 190}})
            return httpx.Response(200, json={"access_token": "new-token", "token_type": "bearer", "expires_in": 5184000})
        if path.endswith("/17841400/media"):
            if "after" not in q:
                return httpx.Response(200, json={
                    "data": [
                        {"id": "r1", "caption": "The Rake 🍂\n#fyp", "media_type": "VIDEO", "timestamp": "2026-11-30T18:00:00+0000"},
                        {"id": "p1", "caption": "photo", "media_type": "IMAGE", "timestamp": "2026-11-29T18:00:00+0000"},
                    ],
                    "paging": {"cursors": {"before": "a", "after": "c2"}, "next": "https://graph.instagram.com/next"}})
            return httpx.Response(200, json={"data": [
                {"id": "r2", "caption": "old reel", "media_type": "VIDEO", "media_product_type": "REELS",
                 "timestamp": "2026-11-01T18:00:00+0000"}],
                "paging": {"cursors": {"before": "c2", "after": "c3"}}})
        if path.endswith("/insights"):
            mid = path.split("/")[-2]
            if self.rate_limit_after is not None and len([c for c in self.calls if c[0].endswith("/insights")]) > self.rate_limit_after:
                return httpx.Response(400, json={"error": {"message": "Application request limit reached", "code": 4}})
            metrics = q["metric"].split(",")
            if mid in self.reject_skip_for and "reels_skip_rate" in metrics:
                return httpx.Response(400, json={"error": {"message": "metric not supported", "code": 100}})
            vals = {"views": self.views[mid], "ig_reels_avg_watch_time": 6400, "reels_skip_rate": 42.5,
                    "ig_reels_video_view_total_time": 6400000}
            return httpx.Response(200, json={"data": [insight(m, vals[m]) for m in metrics]})
        return httpx.Response(404, json={})


@pytest.fixture
def env(monkeypatch, tmp_path):
    import app.env_store as es
    monkeypatch.setattr(es, "ENV_PATH", tmp_path / ".env")
    monkeypatch.setattr(es.set_many, "__defaults__", (tmp_path / ".env",))
    for k, v in {"IG_ACCESS_TOKEN": "tok", "IG_USER_ID": "17841400"}.items():
        monkeypatch.setenv(k, v)
    for k in ("IG_LOGIN", "IG_TOKEN_REFRESHED_AT", "IG_TOKEN_EXPIRES_AT", "IG_AVG_WATCH_TIME_UNIT", "IG_SKIP_RATE_SCALE"):
        monkeypatch.delenv(k, raising=False)
    return tmp_path / ".env"


def make(fake):
    return InstagramSync(InstagramClient(transport=httpx.MockTransport(fake.handler), sleep=lambda s: None))


def test_sync_reels_only_with_units(session, env):
    fake = FakeIG()
    ctx = SyncContext(today=TODAY)
    make(fake).sync(session, ctx)
    posts = {p.platform_video_id: p for p in session.query(Post)}
    assert set(posts) == {"r1", "r2"}  # photo skipped, both pages read
    s = posts["r1"].snapshots[0]
    assert s.is_baseline and s.views_lifetime == 1000
    assert s.avg_view_duration_s == pytest.approx(6.4)  # ms → s
    assert s.skip_rate == pytest.approx(0.425)  # percent → 0-1
    assert s.avg_pct_watched is None  # no length from Instagram: no stand-in
    extras = {e.metric_key: e.value for e in s.extras}
    assert extras["ig_avg_watch_time_raw"] == 6400 and extras["ig_skip_rate_raw"] == 42.5
    assert extras["total_view_time_s"] == pytest.approx(6400)
    assert posts["r1"].title == "The Rake 🍂"
    assert any("check units" in n for n in ctx.notes)
    # metrics requested are the current ones only
    asked = {m for p, q in fake.calls if p.endswith("/insights") for m in q["metric"].split(",")}
    assert asked == {"views", "ig_reels_avg_watch_time", "reels_skip_rate", "ig_reels_video_view_total_time"}


def test_next_day_delta_and_unit_overrides(session, env, monkeypatch):
    fake = FakeIG()
    make(fake).sync(session, SyncContext(today=date(2026, 12, 2)))
    fake.views["r1"] = 1600
    monkeypatch.setenv("IG_AVG_WATCH_TIME_UNIT", "s")
    monkeypatch.setenv("IG_SKIP_RATE_SCALE", "ratio")
    fake_vals_ok = make(fake)
    fake_vals_ok.sync(session, SyncContext(today=TODAY))
    p = session.query(Post).filter_by(platform_video_id="r1").one()
    s2 = p.snapshots[-1]
    assert s2.views_delta == 600 and not s2.is_baseline
    assert s2.avg_view_duration_s == 6400  # read as seconds when told to
    assert s2.skip_rate == 42.5


def test_linked_duration_gives_pct_watched(session, env):
    item = ContentItem(name="Ep 3")
    session.add(item)
    yt = Post(platform="youtube", platform_video_id="y", duration_s=32.0, duration_source="api")
    session.add(yt)
    session.flush()
    link_post(session, yt, item)
    fake = FakeIG()
    make(fake).sync(session, SyncContext(today=date(2026, 12, 2)))
    ig = session.query(Post).filter_by(platform_video_id="r1").one()
    link_post(session, ig, item)
    assert ig.snapshots[0].avg_pct_watched == pytest.approx(6.4 / 32)


def test_unsupported_metric_falls_back_per_metric(session, env):
    fake = FakeIG()
    fake.reject_skip_for = {"r2"}
    ctx = SyncContext(today=TODAY)
    make(fake).sync(session, ctx)
    r2 = session.query(Post).filter_by(platform_video_id="r2").one()
    s = r2.snapshots[0]
    assert s.views_lifetime == 50 and s.skip_rate is None and s.avg_view_duration_s == pytest.approx(6.4)
    assert any("r2: API rejected reels_skip_rate" in n for n in ctx.notes)


def test_rate_limit_stops_gracefully(session, env):
    fake = FakeIG()
    fake.rate_limit_after = 1
    ctx = SyncContext(today=TODAY)
    make(fake).sync(session, ctx)
    assert session.query(Post).count() == 1
    assert any("rate limit" in n for n in ctx.notes)


def test_token_refresh_rolls_forward(session, env, monkeypatch):
    fake = FakeIG()
    monkeypatch.setenv("IG_TOKEN_REFRESHED_AT", "2026-11-01T00:00:00")
    c = InstagramClient(transport=httpx.MockTransport(fake.handler), sleep=lambda s: None)
    assert c.maybe_refresh(now=datetime(2026, 12, 3, 8)) is True
    text = env.read_text()
    assert "IG_ACCESS_TOKEN=new-token" in text and "IG_TOKEN_EXPIRES_AT=2027-02-01T08:00:00" in text
    # not again within 24h
    assert c.maybe_refresh(now=datetime(2026, 12, 3, 20)) is False


def test_brand_new_token_refresh_rejected_is_ok(env):
    fake = FakeIG()
    fake.refresh_status = 400
    c = InstagramClient(transport=httpx.MockTransport(fake.handler), sleep=lambda s: None)
    assert c.maybe_refresh(now=datetime(2026, 12, 3)) is False


def test_expired_token_clear_error(env, monkeypatch):
    monkeypatch.setenv("IG_TOKEN_EXPIRES_AT", "2026-11-01T00:00:00")
    monkeypatch.setenv("IG_TOKEN_REFRESHED_AT", "2026-09-01T00:00:00")
    c = InstagramClient(transport=httpx.MockTransport(FakeIG().handler), sleep=lambda s: None)
    with pytest.raises(RuntimeError, match="make auth-instagram"):
        c.maybe_refresh(now=datetime(2026, 12, 3))


def test_is_reel():
    assert is_reel({"media_type": "VIDEO"})
    assert not is_reel({"media_type": "IMAGE"})
    assert is_reel({"media_type": "VIDEO", "media_product_type": "REELS"})
    assert not is_reel({"media_type": "VIDEO", "media_product_type": "FEED"})


def test_unified_login_uses_facebook_host_and_no_refresh(session, env, monkeypatch):
    monkeypatch.setenv("IG_LOGIN", "unified")
    fake = FakeIG()
    ctx = SyncContext(today=TODAY)
    make(fake).sync(session, ctx)
    assert fake.hosts == {"graph.facebook.com"}
    assert not any(p.endswith("/refresh_access_token") for p, _ in fake.calls)
    media_fields = [q["fields"] for p, q in fake.calls if p.endswith("/media")]
    assert media_fields and all("media_product_type" not in f for f in media_fields)
    posts = {p.platform_video_id: p for p in session.query(Post)}
    assert set(posts) == {"r1", "r2"}
    assert posts["r1"].snapshots[0].avg_view_duration_s == pytest.approx(6.4)


def test_unified_login_expired_token_errors(session, env, monkeypatch):
    monkeypatch.setenv("IG_LOGIN", "unified")
    monkeypatch.setenv("IG_TOKEN_EXPIRES_AT", "2026-01-01T00:00:00")
    with pytest.raises(RuntimeError, match="expired"):
        make(FakeIG()).sync(session, SyncContext(today=TODAY))


def test_unified_assigned_accounts(env, monkeypatch):
    monkeypatch.setenv("IG_LOGIN", "unified")
    seen = []

    def handler(req):
        seen.append(str(req.url))
        return httpx.Response(200, json={"data": [{"id": "1784", "username": "me"}]})

    c = InstagramClient(transport=httpx.MockTransport(handler), sleep=lambda s: None)
    assert c.assigned_accounts() == [{"id": "1784", "username": "me"}]
    assert seen[0].startswith("https://graph.facebook.com/v26.0/me/assigned_instagram_accounts")


def test_request_logs_never_include_tokens(session, env, caplog):
    import logging
    caplog.set_level(logging.INFO)
    make(FakeIG()).sync(session, SyncContext(today=TODAY))
    assert "tok" not in "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("http"))
    assert logging.getLogger("httpx").level >= logging.WARNING
