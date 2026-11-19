import pytest
from fastapi.testclient import TestClient

from lostknowledge.importer import import_export
from lostknowledge.pipeline import transcribe as tr
from lostknowledge.web import app as webapp
from lostknowledge.web.app import create_app
from tests.test_media_transcribe import FakeDownload, fake_transcriber, runner
from tests.test_pipeline import FAV_MID, FAV_NEW, FAV_OLD, LIKE_ONLY, FakeFetch, info
from lostknowledge.pipeline.index import IndexStage
from lostknowledge.pipeline.media import MediaStage
from lostknowledge.pipeline.metadata import MetadataStage
from lostknowledge.pipeline.runner import RunConfig, Runner, plan_media
from lostknowledge.pipeline.transcribe import TranscribeStage
from pathlib import Path

CAPTIONS = {
    FAV_NEW: ("Budget travel tips for Japan [part 2] #travel", "wanderer"),
    FAV_MID: ("Best ramen in Tokyo #food", "foodie"),
    FAV_OLD: ("How I learned Python #coding", "devguy"),
    LIKE_ONLY: ("Japanese study routine #japanese", "sensei"),
}


@pytest.fixture
def client(cfg, conn, export_path, monkeypatch):
    import_export(cfg, conn, export_path)
    monkeypatch.setattr(tr, "decode_audio", lambda p: Path(p).stem)
    fetch = FakeFetch({v: info(v, desc=d, author=a) for v, (d, a) in CAPTIONS.items()})
    handlers = [
        MetadataStage(cfg.raw_dir, fetch),
        MediaStage(cfg.home, download=FakeDownload(), probe_fetch=fetch),
        TranscribeStage(cfg.home, transcriber=fake_transcriber({FAV_MID: "the broth simmers for twelve hours"}),
                        model_label="fake/small"),
        IndexStage(),
    ]
    Runner(conn, handlers, RunConfig(base_delay=0), sleep=lambda s: None,
           planner=lambda s: plan_media(conn, ["favorites"]) if s == "media" else 0).run()
    with TestClient(create_app(cfg), base_url="http://localhost") as c:
        yield c


def test_rejects_foreign_host(client):
    r = client.get("/api/status", headers={"host": "evil.example"})
    assert r.status_code == 400


def test_search_ranked_with_highlight_parts(client):
    r = client.get("/api/search", params={"q": "japan"}).json()
    assert r["total"] == 1  # LIKE_ONLY ("Japanese study routine") is a like, not a favorite
    first = next(i for i in r["items"] if i["id"] == FAV_NEW)
    assert {"text": "Japan", "hit": True} in first["snippet"]
    # literal brackets in a caption are plain text, not highlights
    assert any("[part 2]" in p["text"] and not p["hit"] for p in first["snippet"])
    assert first["has_video"] and first["has_thumb"] and first["lists"] == ["favorites", "likes"]


def test_search_transcript_timestamp(client):
    item = client.get("/api/search", params={"q": "broth"}).json()["items"][0]
    assert item["id"] == FAV_MID and item["at_seconds"] == 42.5


def test_only_favorites_are_exposed(client):
    # likes stay in the DB but never reach the web UI, whatever parameters are sent
    assert client.get("/api/search", params={"q": "japanese", "list": "likes"}).json()["total"] == 0
    assert client.get("/api/search", params={"author": "@sensei"}).json()["total"] == 0
    assert client.get(f"/api/videos/{LIKE_ONLY}").status_code == 404
    assert client.get(f"/api/videos/{LIKE_ONLY}/thumb").status_code == 404
    assert "sensei" not in {c["author"] for c in client.get("/api/creators").json()}
    # a video that is both liked and favorited shows only its favorite save
    assert [s["list"] for s in client.get(f"/api/videos/{FAV_NEW}").json()["saves"]] == ["favorites"]


