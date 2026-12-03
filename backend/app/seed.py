"""Fake data so the dashboard works before any API is connected.

    python -m app.seed            # wipes data/reels.db and fills it
"""
from __future__ import annotations

import math
import random
from datetime import date, datetime, time, timedelta

from sqlalchemy.orm import Session

from .db import Base, SessionLocal, engine, init_db
from .models import ContentItem, Post, RetentionCurve, SyncRun
from .units import utcnow
from .services.linking import link_post
from .services.snapshots import recompute_post, upsert_snapshot

EPISODES = [
    ("Ep 1 – The Leaf Blower", 34),
    ("Ep 2 – Gutter Day", 28),
    ("Ep 3 – The Rake", 41),
    ("Ep 4 – Mulch Wars", 22),
    ("Ep 5 – First Frost", 37),
    ("Ep 6 – The Shed", 46),
    ("Ep 7 – Pumpkin Problem", 19),
    ("Ep 8 – Snow Shovel", 31),
]

# Platform "personalities" so the comparison has something to show.
PROFILE = {
    "youtube": {"reach": 1.0, "retention": 0.78, "decay": 0.80},
    "tiktok": {"reach": 1.6, "retention": 0.66, "decay": 0.72},
    "instagram": {"reach": 0.7, "retention": 0.84, "decay": 0.86},
}


def _curve(duration: float, rng: random.Random) -> list[tuple[float, float, float]]:
    """Plausible Shorts retention curve: early drop, plateau, rewatch bump near the start."""
    pts = []
    hook = rng.uniform(0.55, 0.8)
    for i in range(1, 101):
        x = i / 100
        base = hook + (1.05 - hook) * math.exp(-x * 18)  # steep first seconds
        base *= 1 - 0.35 * x  # gradual decline
        base += 0.08 * math.exp(-((x - 0.05) ** 2) / 0.002)  # loop/rewatch bump
        base += rng.uniform(-0.015, 0.015)
        rel = min(max(0.5 + (base - 0.6) * 0.8 + rng.uniform(-0.05, 0.05), 0), 1)
        pts.append((round(x, 2), round(base, 4), round(rel, 3)))
    return pts


