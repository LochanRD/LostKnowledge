"""index stage: (re)build a video's full-text search row from the tables."""

from __future__ import annotations

import sqlite3

from lostknowledge.models import Stage


def index_video(conn: sqlite3.Connection, video_id: str) -> None:
    row = conn.execute(
        """SELECT v.caption, v.hashtags, v.author, v.author_name, t.text AS transcript
           FROM videos v LEFT JOIN transcripts t USING (video_id) WHERE v.video_id = ?""",
        (video_id,),
    ).fetchone()
    conn.execute("DELETE FROM search WHERE video_id = ?", (video_id,))
    if row is None:
        return
    author = " ".join(x for x in (row["author"], row["author_name"]) if x) or None
    if not any((row["caption"], row["hashtags"], author, row["transcript"])):
        return
    conn.execute(
        "INSERT INTO search (video_id, caption, hashtags, author, transcript) VALUES (?, ?, ?, ?, ?)",
        (video_id, row["caption"], row["hashtags"], author, row["transcript"]),
    )


def reindex_all(conn: sqlite3.Connection) -> int:
    conn.execute("DELETE FROM search")
    ids = [r[0] for r in conn.execute("SELECT video_id FROM videos")]
    for vid in ids:
        index_video(conn, vid)
    return conn.execute("SELECT COUNT(*) FROM search").fetchone()[0]


class IndexStage:
    stage = Stage.INDEX
    network = False

    def prepare(self, video: sqlite3.Row) -> None:
        return None

    def apply(self, conn: sqlite3.Connection, video: sqlite3.Row, payload: None) -> list[Stage]:
        index_video(conn, video["video_id"])
        return []
