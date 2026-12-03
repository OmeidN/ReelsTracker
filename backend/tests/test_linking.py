from datetime import datetime

from app.models import ContentItem, Post
from app.services.linking import link_post, set_manual_duration, suggest_links, text_similarity
from app.services.snapshots import upsert_snapshot


def P(session, platform, vid, title, when, dur=None):
    p = Post(platform=platform, platform_video_id=vid, title=title, published_at=when, duration_s=dur,
             duration_source="api" if dur else None)
    session.add(p)
    session.flush()
    return p


def test_text_similarity_ignores_hashtags_and_emoji():
    assert text_similarity("Ep 3 – The Rake 🍂 #shorts #fyp", "ep 3 the rake") > 0.9
    assert text_similarity("cooking pasta", "the rake") < 0.4


def test_suggests_same_video_across_platforms(session):
    t = datetime(2026, 11, 1, 18)
    yt = P(session, "youtube", "y", "Ep 3 - The Rake #shorts", t, 41)
    tt = P(session, "tiktok", "t", "Ep 3 the rake 🍂 #fyp", datetime(2026, 11, 2, 9), 41)
    P(session, "instagram", "i", "Totally different reel", datetime(2026, 11, 8, 9))
    sugg = suggest_links(session)
    pairs = {(s.post_id, s.target_id) for s in sugg if s.target_kind == "post"}
    assert (yt.id, tt.id) in pairs and (tt.id, yt.id) in pairs
    assert all(s.score >= 0.35 for s in sugg)


def test_outside_48h_not_suggested(session):
    P(session, "youtube", "y", "Ep 3 - The Rake", datetime(2026, 11, 1), 41)
    P(session, "tiktok", "t", "Ep 3 - The Rake", datetime(2026, 11, 5), 41)
    assert suggest_links(session) == []


def test_suggests_existing_content_item_missing_platform(session):
    item = ContentItem(name="Ep 3 - The Rake")
    session.add(item)
    yt = P(session, "youtube", "y", "Ep 3 - The Rake", datetime(2026, 11, 1), 41)
    link_post(session, yt, item)
    ig = P(session, "instagram", "i", "The Rake (ep 3)", datetime(2026, 11, 1, 20))
    sugg = [s for s in suggest_links(session) if s.post_id == ig.id]
    assert sugg[0].target_kind == "content_item" and sugg[0].target_id == item.id


def test_link_copies_duration_and_unlink_clears_it(session):
    item = ContentItem(name="x")
    session.add(item)
    yt = P(session, "youtube", "y", "x", datetime(2026, 11, 1), 30)
    ig = P(session, "instagram", "i", "x", datetime(2026, 11, 1))
    upsert_snapshot(session, ig, datetime(2026, 11, 2).date(), views_lifetime=5, avg_view_duration_s=15)
    link_post(session, yt, item)
    link_post(session, ig, item)
    assert ig.duration_s == 30 and ig.duration_source == "linked"
    assert ig.snapshots[0].avg_pct_watched == 0.5
    link_post(session, ig, None)
    assert ig.duration_s is None and ig.duration_source is None


def test_manual_duration_wins(session):
    item = ContentItem(name="x")
    session.add(item)
    yt = P(session, "youtube", "y", "x", datetime(2026, 11, 1), 30)
    ig = P(session, "instagram", "i", "x", datetime(2026, 11, 1))
    link_post(session, yt, item)
    link_post(session, ig, item)
    set_manual_duration(ig, 31.5)
    assert ig.duration_s == 31.5 and ig.duration_source == "manual"