def seed(session: Session, today: date | None = None, rng_seed: int = 7) -> None:
    rng = random.Random(rng_seed)
    today = today or date.today()
    ig_connected_on = today - timedelta(days=20)  # IG data starts later: first IG row = baseline
    tiktok_missed = {today - timedelta(days=d) for d in (5, 6, 7)}  # 3 missed TikTok syncs

    for n, (name, length) in enumerate(EPISODES):
        published = today - timedelta(days=52 - n * 6)
        item = ContentItem(name=name, notes="Seed data" if n == 0 else None)
        session.add(item)
        session.flush()
        quality = rng.uniform(0.75, 1.25)

        for plat, prof in PROFILE.items():
            if plat == "instagram" and n == 5:
                continue  # one item never posted on IG
            pub_dt = datetime.combine(published, time(17, 0)) + timedelta(hours=rng.uniform(0, 30))
            p = Post(
                platform=plat,
                platform_video_id=f"{plat[:2]}-{1000 + n}",
                title=f"{name} #shorts" if plat == "youtube" else None,
                caption=f"{name.split('–')[1].strip()} 🍂 #fyp #yardwork" if plat != "youtube" else None,
                published_at=pub_dt,
                duration_s=None if plat == "instagram" else float(length) + (0.001 if plat == "tiktok" else 0),
                duration_source=None if plat == "instagram" else "api",
            )
            session.add(p)
            session.flush()
            link_post(session, p, item)

            day0_views = 4000 * prof["reach"] * quality
            lifetime = 0
            day = pub_dt.date()
            while day <= today:
                age = (day - pub_dt.date()).days
                # a second wave for one video to show "reaching wider audiences"
                wave = 2.5 if (n == 2 and 9 <= age <= 13) else 1.0
                daily = int(day0_views * (prof["decay"] ** age) * wave * rng.uniform(0.85, 1.15)) + rng.randint(0, 15)
                lifetime += daily
                ret = prof["retention"] * quality ** 0.3
                drift = 1 + 0.08 * math.tanh((age - 5) / 4) * (1 if plat != "tiktok" else -1)
                avg_dur = length * ret * drift * rng.uniform(0.97, 1.03)
                if plat == "youtube":
                    upsert_snapshot(
                        session, p, day, views_daily=daily, avg_view_duration_s=round(avg_dur, 1),
                        avg_pct_watched_reported=round(avg_dur / length, 4),
                        extras={"engaged_views": int(daily * rng.uniform(0.7, 0.8))}, recompute=False,
                    )
                elif plat == "tiktok":
                    if day not in tiktok_missed:
                        upsert_snapshot(
                            session, p, day, views_lifetime=lifetime, avg_view_duration_s=round(avg_dur, 3),
                            completion_rate=round(min(0.95, 0.18 * ret * drift * rng.uniform(0.95, 1.05) * 1.6), 4),
                            extras={"reach": int(lifetime * 0.8), "total_time_watched_s": round(lifetime * avg_dur)},
                            source="import" if age < 3 and n < 2 else "api",
                            import_file="tiktok_studio_export.csv" if age < 3 and n < 2 else None,
                            recompute=False,
                        )
                else:
                    if day >= ig_connected_on:
                        upsert_snapshot(
                            session, p, day, views_lifetime=lifetime, avg_view_duration_s=round(avg_dur, 2),
                            skip_rate=round(max(0.05, 0.55 - 0.3 * ret * rng.uniform(0.95, 1.05)), 4),
                            recompute=False,
                        )
                day += timedelta(days=1)
            recompute_post(p)

            if plat == "youtube":
                for x, awr, rel in _curve(length, rng):
                    session.add(RetentionCurve(post_id=p.id, captured_on=today, elapsed_ratio=x,
                                               audience_watch_ratio=awr, relative_performance=rel))
            elif plat == "tiktok":
                # TikTok's video_view_retention: one point per second, no relative score.
                pts = _curve(length, rng)
                for sec in range(0, int(length) + 1):
                    x = round(min(sec / length, 1.0), 4)
                    awr = pts[max(0, min(99, int(x * 100) - 1))][1] * 0.88
                    session.add(RetentionCurve(post_id=p.id, captured_on=today, elapsed_ratio=x,
                                               audience_watch_ratio=round(awr, 4), relative_performance=None))

    # Two fresh, unlinked posts so the link-suggestion UI has something to suggest.
    fresh = datetime.combine(today - timedelta(days=2), time(18, 30))
    for plat, vid, cap, delay in (("tiktok", "ti-2000", "Leaf Vacuum Disaster 😂 #fyp", 3),
                                  ("instagram", "in-2000", "leaf vacuum disaster (ep 9) #reels", 20)):
        p = Post(platform=plat, platform_video_id=vid, caption=cap, published_at=fresh + timedelta(hours=delay),
                 duration_s=27.0 if plat == "tiktok" else None, duration_source="api" if plat == "tiktok" else None)
        session.add(p)
        session.flush()
        upsert_snapshot(session, p, today - timedelta(days=1), views_lifetime=2100, avg_view_duration_s=15.2,
                        completion_rate=0.21 if plat == "tiktok" else None,
                        skip_rate=0.31 if plat == "instagram" else None)
        upsert_snapshot(session, p, today, views_lifetime=3900, avg_view_duration_s=15.9,
                        completion_rate=0.22 if plat == "tiktok" else None,
                        skip_rate=0.30 if plat == "instagram" else None)

    now = utcnow()
    for plat in PROFILE:
        session.add(SyncRun(platform=plat, kind="api", started_at=now - timedelta(hours=3, minutes=2),
                            finished_at=now - timedelta(hours=3), status="ok", detail="seed data"))
    session.add(SyncRun(platform="tiktok", kind="import", started_at=now - timedelta(days=40),
                        finished_at=now - timedelta(days=40), status="ok", detail="seed data"))
    session.commit()


def main() -> None:
    Base.metadata.drop_all(engine)
    init_db()
    with SessionLocal() as s:
        seed(s)
    print("Seeded data/reels.db")


if __name__ == "__main__":
    main()
