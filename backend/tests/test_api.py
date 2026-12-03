from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.db import get_session
from app.main import app
from app.seed import seed


@pytest.fixture
def client(engine):
    SessionT = sessionmaker(bind=engine, expire_on_commit=False)
    with SessionT() as s:
        seed(s, today=date(2026, 12, 3))

    def _get():
        with SessionT() as s:
            yield s

    app.dependency_overrides[get_session] = _get
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_overview_and_content(client):
    r = client.get("/api/overview?range=all").json()
    assert set(r["platforms"]) == {"youtube", "tiktok", "instagram"}
    assert r["total_views"] > 0
    items = client.get("/api/content").json()
    assert len(items["items"]) == 8 and items["unlinked_posts"] == 2
    row = items["items"][0]
    assert {"youtube", "tiktok"} <= set(row["platforms"])
    assert client.get("/api/overview?range=bad").status_code == 400


def test_detail_has_curve_and_estimated_gap_points(client):
    item_id = client.get("/api/content").json()["items"][-1]["id"]
    d = client.get(f"/api/content/{item_id}").json()
    yt = next(p for p in d["posts"] if p["platform"] == "youtube")
    assert len(yt["retention_curve"]["points"]) == 100
    tt = next(p for p in d["posts"] if p["platform"] == "tiktok")
    assert any(pt["estimated"] for pt in tt["daily_views"])
    ig = next(p for p in d["posts"] if p["platform"] == "instagram")
    assert ig["duration_source"] == "linked"
    assert ig["snapshots"][0]["is_baseline"]


def test_link_flow(client):
    before = client.get("/api/content").json()
    assert len(before["unlinked_rows"]) == before["unlinked_posts"] == 2
    row = before["unlinked_rows"][0]
    assert row["id"] is None and row["post_id"] and len(row["platforms"]) == 1
    sugg = client.get("/api/link-suggestions").json()
    assert sugg, "seed has two unlinked posts that should match each other"
    s = sugg[0]
    ids = [s["post"]["id"], s["target"]["id"]]
    r = client.post("/api/content", json={"name": "Ep 9 – Leaf Vacuum", "post_ids": ids})
    assert r.status_code == 200
    after = client.get("/api/content").json()
    assert after["unlinked_posts"] == 0 and after["unlinked_rows"] == []
    ig = client.get(f"/api/posts/{ids[1] if s['target']['platform'] == 'instagram' else ids[0]}").json()
    assert ig["duration_source"] == "linked" and ig["duration_s"] == 27.0


def test_import_endpoint(client):
    csv = "platform,video_id,date,views,avg_view_duration\ntiktok,new1,2026-12-01,10,5\n"
    r = client.post("/api/import", files={"file": ("x.csv", csv, "text/csv")}).json()
    assert r["created"] == 1 and r["errors"] == []
