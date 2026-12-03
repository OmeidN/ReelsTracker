"""Settings loaded from the environment (.env at the repo root, gitignored)."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = REPO_ROOT / ".env"
load_dotenv(ENV_PATH)

DB_PATH = Path(os.getenv("REELS_DB", REPO_ROOT / "data" / "reels.db"))
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DB_PATH}")

PLATFORMS = ("youtube", "tiktok", "instagram")

# How many trailing days YouTube is re-fetched on every sync (its data lags ~2-3 days).
YOUTUBE_REFETCH_DAYS = int(os.getenv("YOUTUBE_REFETCH_DAYS", "3"))

# Max hours between publish times for two posts to be suggested as the same content item.
LINK_WINDOW_HOURS = float(os.getenv("LINK_WINDOW_HOURS", "48"))