def test_filters_and_paging(client):
    assert client.get("/api/search", params={"q": "", "author": "@foodie"}).json()["total"] == 1
    p1 = client.get("/api/search", params={"limit": 2}).json()
    p2 = client.get("/api/search", params={"limit": 2, "offset": 2}).json()
    assert p1["total"] == 3 and len(p1["items"]) == 2 and len(p2["items"]) == 1
    assert not {i["id"] for i in p1["items"]} & {i["id"] for i in p2["items"]}


def test_browse_is_newest_first(client):
    ids = [i["id"] for i in client.get("/api/search").json()["items"]]
    assert ids == [FAV_NEW, FAV_MID, FAV_OLD]


def test_bad_inputs(client):
    assert client.get("/api/search", params={"q": "!!!"}).json() == {"items": [], "total": 0, "offset": 0, "limit": 30}
    assert client.get("/api/search", params={"q": "NEAR(", }).status_code == 200  # sanitized
    assert client.get("/api/search", params={"limit": 1000}).status_code == 422
    assert client.get("/api/videos/123abc").status_code == 404
    assert client.get("/api/videos/999").status_code == 404
    assert client.get("/api/nope").status_code == 404


def test_video_detail(client):
    d = client.get(f"/api/videos/{FAV_MID}").json()
    assert d["author"] == "foodie" and d["hashtags"] == ["food"]
    assert d["transcript"]["segments"][1] == {"start": 42.5, "end": 45.0, "text": "the broth simmers for twelve hours"}
    assert [s["list"] for s in d["saves"]] == ["favorites"]
    old = client.get(f"/api/videos/{FAV_OLD}").json()
    assert old["transcript"]["segments"] == []


def test_video_file_supports_range(client):
    r = client.get(f"/api/videos/{FAV_NEW}/video", headers={"range": "bytes=0-9"})
    assert r.status_code == 206 and len(r.content) == 10
    assert r.headers["content-type"] == "video/mp4"
    assert client.get(f"/api/videos/{FAV_NEW}/thumb").content.startswith(b"\xff\xd8\xff")


def test_media_path_cannot_escape_media_dir(client, cfg, conn):
    conn.execute("UPDATE videos SET media_path = '../lk.db' WHERE video_id = ?", (FAV_NEW,))
    assert client.get(f"/api/videos/{FAV_NEW}/video").status_code == 404
    conn.execute("UPDATE videos SET media_path = '/etc/hosts' WHERE video_id = ?", (FAV_NEW,))
    assert client.get(f"/api/videos/{FAV_NEW}/video").status_code == 404


def test_status_and_creators(client):
    s = client.get("/api/status").json()
    assert s == {"favorites": 3, "searchable": 3, "media_files": 3, "transcripts": 1, "unavailable": 0,
                 "newest_save": "2026-11-02T23:01:10+00:00"}
    creators = client.get("/api/creators").json()
    assert {c["author"] for c in creators} == {"wanderer", "foodie", "devguy"}


def test_spa_fallback(client, cfg, tmp_path, monkeypatch):
    # not built -> helpful page (independent of whether the real UI has been built)
    monkeypatch.setattr(webapp, "static_dir", lambda: tmp_path / "empty")
    with TestClient(create_app(cfg), base_url="http://localhost") as c:
        assert "hasn't been built" in c.get("/some/route").text
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<div id=root></div>")
    (static / "assets" / "app.js").write_text("console.log(1)")
    (static / "favicon.svg").write_text("<svg/>")
    monkeypatch.setattr(webapp, "static_dir", lambda: static)
    with TestClient(create_app(cfg), base_url="http://localhost") as c:
        assert c.get("/").text == "<div id=root></div>"
        assert c.get("/video/123").text == "<div id=root></div>"
        assert c.get("/assets/app.js").text == "console.log(1)"
        assert c.get("/favicon.svg").text == "<svg/>"
        assert c.get("/../pyproject.toml").text == "<div id=root></div>"
        assert c.get("/api/search").status_code == 200
