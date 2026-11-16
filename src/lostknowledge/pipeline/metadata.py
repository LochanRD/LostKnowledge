"""metadata stage: fetch caption, author, music, etc. with yt-dlp (no download)."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from lostknowledge.db import utcnow
from lostknowledge.models import Stage
from lostknowledge.pipeline.errors import ErrorKind, StageError, classify_ytdlp_error

FetchInfo = Callable[[str], dict[str, Any]]

# Fields in yt-dlp's info dict that are bulky and full of expiring signed URLs.
_DROP_KEYS = {"formats", "requested_formats", "http_headers", "thumbnails", "_format_sort_fields"}
_HASHTAG_RE = re.compile(r"#([^\s#]+)")


class _SilentLogger:
    """yt-dlp prints ERROR lines to stderr even with quiet=True; we report errors ourselves."""

    def debug(self, msg: str) -> None: ...
    def info(self, msg: str) -> None: ...
    def warning(self, msg: str) -> None: ...
    def error(self, msg: str) -> None: ...


def ytdlp_fetcher() -> FetchInfo:
    import yt_dlp

    ydl = yt_dlp.YoutubeDL({
        "logger": _SilentLogger(),
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noprogress": True,
        "socket_timeout": 30,
    })

    def fetch(url: str) -> dict[str, Any]:
        try:
            return ydl.sanitize_info(ydl.extract_info(url, download=False))
        except yt_dlp.utils.DownloadError as e:
            raise classify_ytdlp_error(str(e)) from e
        except Exception as e:  # network stack errors etc.
            raise StageError(ErrorKind.TRANSIENT, f"{type(e).__name__}: {e}"[:500]) from e

    return fetch


def extract_fields(info: dict[str, Any]) -> dict[str, Any]:
    caption = (info.get("description") or info.get("title") or "").strip() or None
    hashtags = " ".join(dict.fromkeys(_HASHTAG_RE.findall(caption or ""))) or None
    track, artist = info.get("track"), info.get("artist")
    music = " – ".join(x for x in (track, artist) if x) or None
    ts = info.get("timestamp")
    return {
        "author": info.get("uploader"),
        "author_name": info.get("channel"),
        "caption": caption,
        "hashtags": hashtags,
        "music": music,
        "duration_s": info.get("duration"),
        "posted_at": datetime.fromtimestamp(ts, UTC).isoformat() if isinstance(ts, (int, float)) else None,
    }


def save_raw(raw_dir: Path, video_id: str, info: dict[str, Any]) -> None:
    raw_dir.mkdir(parents=True, exist_ok=True)
    slim = {k: v for k, v in info.items() if k not in _DROP_KEYS}
    dest = raw_dir / f"{video_id}.info.json"
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(json.dumps(slim, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, dest)


class MetadataStage:
    stage = Stage.METADATA
    network = True

    def __init__(self, raw_dir: Path, fetch: FetchInfo | None = None):
        self.raw_dir = raw_dir
        self._fetch = fetch

    @property
    def fetch(self) -> FetchInfo:
        if self._fetch is None:
            self._fetch = ytdlp_fetcher()
        return self._fetch

    def prepare(self, video: sqlite3.Row) -> dict[str, Any]:
        info = self.fetch(video["url"])
        if str(info.get("id")) != video["video_id"]:
            raise StageError(ErrorKind.TRANSIENT, f"yt-dlp returned id {info.get('id')!r}")
        save_raw(self.raw_dir, video["video_id"], info)
        return extract_fields(info)

    def apply(self, conn: sqlite3.Connection, video: sqlite3.Row, f: dict[str, Any]) -> list[Stage]:
        conn.execute(
            """UPDATE videos SET author=?, author_name=?, caption=?, hashtags=?, music=?,
                 duration_s=?, posted_at=?, availability='available', updated_at=?
               WHERE video_id=?""",
            (f["author"], f["author_name"], f["caption"], f["hashtags"], f["music"],
             f["duration_s"], f["posted_at"], utcnow(), video["video_id"]),
        )
        return [Stage.INDEX]
