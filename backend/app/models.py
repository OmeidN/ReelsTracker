"""Database schema.

Conventions: every duration is seconds (float), every rate is a 0-1 float
(avg_pct_watched may exceed 1.0 because loops/replays count). Conversion
happens at the edges (platform clients, importer, UI).
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


class ContentItem(Base):
    __tablename__ = "content_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    posts: Mapped[list[Post]] = relationship(back_populates="content_item")


class Post(Base):
    __tablename__ = "posts"
    __table_args__ = (UniqueConstraint("platform", "platform_video_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(String(20), index=True)  # youtube | tiktok | instagram
    platform_video_id: Mapped[str] = mapped_column(String(100))
    content_item_id: Mapped[int | None] = mapped_column(
        ForeignKey("content_items.id", ondelete="SET NULL"), index=True
    )
    title: Mapped[str | None] = mapped_column(String(500))
    caption: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime)
    duration_s: Mapped[float | None] = mapped_column(Float)
    # api | linked (copied from a sibling post of the same content item) | manual | import
    duration_source: Mapped[str | None] = mapped_column(String(10))

    content_item: Mapped[ContentItem | None] = relationship(back_populates="posts")
    snapshots: Mapped[list[Snapshot]] = relationship(
        back_populates="post", cascade="all, delete-orphan", order_by="Snapshot.captured_on"
    )


class Snapshot(Base):
    """One row per post per captured day."""

    __tablename__ = "snapshots"
    __table_args__ = (UniqueConstraint("post_id", "captured_on"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), index=True)
    captured_on: Mapped[date] = mapped_column(Date)

    views_lifetime: Mapped[int | None] = mapped_column(Integer)
    views_delta: Mapped[int | None] = mapped_column(Integer)
    # "reported": the platform gave a per-day number (YouTube).
    # "derived": views_lifetime minus the previous snapshot's (TikTok, Instagram).
    # None: no delta (baseline or no views).
    delta_source: Mapped[str | None] = mapped_column(String(10))
    # Days covered by views_delta (1 normally, >1 after missed syncs).
    gap_days: Mapped[int | None] = mapped_column(Integer)
    is_baseline: Mapped[bool] = mapped_column(Boolean, default=False)

    avg_view_duration_s: Mapped[float | None] = mapped_column(Float)
    avg_pct_watched: Mapped[float | None] = mapped_column(Float)  # not capped at 1.0
    completion_rate: Mapped[float | None] = mapped_column(Float)  # TikTok full_video_watched_rate
    skip_rate: Mapped[float | None] = mapped_column(Float)  # Instagram reels_skip_rate

    source: Mapped[str] = mapped_column(String(10), default="api")  # api | import | seed
    import_file: Mapped[str | None] = mapped_column(String(300))
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    post: Mapped[Post] = relationship(back_populates="snapshots")
    extras: Mapped[list[SnapshotMetric]] = relationship(
        back_populates="snapshot", cascade="all, delete-orphan"
    )


class Metric(Base):
    """Registry of metrics stored in snapshot_metrics (add rows here to track new metrics)."""

    __tablename__ = "metrics"

    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    label: Mapped[str] = mapped_column(String(100))
    unit: Mapped[str] = mapped_column(String(20))  # count | seconds | ratio
    kind: Mapped[str] = mapped_column(String(10))  # count (gets deltas) | average (stored as-is)


class SnapshotMetric(Base):
    __tablename__ = "snapshot_metrics"
    __table_args__ = (UniqueConstraint("snapshot_id", "metric_key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    snapshot_id: Mapped[int] = mapped_column(ForeignKey("snapshots.id", ondelete="CASCADE"), index=True)
    metric_key: Mapped[str] = mapped_column(ForeignKey("metrics.key"))
    value: Mapped[float | None] = mapped_column(Float)

    snapshot: Mapped[Snapshot] = relationship(back_populates="extras")


class RetentionCurve(Base):
    __tablename__ = "retention_curves"
    __table_args__ = (UniqueConstraint("post_id", "captured_on", "elapsed_ratio"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    post_id: Mapped[int] = mapped_column(ForeignKey("posts.id", ondelete="CASCADE"), index=True)
    captured_on: Mapped[date] = mapped_column(Date)
    elapsed_ratio: Mapped[float] = mapped_column(Float)
    audience_watch_ratio: Mapped[float | None] = mapped_column(Float)
    relative_performance: Mapped[float | None] = mapped_column(Float)


class SyncRun(Base):
    __tablename__ = "sync_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(String(20), index=True)
    kind: Mapped[str] = mapped_column(String(10), default="api")  # api | import
    started_at: Mapped[datetime] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(10), default="running")  # running | ok | error | skipped
    detail: Mapped[str | None] = mapped_column(Text)
