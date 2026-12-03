"""Common interface for platform clients. Each platform module (added in later stages:
YouTube, then Instagram, then TikTok) implements PlatformSync."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from sqlalchemy.orm import Session


@dataclass
class SyncContext:
    """Shared across one sync run so a video/day is never fetched twice."""

    today: date
    fetched: set[tuple[str, str, date]] = field(default_factory=set)
    written: int = 0
    notes: list[str] = field(default_factory=list)

    def claim(self, platform: str, video_id: str, day: date) -> bool:
        key = (platform, video_id, day)
        if key in self.fetched:
            return False
        self.fetched.add(key)
        return True


class PlatformSync:
    name: str = ""

    def is_configured(self) -> tuple[bool, str]:
        """(ready, reason) — e.g. (False, "YOUTUBE_REFRESH_TOKEN missing; run make auth-youtube")."""
        raise NotImplementedError

    def sync(self, session: Session, ctx: SyncContext) -> None:
        raise NotImplementedError
