"""Unit normalization. Inside the app: seconds and 0-1 ratios. Convert only here."""
from __future__ import annotations

import math
import re
from datetime import date, datetime, timezone


def _is_missing(v) -> bool:
    if v is None:
        return True
    if isinstance(v, float) and math.isnan(v):
        return True
    if isinstance(v, str) and v.strip().lower() in {"", "-", "--", "n/a", "na", "nan", "none", "null"}:
        return True
    try:
        import pandas as pd

        if v is pd.NaT or (not isinstance(v, (str, bytes)) and pd.isna(v)):
            return True
    except (TypeError, ValueError, ImportError):
        pass
    return False


def to_float(v) -> float | None:
    if _is_missing(v):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "")
    return float(s)


def to_int(v) -> int | None:
    f = to_float(v)
    return None if f is None else int(round(f))


def ms_to_s(ms) -> float | None:
    f = to_float(ms)
    return None if f is None else f / 1000.0


def pct_to_ratio(pct) -> float | None:
    """45 (percent) -> 0.45. Not capped: 130 -> 1.3."""
    f = to_float(pct)
    return None if f is None else f / 100.0


def parse_rate(v, *, is_percent: bool) -> float | None:
    """Parse a rate into a 0-1 float.

    A trailing '%' always means percent. Otherwise the caller says which scale the
    column uses (from the column header or the platform's documented unit); we
    never guess from the magnitude, because % watched can legitimately exceed 100%.
    """
    if _is_missing(v):
        return None
    if isinstance(v, str) and v.strip().endswith("%"):
        return pct_to_ratio(v.strip().rstrip("%"))
    f = to_float(v)
    return f / 100.0 if is_percent else f


_DUR_RE = re.compile(
    r"^\s*(?:(?P<h>\d+)\s*h)?\s*(?:(?P<m>\d+)\s*m(?:in)?)?\s*(?:(?P<s>\d+(?:\.\d+)?)\s*s(?:ec)?)?\s*$", re.I
)


def parse_duration(v, *, unit: str = "s") -> float | None:
    """Parse a duration into seconds.

    Accepts numbers (in `unit`: "s" or "ms"), "mm:ss", "h:mm:ss", "1m 5s", "45s",
    and ISO-8601 durations such as "PT1M5S" (YouTube Data API contentDetails.duration).
    """
    if _is_missing(v):
        return None
    if isinstance(v, (int, float)):
        return float(v) / 1000.0 if unit == "ms" else float(v)
    s = str(v).strip()
    if s.upper().startswith("P"):
        return parse_iso8601_duration(s)
    if ":" in s:
        parts = [float(p) for p in s.split(":")]
        secs = 0.0
        for p in parts:
            secs = secs * 60 + p
        return secs
    m = _DUR_RE.match(s)
    if m and any(m.group(g) for g in ("h", "m", "s")):
        return int(m.group("h") or 0) * 3600 + int(m.group("m") or 0) * 60 + float(m.group("s") or 0)
    f = to_float(s)
    return f / 1000.0 if unit == "ms" else f


_ISO_RE = re.compile(r"^P(?:(?P<d>\d+)D)?(?:T(?:(?P<h>\d+)H)?(?:(?P<m>\d+)M)?(?:(?P<s>\d+(?:\.\d+)?)S)?)?$")


def parse_iso8601_duration(s: str) -> float:
    m = _ISO_RE.match(s.strip().upper())
    if not m:
        raise ValueError(f"Not an ISO-8601 duration: {s!r}")
    return (
        int(m.group("d") or 0) * 86400
        + int(m.group("h") or 0) * 3600
        + int(m.group("m") or 0) * 60
        + float(m.group("s") or 0)
    )


def avg_pct_watched(avg_view_duration_s: float | None, duration_s: float | None) -> float | None:
    """avg view duration / video length, as a 0-1 float. Deliberately NOT capped at 1.0:
    loops and replays on Shorts/Reels can push it above 100%."""
    if avg_view_duration_s is None or not duration_s:
        return None
    return avg_view_duration_s / duration_s


def parse_date(v) -> date | None:
    if _is_missing(v):
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    dt = parse_datetime(v)
    return dt.date() if dt else None


def parse_datetime(v) -> datetime | None:
    """Parse to a naive UTC datetime. Accepts ISO strings, datetimes and unix seconds."""
    if _is_missing(v):
        return None
    if hasattr(v, "to_pydatetime"):
        v = v.to_pydatetime()
    if isinstance(v, datetime):
        dt = v
    elif isinstance(v, date):
        dt = datetime(v.year, v.month, v.day)
    elif isinstance(v, (int, float)) or (isinstance(v, str) and v.strip().isdigit()):
        dt = datetime.fromtimestamp(float(v), tz=timezone.utc)
    else:
        s = str(v).strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            import pandas as pd

            dt = pd.to_datetime(s).to_pydatetime()
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def utcnow() -> datetime:
    """Naive UTC now (SQLite stores naive datetimes; everything in the DB is UTC)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)
