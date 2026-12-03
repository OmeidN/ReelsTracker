from app.env_store import set_many


def test_set_many_updates_and_appends(tmp_path, monkeypatch):
    p = tmp_path / ".env"
    p.write_text("# comment\nA=1\nB=2\n")
    set_many({"B": "3", "C": "4"}, path=p)
    assert p.read_text() == "# comment\nA=1\nB=3\nC=4\n"
    assert oct(p.stat().st_mode)[-3:] == "600"
