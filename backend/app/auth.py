"""Run a platform's OAuth flow locally and store tokens in .env.

    python -m app.auth youtube
    python -m app.auth instagram
    python -m app.auth tiktok
"""
from __future__ import annotations

import sys


def main() -> None:
    plat = sys.argv[1] if len(sys.argv) > 1 else ""
    if plat == "youtube":
        from .platforms.youtube import authorize
    elif plat == "instagram":
        from .platforms.instagram import authorize
    elif plat == "tiktok":
        from . import env_store

        mode = (env_store.get("TIKTOK_API", "display") or "display").lower()
        if mode == "scrape":
            raise SystemExit("TIKTOK_API=scrape needs no login; just set TIKTOK_USERNAME in .env and run make sync")
        if mode == "business":
            from .platforms.tiktok import authorize
        else:
            from .platforms.tiktok_display import authorize
    else:
        raise SystemExit("usage: python -m app.auth youtube|instagram|tiktok")
    authorize()


if __name__ == "__main__":
    main()
