"""Sync job.

    python -m app.sync                  # all configured platforms, once
    python -m app.sync youtube tiktok   # just these
    python -m app.sync --schedule       # stay running, sync daily at SYNC_TIME (default 06:00 local)
"""
from __future__ import annotations

import argparse
import logging
import os
import traceback
from datetime import date, datetime

from .config import PLATFORMS
from .db import SessionLocal, init_db
from .models import SyncRun
from .platforms.base import PlatformSync, SyncContext
from .units import utcnow

log = logging.getLogger("reelstracker.sync")


def registry() -> dict[str, PlatformSync]:
    """Platform clients that exist so far. Filled in stage by stage."""
    from .platforms.instagram import InstagramSync
    from .platforms.youtube import YouTubeSync

    out: dict[str, PlatformSync] = {"youtube": YouTubeSync(), "tiktok": tiktok_sync(), "instagram": InstagramSync()}
    return out


def tiktok_sync() -> PlatformSync:
    """TIKTOK_API=display (default, views only), business (needs verification) or scrape (no app)."""
    from . import env_store

    mode = (env_store.get("TIKTOK_API", "display") or "display").lower()
    if mode == "scrape":
        from .platforms.tiktok_scrape import TikTokScrapeSync
        return TikTokScrapeSync()
    if mode == "business":
        from .platforms.tiktok import TikTokSync
        return TikTokSync()
    from .platforms.tiktok_display import TikTokDisplaySync
    return TikTokDisplaySync()


def run_sync(platforms: list[str] | None = None) -> dict[str, str]:
    init_db()
    ctx = SyncContext(today=date.today())
    reg = registry()
    results: dict[str, str] = {}
    for plat in platforms or list(PLATFORMS):
        client = reg.get(plat)
        with SessionLocal() as session:
            run = SyncRun(platform=plat, kind="api", started_at=utcnow())
            session.add(run)
            session.commit()
            if client is None:
                ok, reason = False, "API client not built yet; use the importer for now"
            else:
                ok, reason = client.is_configured()
            if not ok:
                run.status, run.detail = "skipped", reason
            else:
                try:
                    before = ctx.written
                    client.sync(session, ctx)
                    run.status = "ok"
                    run.detail = f"{ctx.written - before} snapshots written"
                    if ctx.notes:
                        run.detail += "; " + "; ".join(ctx.notes[-5:])
                    ctx.notes.clear()
                except Exception as e:  # noqa: BLE001
                    session.rollback()
                    run.status, run.detail = "error", f"{type(e).__name__}: {e}"
                    log.error("%s sync failed\n%s", plat, traceback.format_exc())
            run.finished_at = utcnow()
            session.merge(run)
            session.commit()
            results[plat] = f"{run.status}: {run.detail}"
            log.info("%s -> %s", plat, results[plat])
    return results


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("platforms", nargs="*", choices=list(PLATFORMS))
    ap.add_argument("--schedule", action="store_true", help="run daily at SYNC_TIME (HH:MM, local)")
    args = ap.parse_args()
    if not args.schedule:
        for plat, res in run_sync(args.platforms or None).items():
            print(f"{plat:10s} {res}")
        return

    from apscheduler.schedulers.blocking import BlockingScheduler

    hh, mm = os.getenv("SYNC_TIME", "06:00").split(":")
    sched = BlockingScheduler()
    sched.add_job(run_sync, "cron", hour=int(hh), minute=int(mm), max_instances=1, coalesce=True,
                  misfire_grace_time=6 * 3600)
    log.info("Scheduled daily sync at %s:%s (Ctrl+C to stop)", hh, mm)
    sched.start()


if __name__ == "__main__":
    main()
