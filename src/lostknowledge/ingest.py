"""The single entry point for data: Capture -> videos / saves / stage_status."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

from lostknowledge.db import transaction, utcnow
from lostknowledge.models import Capture, Stage, StageState


@dataclass
class IngestResult:
    captures: int = 0
    new_videos: int = 0
    new_saves: int = 0


def ingest(conn: sqlite3.Connection, captures: Iterable[Capture]) -> IngestResult:
    """Record captures atomically. Safe to call repeatedly with the same data.

    - A video is created once, keyed by its numeric ID.
    - A save is unique per (video, list, source); re-ingesting keeps the
      earliest known saved_at.
    - New videos get a pending ``metadata`` stage; later stages are queued by
      the pipeline as earlier ones finish.
    """
    result = IngestResult()
    now = utcnow()
    with transaction(conn):
        for c in captures:
            result.captures += 1
            cur = conn.execute(
                "INSERT OR IGNORE INTO videos (video_id, url, first_seen_at, updated_at) "
                "VALUES (?, ?, ?, ?)",
                (c.video_id, c.url, now, now),
            )
            if cur.rowcount:
                result.new_videos += 1
                conn.execute(
                    "INSERT OR IGNORE INTO stage_status (video_id, stage, state, updated_at) "
                    "VALUES (?, ?, ?, ?)",
                    (c.video_id, Stage.METADATA.value, StageState.PENDING.value, now),
                )

            saved_at = c.saved_at.isoformat() if c.saved_at else None
            existed = conn.execute(
                "SELECT 1 FROM saves WHERE video_id = ? AND list = ? AND source = ?",
                (c.video_id, c.list, c.source),
            ).fetchone()
            conn.execute(
                """
                INSERT INTO saves (video_id, list, source, saved_at, source_ref)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (video_id, list, source) DO UPDATE SET
                  saved_at = CASE
                    WHEN saves.saved_at IS NULL THEN excluded.saved_at
                    WHEN excluded.saved_at IS NULL THEN saves.saved_at
                    ELSE MIN(saves.saved_at, excluded.saved_at)
                  END
                """,
                (c.video_id, c.list, c.source, saved_at, c.source_ref),
            )
            if not existed:
                result.new_saves += 1
    return result
