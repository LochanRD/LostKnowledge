import json
from pathlib import Path

import pytest

from lostknowledge import db
from lostknowledge.importer import import_export
from lostknowledge.pipeline import transcribe as tr
from lostknowledge.pipeline.errors import ErrorKind, StageError
from lostknowledge.pipeline.index import IndexStage
from lostknowledge.pipeline.media import MediaStage, normalize_thumbnail
from lostknowledge.pipeline.metadata import MetadataStage
from lostknowledge.pipeline.runner import RunConfig, Runner, plan_media
from lostknowledge.pipeline.transcribe import Transcript, TranscribeStage
from lostknowledge.search import find_timestamp, search
from lostknowledge.settings import Settings, SettingsError
from tests.test_pipeline import FAV_MID, FAV_NEW, FAV_OLD, LIKE_ONLY, FakeFetch, info

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64


class FakeDownload:
    def __init__(self, fail=None):
        self.fail = fail or {}
        self.calls = []

    def __call__(self, url, vid, dest):
        self.calls.append(vid)
        if vid in self.fail:
            raise self.fail[vid]
        (dest / f"{vid}.mp4").write_bytes(b"x" * 1000)
        (dest / f"{vid}.image").write_bytes(JPEG)
        return dest / f"{vid}.mp4"


def fake_transcriber(texts):
    def t(audio, language):
        text = texts.get(audio, "")
        return Transcript(text, "en", [{"start": 0.0, "end": 2.0, "text": "intro"},
                                       {"start": 42.5, "end": 45.0, "text": text}] if text else [])
    return t


@pytest.fixture
def setup(cfg, conn, export_path, monkeypatch):
    import_export(cfg, conn, export_path)
    # decode_audio returns the video id so the fake transcriber can pick a text per video
    monkeypatch.setattr(tr, "decode_audio", lambda p: Path(p).stem)
    return cfg, conn


def runner(cfg, conn, download=None, texts=None, lists=("favorites",), probe=None, **rc):
    handlers = [
        MetadataStage(cfg.raw_dir, FakeFetch()),
        MediaStage(cfg.home, download=download or FakeDownload(), probe_fetch=probe or FakeFetch()),
        TranscribeStage(cfg.home, transcriber=fake_transcriber(texts or {}), model_label="fake/small"),
        IndexStage(),
    ]
    return Runner(conn, handlers, RunConfig(base_delay=0, **rc), sleep=lambda s: None,
                  planner=lambda s: plan_media(conn, list(lists)) if s == "media" else 0)


def test_full_pipeline_favorites_only(setup):
    cfg, conn = setup
    dl = FakeDownload()
    stats = runner(cfg, conn, dl, texts={FAV_NEW: "the secret is to salt the pasta water"}).run()
    # indexed after metadata (4), then again once transcripts exist (3)
    assert stats.done == {"metadata": 4, "media": 3, "transcribe": 3, "index": 7}
    assert LIKE_ONLY not in dl.calls  # likes-only video is not downloaded by default
    v = conn.execute("SELECT * FROM videos WHERE video_id=?", (FAV_NEW,)).fetchone()
    assert v["media_path"] == f"media/{FAV_NEW}.mp4" and v["thumb_path"] == f"media/{FAV_NEW}.jpg"
    assert v["media_bytes"] == 1000 and (cfg.home / v["thumb_path"]).exists()
    t = conn.execute("SELECT * FROM transcripts WHERE video_id=?", (FAV_NEW,)).fetchone()
    assert t["model"] == "fake/small" and json.loads(t["segments"])[1]["start"] == 42.5


def test_transcript_is_searchable_with_timestamp(setup):
    cfg, conn = setup
    runner(cfg, conn, texts={FAV_MID: "the secret is to salt the pasta water"}).run()
    hits = search(conn, "salt water")
    assert [h.video_id for h in hits] == [FAV_MID]
    assert hits[0].at_seconds == 42.5 and hits[0].media_path


