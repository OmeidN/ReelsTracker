import pytest

from app.units import (
    avg_pct_watched, ms_to_s, parse_date, parse_datetime, parse_duration, parse_iso8601_duration,
    parse_rate, pct_to_ratio,
)


def test_pct_watched_basic():
    assert avg_pct_watched(15, 30) == pytest.approx(0.5)


def test_pct_watched_not_capped_for_loops():
    # 45s average on a 30s video = viewers looped it
    assert avg_pct_watched(45, 30) == pytest.approx(1.5)


@pytest.mark.parametrize("dur,length", [(None, 30), (10, None), (10, 0)])
def test_pct_watched_missing_inputs(dur, length):
    assert avg_pct_watched(dur, length) is None


def test_pct_to_ratio_not_capped():
    assert pct_to_ratio(45) == pytest.approx(0.45)
    assert pct_to_ratio(130) == pytest.approx(1.3)


def test_ms_to_s():
    assert ms_to_s(4500) == pytest.approx(4.5)
    assert ms_to_s(None) is None


@pytest.mark.parametrize("value,is_percent,expected", [
    ("45%", False, 0.45),
    ("45 %", True, 0.45),
    (45, True, 0.45),
    ("0.45", False, 0.45),
    (0.0395, False, 0.0395),
    ("112.5%", False, 1.125),
    ("", False, None),
    ("-", True, None),
])
def test_parse_rate(value, is_percent, expected):
    out = parse_rate(value, is_percent=is_percent)
    assert out == (pytest.approx(expected) if expected is not None else None)


def test_parse_rate_never_guesses_from_magnitude():
    # a ratio column holding 1.4 stays 1.4 (looped video), not 0.014
    assert parse_rate(1.4, is_percent=False) == pytest.approx(1.4)


@pytest.mark.parametrize("value,unit,expected", [
    (42, "s", 42.0),
    (42000, "ms", 42.0),
    ("0:42", "s", 42.0),
    ("1:02", "s", 62.0),
    ("1:00:05", "s", 3605.0),
    ("1m 5s", "s", 65.0),
    ("45s", "s", 45.0),
    ("20.001", "s", 20.001),
    ("PT1M5S", "s", 65.0),
    ("PT59S", "s", 59.0),
    ("", "s", None),
])
def test_parse_duration(value, unit, expected):
    out = parse_duration(value, unit=unit)
    assert out == (pytest.approx(expected) if expected is not None else None)


def test_iso_duration_invalid():
    with pytest.raises(ValueError):
        parse_iso8601_duration("1 minute")


def test_parse_datetime_variants():
    assert parse_datetime("1628461703").isoformat() == "2021-08-08T22:28:23"
    assert parse_datetime("2026-11-01T10:00:00Z").isoformat() == "2026-11-01T10:00:00"
    assert parse_datetime("2026-11-01T12:00:00+02:00").isoformat() == "2026-11-01T10:00:00"
    assert str(parse_date("2026-11-01")) == "2026-11-01"
