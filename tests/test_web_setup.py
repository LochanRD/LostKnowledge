import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lostknowledge.lock import sync_lock
from lostknowledge.pipeline import transcribe as tr
from lostknowledge.pipeline.index import IndexStage
from lostknowledge.pipeline.media import MediaStage
from lostknowledge.pipeline.metadata import MetadataStage
from lostknowledge.pipeline.runner import RunConfig, plan_media
from lostknowledge.pipeline.setup import SetupError, SyncSetup
from lostknowledge.pipeline.transcribe import TranscribeStage
from lostknowledge.web.app import create_app
from tests.test_media_transcribe import FakeDownload, fake_transcriber
from tests.test_pipeline import FAV_NEW, LIKE_ONLY, FakeFetch

OK = {"x-lostknowledge": "1"}


def fake_setup(fetch=None, delay=0.0):
    def factory(cfg, conn, stages):
        f = fetch or FakeFetch()
        def slow(url):
            time.sleep(delay)
            return f(url)
        return SyncSetup(
            handlers=[MetadataStage(cfg.raw_dir, slow), MediaStage(cfg.home, download=FakeDownload(), probe_fetch=f),
                      TranscribeStage(cfg.home, transcriber=fake_transcriber({}), model_label="fake"), IndexStage()],
            planner=lambda s: plan_media(conn, ["favorites"]) if s == "media" else 0,
            notes=[("info", "fake setup")],
        )
    return factory


@pytest.fixture
def make_client(cfg, monkeypatch):
    monkeypatch.setattr(tr, "decode_audio", lambda p: Path(p).stem)
    clients = []
    def make(factory=None):
        app = create_app(cfg, setup_factory=factory or fake_setup(), run_config=RunConfig(base_delay=0))
        c = TestClient(app, base_url="http://localhost")
        c.__enter__()
        clients.append(c)
        return c
    yield make
    for c in clients:
        c.__exit__(None, None, None)


def wait_done(client, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        s = client.get("/api/sync").json()
        if s["state"] not in ("running", "stopping"):
            return s
        time.sleep(0.02)
    raise AssertionError("sync didn't finish")


def upload(client, path, headers=OK, name=None):
    return client.post("/api/import", content=Path(path).read_bytes(),
                       headers={**headers, "x-filename": name or Path(path).name})


# ---- first run ------------------------------------------------------------------

def test_fresh_archive_reports_not_imported(make_client):
    s = make_client().get("/api/setup").json()
    assert s["imported"] is False and s["favorites"] == 0 and s["job"]["state"] == "idle"


def test_import_then_process(make_client, export_path):
    c = make_client()
    r = upload(c, export_path)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["counts"] == {"favorites": 3, "likes": 2} and body["new_videos"] == 4
    assert any("collection" in w for w in body["warnings"])

    s = c.get("/api/setup").json()
    assert s["imported"] and s["favorites"] == 3 and s["searchable"] == 0
    assert s["needs_processing"] and s["pending"] == {"metadata": 3}  # favorites only
    assert s["imports"][0]["filename"] == "likes_and_favorites.json"

    assert c.post("/api/sync/start", headers=OK).status_code == 202
    done = wait_done(c)
    assert done["state"] == "done" and done["notes"] == ["fake setup"]
    assert done["results"]["metadata"] == 3 and done["results"]["media"] == 3

    s = c.get("/api/setup").json()
    assert s["searchable"] == 3 and not s["needs_processing"]
    # the like-only video was not processed by a web sync
    assert c.get(f"/api/videos/{LIKE_ONLY}").status_code == 404


def test_reimport_same_file(make_client, export_path):
    c = make_client()
    upload(c, export_path)
    assert upload(c, export_path).json()["already_imported"] is True


def test_bad_uploads(make_client, tmp_path):
    c = make_client()
    bad = tmp_path / "notes.json"
    bad.write_text('{"Profile": {}}')
    r = upload(c, bad)
    assert r.status_code == 400 and "no favorites or likes found" in r.json()["detail"]
    assert c.post("/api/import", content=b"", headers=OK).status_code == 400
    junk = tmp_path / "x.zip"
    junk.write_bytes(b"\x00\x01garbage")
    assert upload(c, junk).status_code == 400


def test_upload_filename_is_sanitized(make_client, export_path, cfg):
    c = make_client()
    r = upload(c, export_path, name="../../etc/evil name.json")
    assert r.status_code == 200
    s = c.get("/api/setup").json()
    assert s["imports"][0]["filename"] == "evil_name.json"


def test_upload_size_limit(make_client, monkeypatch, export_path):
    from lostknowledge.web import app as webapp
    monkeypatch.setattr(webapp, "MAX_UPLOAD", 10)
    c = make_client()
    assert upload(c, export_path).status_code == 413


# ---- cross-site request protection ----------------------------------------------

@pytest.mark.parametrize("method,path", [("post", "/api/import"), ("post", "/api/sync/start"),
                                         ("post", "/api/sync/stop")])
def test_state_changes_need_custom_header(make_client, method, path):
    c = make_client()
    assert getattr(c, method)(path, content=b"x").status_code == 403


def test_state_changes_reject_foreign_origin(make_client, export_path):
    c = make_client()
    r = upload(c, export_path, headers={**OK, "origin": "https://evil.example"})
    assert r.status_code == 403
    assert c.post("/api/sync/start", headers={**OK, "origin": "https://evil.example"}).status_code == 403
    assert upload(c, export_path, headers={**OK, "origin": "http://localhost:8765"}).status_code == 200


# ---- job control ----------------------------------------------------------------

def test_stop_midway_keeps_progress(make_client, export_path):
    c = make_client(fake_setup(delay=0.15))
    upload(c, export_path)
    c.post("/api/sync/start", headers=OK)
    assert c.post("/api/sync/start", headers=OK).status_code == 409  # already running
    time.sleep(0.2)
    c.post("/api/sync/stop", headers=OK)
    s = wait_done(c)
    assert s["state"] == "stopped" and "saved" in s["message"]
    setup = c.get("/api/setup").json()
    assert 0 < setup["searchable"] < 3 and setup["needs_processing"]
    # resume
    c.post("/api/sync/start", headers=OK)
    assert wait_done(c)["state"] == "done"
    assert c.get("/api/setup").json()["searchable"] == 3


def test_progress_is_reported(make_client, export_path):
    c = make_client(fake_setup(delay=0.1))
    upload(c, export_path)
    c.post("/api/sync/start", headers=OK)
    seen = set()
    end = time.time() + 5
    while time.time() < end:
        s = c.get("/api/sync").json()
        if s["stage"]:
            seen.add((s["stage_label"], s["total"]))
        if s["state"] == "done":
            break
        time.sleep(0.02)
    assert ("Fetching details", 3) in seen


def test_terminal_sync_holds_the_lock(make_client, export_path, cfg):
    c = make_client()
    upload(c, export_path)
    with sync_lock(cfg.home):
        c.post("/api/sync/start", headers=OK)
        s = wait_done(c)
    assert s["state"] == "failed" and "terminal" in s["message"]


def test_setup_error_is_reported(make_client, export_path):
    def broken(cfg, conn, stages):
        raise SetupError("Error in config: bad toml")
    c = make_client(broken)
    upload(c, export_path)
    c.post("/api/sync/start", headers=OK)
    s = wait_done(c)
    assert s["state"] == "failed" and "bad toml" in s["message"]
