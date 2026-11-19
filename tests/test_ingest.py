import json
from datetime import UTC, datetime

from lostknowledge.importer import import_export
from lostknowledge.ingest import ingest
from lostknowledge.models import Capture


def cap(vid, lst="favorites", when=None, source="export"):
    return Capture(vid, f"https://www.tiktokv.com/share/video/{vid}/", when, lst, source)


def test_import_counts_and_dedupe(cfg, conn, export_path):
    out = import_export(cfg, conn, export_path)
    # 3 favorites + 2 likes, one video in both lists -> 4 videos, 5 saves
    assert out.result.new_videos == 4
    assert out.result.new_saves == 5
    assert conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0] == 4
    lists = conn.execute("SELECT list FROM saves WHERE video_id='7000000000000000001' ORDER BY list").fetchall()
    assert [r[0] for r in lists] == ["favorites", "likes"]


def test_new_videos_get_pending_metadata(cfg, conn, export_path):
    import_export(cfg, conn, export_path)
    rows = conn.execute("SELECT stage, state, COUNT(*) FROM stage_status GROUP BY 1, 2").fetchall()
    assert [tuple(r) for r in rows] == [("metadata", "pending", 4)]


def test_reimport_same_file_is_noop(cfg, conn, export_path):
    import_export(cfg, conn, export_path)
    again = import_export(cfg, conn, export_path)
    assert again.already_imported
    forced = import_export(cfg, conn, export_path, force=True)
    assert forced.result.new_videos == 0 and forced.result.new_saves == 0
    assert conn.execute("SELECT COUNT(*) FROM imports").fetchone()[0] == 1


def test_raw_export_archived(cfg, conn, export_path):
    out = import_export(cfg, conn, export_path)
    archived = cfg.exports_dir / out.source_ref / "user_data_tiktok.json"
    assert archived.read_bytes() == export_path.read_bytes()


def test_newer_export_adds_only_new_and_never_deletes(cfg, conn, export_path, export_doc, tmp_path):
    import_export(cfg, conn, export_path)
    favs = export_doc["Likes and Favorites"]["Favorite Videos"]["FavoriteVideoList"]
    favs.pop()  # un-saved on TikTok
    favs.insert(0, {"Date": "2026-11-04 00:00:00", "Link": "https://www.tiktokv.com/share/video/7000000000000000099/"})
    newer = tmp_path / "newer.json"
    newer.write_text(json.dumps(export_doc))
    out = import_export(cfg, conn, newer)
    assert out.result.new_videos == 1
    assert conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0] == 5
    assert conn.execute("SELECT 1 FROM saves WHERE video_id='6000000000000000003'").fetchone()


def test_keeps_earliest_saved_at(conn):
    late = datetime(2026, 1, 1, tzinfo=UTC)
    early = datetime(2025, 1, 1, tzinfo=UTC)
    ingest(conn, [cap("7111111111111111111", when=late)])
    ingest(conn, [cap("7111111111111111111", when=None)])
    ingest(conn, [cap("7111111111111111111", when=early)])
    got = conn.execute("SELECT saved_at FROM saves").fetchone()[0]
    assert got == early.isoformat()


def test_other_sources_share_videos(conn):
    ingest(conn, [cap("7111111111111111111")])
    r = ingest(conn, [cap("7111111111111111111", source="scraper")])
    assert r.new_videos == 0 and r.new_saves == 1


def test_failed_ingest_rolls_back(conn):
    def boom():
        yield cap("7111111111111111111")
        raise RuntimeError("crash mid-import")
    try:
        ingest(conn, boom())
    except RuntimeError:
        pass
    assert conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0] == 0


def test_migrations_idempotent(cfg, conn):
    from lostknowledge import db
    assert db.migrate(conn) == 3
    db.connect(cfg.db_path).close()


def test_split_sql_respects_string_literals():
    from lostknowledge.db import _split_sql
    sql = "-- comment; here\nUPDATE t SET a = 'x;y';\nSELECT 1;\n"
    assert _split_sql(sql) == ["UPDATE t SET a = 'x;y';", "SELECT 1;"]


def test_ansi_cleanup_migration(conn):
    conn.execute("INSERT INTO videos (video_id, url, first_seen_at, updated_at) VALUES ('1','u','n','n')")
    conn.execute("INSERT INTO stage_status (video_id, stage, state, last_error, updated_at) VALUES "
                 "('1','metadata','failed', char(27)||'[0;31mERROR:'||char(27)||'[0m [TikTok] 1: You do not have permission', 'n')")
    conn.execute("DELETE FROM schema_version WHERE version = 3")
    from lostknowledge.db import migrate
    migrate(conn)
    assert conn.execute("SELECT last_error FROM stage_status").fetchone()[0] == "You do not have permission"