def test_media_lists_from_settings_and_reconcile(setup):
    cfg, conn = setup
    runner(cfg, conn).run()
    # user later adds likes to media lists: next sync picks up the like-only video
    dl = FakeDownload()
    stats = runner(cfg, conn, dl, lists=("favorites", "likes")).run()
    assert dl.calls == [LIKE_ONLY] and stats.done.get("media") == 1


def test_plan_media_is_idempotent_and_skips_unavailable(setup):
    cfg, conn = setup
    runner(cfg, conn).run(stages=["metadata"])
    conn.execute("UPDATE videos SET availability='unavailable' WHERE video_id=?", (FAV_OLD,))
    assert plan_media(conn, ["favorites"]) == 2
    assert plan_media(conn, ["favorites"]) == 0
    assert plan_media(conn, []) == 0


def test_media_unavailable_marks_video(setup):
    cfg, conn = setup
    dl = FakeDownload(fail={FAV_MID: StageError(ErrorKind.PERMANENT, "Video not available")})
    runner(cfg, conn, dl).run()
    assert conn.execute("SELECT availability FROM videos WHERE video_id=?", (FAV_MID,)).fetchone()[0] == "unavailable"
    # still searchable from metadata
    assert conn.execute("SELECT 1 FROM search WHERE video_id=?", (FAV_MID,)).fetchone()


def test_local_transcribe_failure_does_not_mark_video_unavailable(setup, monkeypatch):
    cfg, conn = setup
    def bad_decode(p):
        if Path(p).stem == FAV_NEW:
            raise ValueError("corrupt file")
        return Path(p).stem
    monkeypatch.setattr(tr, "decode_audio", bad_decode)
    runner(cfg, conn).run()
    row = conn.execute("SELECT state, error_kind, last_error FROM stage_status WHERE video_id=? AND stage='transcribe'", (FAV_NEW,)).fetchone()
    assert row["state"] == "failed" and "decode" in row["last_error"]
    assert conn.execute("SELECT availability FROM videos WHERE video_id=?", (FAV_NEW,)).fetchone()[0] == "available"


def test_missing_media_file(setup):
    cfg, conn = setup
    runner(cfg, conn).run(stages=["metadata", "media"])
    (cfg.home / "media" / f"{FAV_NEW}.mp4").unlink()
    runner(cfg, conn).run(stages=["transcribe"])
    err = conn.execute("SELECT last_error FROM stage_status WHERE video_id=? AND stage='transcribe'", (FAV_NEW,)).fetchone()[0]
    assert "missing" in err


def test_no_audio_track_gives_empty_transcript(setup, monkeypatch):
    cfg, conn = setup
    monkeypatch.setattr(tr, "decode_audio", lambda p: None)
    stats = runner(cfg, conn).run()
    assert stats.done["transcribe"] == 3
    assert conn.execute("SELECT COUNT(*) FROM transcripts WHERE text=''").fetchone()[0] == 3


def test_media_canary_uses_probe_not_download(setup):
    cfg, conn = setup
    unavailable = StageError(ErrorKind.UNAVAILABLE, "10204")
    dl = FakeDownload(fail={FAV_MID: unavailable, FAV_OLD: unavailable})
    probe = FakeFetch()
    runner(cfg, conn, dl, probe=probe, unavailable_streak=2).run(stages=["metadata", "media"])
    assert probe.calls == [FAV_NEW]
    assert dl.calls.count(FAV_NEW) == 1


def test_normalize_thumbnail_variants(tmp_path):
    (tmp_path / "1.image").write_bytes(b"RIFF\x00\x00\x00\x00WEBPVP8 ")
    assert normalize_thumbnail(tmp_path, "1").name == "1.webp"
    (tmp_path / "2.image").write_bytes(b"???")
    assert normalize_thumbnail(tmp_path, "2").name == "2.image"
    assert normalize_thumbnail(tmp_path, "3") is None


