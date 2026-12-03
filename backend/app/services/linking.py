"""Linking posts into content items, link suggestions, and duration fallback."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher

from sqlalchemy.orm import Session

from .. import config
from ..models import ContentItem, Post
from .snapshots import recompute_post

# Sources whose duration is trustworthy enough to copy onto a sibling post.
_PRIMARY_DURATION = ("api", "manual", "import")
_DURATION_PREFERENCE = ("youtube", "tiktok", "instagram")


def link_post(session: Session, post: Post, content_item: ContentItem | None) -> None:
    old_item = post.content_item
    post.content_item = content_item
    session.flush()
    if old_item is not None and old_item is not content_item:
        resolve_linked_durations(old_item)
        if post.duration_source == "linked":
            post.duration_s = None
            post.duration_source = None
            recompute_post(post)
    if content_item is not None:
        resolve_linked_durations(content_item)


def resolve_linked_durations(item: ContentItem) -> None:
    """Posts without their own length (Instagram's API doesn't return one) take it from
    a sibling post of the same content item. Manual entries always win."""
    donors = [p for p in item.posts if p.duration_s and p.duration_source in _PRIMARY_DURATION]
    donors.sort(key=lambda p: _DURATION_PREFERENCE.index(p.platform))
    donor = donors[0] if donors else None
    for p in item.posts:
        if p.duration_source in _PRIMARY_DURATION and p.duration_s:
            continue
        if donor is not None and p is not donor:
            if p.duration_s != donor.duration_s or p.duration_source != "linked":
                p.duration_s = donor.duration_s
                p.duration_source = "linked"
                recompute_post(p)
        elif p.duration_source == "linked":
            p.duration_s = None
            p.duration_source = None
            recompute_post(p)


def set_manual_duration(post: Post, duration_s: float | None) -> None:
    post.duration_s = duration_s
    post.duration_source = "manual" if duration_s else None
    recompute_post(post)
    if post.content_item is not None:
        resolve_linked_durations(post.content_item)


_TAG_RE = re.compile(r"[#@]\w+")
_NON_WORD = re.compile(r"[^\w\s]")


def normalize_text(s: str | None) -> str:
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s)
    s = _TAG_RE.sub(" ", s)
    s = "".join(ch for ch in s if not unicodedata.category(ch).startswith("S"))  # emoji/symbols
    s = _NON_WORD.sub(" ", s.lower())
    return " ".join(s.split())


def text_similarity(a: str | None, b: str | None) -> float:
    na, nb = normalize_text(a), normalize_text(b)
    if not na or not nb:
        return 0.0
    seq = SequenceMatcher(None, na, nb).ratio()
    ta, tb = set(na.split()), set(nb.split())
    jacc = len(ta & tb) / len(ta | tb) if ta | tb else 0.0
    return max(seq, jacc)


def _label(p: Post) -> str:
    return (p.title or p.caption or "").strip()


@dataclass
class Suggestion:
    post_id: int
    target_kind: str  # content_item | post
    target_id: int
    score: float
    hours_apart: float | None
    title_similarity: float


def _score(a: Post, b: Post) -> tuple[float, float | None, float] | None:
    if a.published_at is None or b.published_at is None:
        hours = None
        time_score = 0.0
    else:
        hours = abs((a.published_at - b.published_at).total_seconds()) / 3600
        if hours > config.LINK_WINDOW_HOURS:
            return None
        time_score = 1 - hours / config.LINK_WINDOW_HOURS
    sim = max(text_similarity(_label(a), _label(b)), text_similarity(a.caption, b.caption))
    if hours is None and sim < 0.6:
        return None
    score = 0.5 * time_score + 0.5 * sim if hours is not None else sim * 0.8
    return score, hours, sim


def suggest_links(session: Session, min_score: float = 0.35) -> list[Suggestion]:
    """For every unlinked post, rank (a) existing content items that are missing that
    platform and (b) other unlinked posts on other platforms."""
    posts = session.query(Post).all()
    unlinked = [p for p in posts if p.content_item_id is None]
    items = session.query(ContentItem).all()
    out: list[Suggestion] = []

    for p in unlinked:
        cands: list[Suggestion] = []
        for item in items:
            if any(sib.platform == p.platform for sib in item.posts):
                continue
            best = None
            for sib in item.posts:
                r = _score(p, sib)
                if r and (best is None or r[0] > best[0]):
                    best = r
            name_sim = text_similarity(_label(p), item.name)
            if best is None and name_sim < 0.6:
                continue
            score, hours, sim = best or (name_sim * 0.8, None, name_sim)
            if name_sim > sim:
                score, sim = max(score, 0.5 * score + 0.5 * name_sim), name_sim
            cands.append(Suggestion(p.id, "content_item", item.id, round(score, 3), hours, round(sim, 3)))
        for q in unlinked:
            if q.id == p.id or q.platform == p.platform:
                continue
            r = _score(p, q)
            if r:
                cands.append(Suggestion(p.id, "post", q.id, round(r[0], 3), r[1], round(r[2], 3)))
        cands = [c for c in cands if c.score >= min_score]
        cands.sort(key=lambda c: c.score, reverse=True)
        out.extend(cands[:3])
    return out
