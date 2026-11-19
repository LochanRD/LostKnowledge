from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Status:
    videos: int
    lists: dict[str, int]
    in_multiple_lists: int
    newest_save: str | None
    oldest_save: str | None
    stages: dict[str, dict[str, int]] = field(default_factory=dict)
    availability: dict[str, int] = field(default_factory=dict)
    searchable: int = 0
    media_files: int = 0
    media_bytes: int = 0
    transcripts: int = 0
    imports: list[tuple[str, str]] = field(default_factory=list)
    disk_bytes: int = 0


def _dir_size(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def get_status(conn: sqlite3.Connection, home: Path, include_disk: bool = True) -> Status:
    q = lambda sql: conn.execute(sql).fetchall()  # noqa: E731
    lists = {r["list"]: r["n"] for r in q(
        "SELECT list, COUNT(DISTINCT video_id) AS n FROM saves GROUP BY list ORDER BY list"
    )}
    stages: dict[str, dict[str, int]] = {}
    for r in q("SELECT stage, state, COUNT(*) AS n FROM stage_status GROUP BY stage, state"):
        stages.setdefault(r["stage"], {})[r["state"]] = r["n"]
    span = conn.execute("SELECT MIN(saved_at), MAX(saved_at) FROM saves").fetchone()
    return Status(
        videos=conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0],
        lists=lists,
        in_multiple_lists=conn.execute(
            "SELECT COUNT(*) FROM (SELECT video_id FROM saves GROUP BY video_id "
            "HAVING COUNT(DISTINCT list) > 1)"
        ).fetchone()[0],
        oldest_save=span[0],
        newest_save=span[1],
        stages=stages,
        availability={r["availability"]: r["n"] for r in q(
            "SELECT availability, COUNT(*) AS n FROM videos GROUP BY availability")},
        searchable=conn.execute("SELECT COUNT(*) FROM search").fetchone()[0],
        media_files=conn.execute("SELECT COUNT(*) FROM videos WHERE media_path IS NOT NULL").fetchone()[0],
        media_bytes=conn.execute("SELECT COALESCE(SUM(media_bytes), 0) FROM videos").fetchone()[0],
        transcripts=conn.execute("SELECT COUNT(*) FROM transcripts WHERE text != ''").fetchone()[0],
        imports=[(r["imported_at"], r["filename"]) for r in q(
            "SELECT imported_at, filename FROM imports ORDER BY imported_at"
        )],
        disk_bytes=_dir_size(home) if include_disk else 0,
    )