def test_find_timestamp():
    segs = json.dumps([{"start": 0, "text": "hello there"}, {"start": 12.5, "text": "salt the water"},
                       {"start": 30, "text": "water only"}])
    assert find_timestamp(segs, "salt water") == 12.5
    assert find_timestamp(segs, "nothing") is None
    assert find_timestamp(None, "x") is None


def test_settings(tmp_path):
    assert Settings.load(tmp_path) == Settings()
    (tmp_path / "config.toml").write_text('[media]\nlists = ["favorites", "likes"]\n[transcribe]\nmodel = "base"\nlanguage = "en"\n')
    s = Settings.load(tmp_path)
    assert s.media_lists == ["favorites", "likes"] and s.transcribe_model == "base" and s.transcribe_language == "en"
    (tmp_path / "config.toml").write_text('[media]\nlists = "likes"\n')
    with pytest.raises(SettingsError):
        Settings.load(tmp_path)


def test_upgrade_from_v1_database(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    c = sqlite3.connect(path, isolation_level=None)
    c.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    for v, sql in db._migrations()[:1]:
        for stmt in db._split_sql(sql):
            c.execute(stmt)
        c.execute("INSERT INTO schema_version VALUES (?)", (v,))
    c.execute("INSERT INTO videos (video_id, url, first_seen_at, updated_at) VALUES ('1', 'u', 'n', 'n')")
    c.close()
    conn = db.connect(path)
    assert conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == len(db._migrations())
    assert conn.execute("SELECT media_path FROM videos WHERE video_id='1'").fetchone()[0] is None


def test_settings_cookies(tmp_path):
    assert Settings.load(tmp_path).cookies_from_browser is None
    (tmp_path / "config.toml").write_text('[tiktok]\ncookies_from_browser = " chrome:Profile 1 "\n')
    assert Settings.load(tmp_path).cookies_from_browser == "chrome:Profile 1"


def test_parse_browser_spec():
    from lostknowledge.pipeline.ytdlp import base_params, parse_browser_spec
    assert parse_browser_spec(None) is None and parse_browser_spec("  ") is None
    assert parse_browser_spec("Chrome") == ("chrome", None, None, None)
    assert parse_browser_spec("chrome:Profile 1") == ("chrome", "Profile 1", None, None)
    with pytest.raises(ValueError, match="unsupported browser"):
        parse_browser_spec("netscape")
    assert "cookiesfrombrowser" not in base_params(None)
    assert base_params(("safari", None, None, None))["cookiesfrombrowser"] == ("safari", None, None, None)


def test_retry_login_required_only(setup):
    from lostknowledge.pipeline.runner import retry_failed
    cfg, conn = setup
    fetch = FakeFetch({FAV_MID: StageError(ErrorKind.LOGIN_REQUIRED, "Age-restricted"),
                       FAV_OLD: StageError(ErrorKind.UNAVAILABLE, "10204")})
    Runner(conn, [MetadataStage(cfg.raw_dir, fetch)], RunConfig(base_delay=0), sleep=lambda s: None).run()
    assert retry_failed(conn, login_required_only=True) == 1
    pending = [r[0] for r in conn.execute("SELECT video_id FROM stage_status WHERE state='pending' AND stage='metadata'")]
    assert pending == [FAV_MID]


def test_sync_rejects_bad_browser(tmp_path, export_path):
    from typer.testing import CliRunner
    from lostknowledge.cli import app
    home = tmp_path / "h"
    home.mkdir()
    r = CliRunner().invoke(app, ["sync", "--home", str(home)])
    assert r.exit_code == 1 and "Nothing imported yet" in r.output
    CliRunner().invoke(app, ["import", str(export_path), "--home", str(home)])
    (home / "config.toml").write_text('[tiktok]\ncookies_from_browser = "netscape"\n')
    r = CliRunner().invoke(app, ["sync", "--home", str(home)])
    assert r.exit_code == 1 and "unsupported browser" in r.output
