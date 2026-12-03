from datetime import date

import pandas as pd
import pytest

from app.models import ContentItem, Post, Snapshot, SyncRun
from app.services.importer import import_table, map_columns, read_table
from app.services.snapshots import upsert_snapshot


def df(rows):
    return pd.DataFrame(rows, dtype=object)


def test_tiktok_studio_style_export(session):
    data = df([
        {"Video ID": "7301", "Date": "2026-11-01", "Title": "Ep 3 - The Rake", "Duration": "0:30",
         "Video views": "1,000", "Average time watched": "12.5", "Watched full video (%)": "20.5%"},
        {"Video ID": "7301", "Date": "2026-11-02", "Title": "Ep 3 - The Rake", "Duration": "0:30",
         "Video views": "1,800", "Average time watched": "13", "Watched full video (%)": "21"},
    ])
    res = import_table(session, data, platform="tiktok", filename="tt.csv")
    assert res.errors == []
    assert res.created_posts == 1 and res.created == 2
    post = session.query(Post).one()
    assert post.platform == "tiktok" and post.duration_s == 30 and post.duration_source == "import"
    s1, s2 = post.snapshots
    assert s1.is_baseline and s1.source == "import" and s1.import_file == "tt.csv"
    assert s2.views_delta == 800
    assert s1.completion_rate == pytest.approx(0.205)
    assert s2.completion_rate == pytest.approx(0.21)  # header says %, value without % sign
    assert s2.avg_pct_watched == pytest.approx(13 / 30)
    assert session.query(SyncRun).filter_by(kind="import", platform="tiktok").count() == 1


def test_ratio_columns_and_ms(session):
    data = df([{"platform": "IG", "media_id": "1789", "captured_on": "2026-11-05", "views": 300,
                "avg_watch_time_ms": 6400, "reels_skip_rate": 0.42}])
    res = import_table(session, data)
    assert res.errors == []
    s = session.query(Snapshot).one()
    assert s.avg_view_duration_s == pytest.approx(6.4)
    assert s.skip_rate == pytest.approx(0.42)
    assert s.avg_pct_watched is None  # IG has no length yet: no stand-in


def test_youtube_pct_and_daily_views(session):
    data = df([
        {"platform": "youtube", "video_id": "abc", "date": "2026-11-01", "views_daily": 50,
         "average_view_percentage (%)": 112.0, "avg_view_duration": 33.6, "duration": 30},
    ])
    import_table(session, data)
    s = session.query(Snapshot).one()
    assert s.avg_pct_watched == pytest.approx(1.12)  # not capped
    assert s.views_delta == 50 and not s.is_baseline


def test_row_errors_reported_and_others_imported(session):
    data = df([
        {"platform": "myspace", "video_id": "x", "views": 1},
        {"platform": "tiktok", "video_id": "", "views": 1},
        {"platform": "tiktok", "video_id": "ok", "views": "abc"},
        {"platform": "tiktok", "video_id": "good", "views": 5},
    ])
    res = import_table(session, data, default_date=date(2026, 11, 1))
    assert len(res.errors) == 3
    assert res.errors[0].startswith("line 2")
    assert session.query(Snapshot).count() == 1


def test_missing_platform_or_id(session):
    assert import_table(session, df([{"video_id": "1", "views": 1}])).errors
    assert import_table(session, df([{"platform": "tiktok", "views": 1}])).errors


def test_import_skips_api_rows(session):
    p = Post(platform="tiktok", platform_video_id="v1")
    session.add(p)
    session.flush()
    upsert_snapshot(session, p, date(2026, 11, 1), views_lifetime=100, source="api")
    res = import_table(session, df([{"platform": "tiktok", "video_id": "v1", "date": "2026-11-01",
                                     "views": 999}]))
    assert res.skipped == 1
    assert p.snapshots[0].views_lifetime == 100


def test_content_item_column_links_and_fills_ig_duration(session):
    data = df([
        {"platform": "youtube", "video_id": "yt1", "duration": 41, "content_item": "Ep 3 - The Rake",
         "date": "2026-11-01", "views": 10, "avg_view_duration": 20},
        {"platform": "instagram", "video_id": "ig1", "content_item": "Ep 3 - The Rake",
         "date": "2026-11-01", "views": 10, "avg_view_duration": 20.5},
    ])
    res = import_table(session, data)
    assert res.errors == []
    item = session.query(ContentItem).one()
    ig = session.query(Post).filter_by(platform="instagram").one()
    assert ig.content_item_id == item.id
    assert ig.duration_s == 41 and ig.duration_source == "linked"
    assert ig.snapshots[0].avg_pct_watched == pytest.approx(20.5 / 41)


def test_excel_float_ids_and_xlsx_roundtrip(session, tmp_path):
    path = tmp_path / "export.xlsx"
    pd.DataFrame([{"Platform": "TikTok", "Item ID": 7301234567, "Date": "2026-11-01", "Views": 12}]).to_excel(
        path, index=False)
    t = read_table(path)
    res = import_table(session, t, filename="export.xlsx")
    assert res.errors == []
    assert session.query(Post).one().platform_video_id == "7301234567"


def test_csv_reader_handles_bom_and_tabs():
    t = read_table("﻿platform\tvideo_id\tviews\ntiktok\t1\t5\n".encode(), "x.tsv")
    assert list(t.columns) == ["platform", "video_id", "views"]


def test_map_columns_detects_percent_and_ms():
    cols = map_columns(["Average view percentage (%)", "avg_watch_time_ms", "Reels skip rate"])
    assert cols["avg_pct_watched"].is_percent
    assert cols["avg_view_duration"].is_ms
    assert not cols["skip_rate"].is_percent


@pytest.mark.parametrize("name", ["tiktok_studio_example.csv", "generic_template.csv"])
def test_sample_files_import_cleanly(session, name):
    from pathlib import Path

    from app.services.importer import import_file

    path = Path(__file__).resolve().parents[2] / "samples" / name
    res = import_file(session, path, platform="tiktok" if name.startswith("tiktok") else None)
    assert res.errors == [] and res.unmapped_columns == []
    assert res.created > 0
