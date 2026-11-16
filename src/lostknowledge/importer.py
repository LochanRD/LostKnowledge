"""Backfill: import a TikTok data export into the archive."""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from lostknowledge.config import Config
from lostknowledge.db import utcnow
from lostknowledge.ingest import IngestResult, ingest
from lostknowledge.sources.export import EXPORT_JSON_NAME, ExportSource, ParseReport


@dataclass
class ImportOutcome:
    source_ref: str
    already_imported: bool
    result: IngestResult = field(default_factory=IngestResult)
    report: ParseReport = field(default_factory=ParseReport)


def _archive_raw(cfg: Config, source: ExportSource) -> Path:
    """Keep an immutable copy of the export so it can be re-parsed offline later."""
    dest_dir = cfg.exports_dir / source.source_ref
    dest = dest_dir / EXPORT_JSON_NAME
    if dest.exists():
        return dest
    dest_dir.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp")
    tmp.write_bytes(source.raw)
    os.replace(tmp, dest)
    return dest


def import_export(
    cfg: Config, conn: sqlite3.Connection, path: Path, force: bool = False
) -> ImportOutcome:
    source = ExportSource.from_path(path)
    seen = conn.execute(
        "SELECT 1 FROM imports WHERE source_ref = ?", (source.source_ref,)
    ).fetchone()
    if seen and not force:
        return ImportOutcome(source_ref=source.source_ref, already_imported=True)

    _archive_raw(cfg, source)
    result = ingest(conn, source.iter_captures())
    report = source.report
    counts = {
        "lists": report.counts,
        "skipped": report.skipped,
        "new_videos": result.new_videos,
        "new_saves": result.new_saves,
        "collections": len(report.collection_names),
    }
    conn.execute(
        "INSERT OR REPLACE INTO imports (source_ref, filename, imported_at, counts) "
        "VALUES (?, ?, ?, ?)",
        (source.source_ref, path.name, utcnow(), json.dumps(counts)),
    )
    return ImportOutcome(
        source_ref=source.source_ref, already_imported=False, result=result, report=report
    )
