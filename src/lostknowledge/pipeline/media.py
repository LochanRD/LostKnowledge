"""media stage: download the video file and thumbnail with yt-dlp."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lostknowledge.db import utcnow
from lostknowledge.models import Stage
from lostknowledge.pipeline.errors import ErrorKind, StageError, classify_ytdlp_error
from lostknowledge.pipeline.metadata import FetchInfo, ytdlp_fetcher
from lostknowledge.pipeline.ytdlp import BrowserCookies, base_params

# Downloader: (url, video_id, dest_dir) -> path of the downloaded video file
Download = Callable[[str, str, Path], Path]


def ytdlp_downloader(max_res: int = 720, cookies: BrowserCookies | None = None) -> Download:
    import yt_dlp

    ydl = yt_dlp.YoutubeDL({
        **base_params(cookies),
        "format": "best",
        # TikTok offers h264 and h265 (bytevc1). Prefer h264 because browsers play it everywhere,
        # and cap the *shorter* side ("res"), since TikTok videos are portrait.
        "format_sort": ["vcodec:h264", f"res:{max_res}", "size"],
        "writethumbnail": True,
        "overwrites": False,
    })

    def download(url: str, video_id: str, dest: Path) -> Path:
        ydl.params["outtmpl"] = {"default": str(dest / f"{video_id}.%(ext)s")}
        try:
            info = ydl.extract_info(url, download=True)
        except yt_dlp.utils.DownloadError as e:
            raise classify_ytdlp_error(str(e)) from e
        except Exception as e:
            raise StageError(ErrorKind.TRANSIENT, f"{type(e).__name__}: {e}"[:500]) from e
        path = Path(ydl.prepare_filename(info))
        if not path.exists():
            raise StageError(ErrorKind.TRANSIENT, "download finished but file is missing")
        return path

    return download


_MAGIC = [(b"\xff\xd8\xff", ".jpg"), (b"\x89PNG", ".png"), (b"GIF8", ".gif")]


def normalize_thumbnail(dest: Path, video_id: str) -> Path | None:
    """yt-dlp saves TikTok thumbnails as `<id>.image`; give them a real extension."""
    candidates = [p for p in dest.glob(f"{video_id}.*")
                  if p.suffix.lower() in {".image", ".jpg", ".jpeg", ".webp", ".png", ".gif", ".heic"}]
    for p in candidates:
        if p.suffix.lower() != ".image":
            return p
        head = p.read_bytes()[:16]
        ext = next((e for magic, e in _MAGIC if head.startswith(magic)), None)
        if ext is None and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            ext = ".webp"
        if ext is None:
            return p
        target = p.with_suffix(ext)
        os.replace(p, target)
        return target
    return None


@dataclass
class MediaResult:
    media_path: str
    thumb_path: str | None
    media_bytes: int


class MediaStage:
    stage = Stage.MEDIA
    network = True

    def __init__(self, home: Path, max_res: int = 720,
                 download: Download | None = None, probe_fetch: FetchInfo | None = None,
                 cookies: BrowserCookies | None = None):
        self.home = home
        self.cookies = cookies
        self.dest = home / "media"
        self.max_res = max_res
        self._download = download
        self._probe_fetch = probe_fetch

    def prepare(self, video: sqlite3.Row) -> MediaResult:
        if self._download is None:
            self._download = ytdlp_downloader(self.max_res, self.cookies)
        self.dest.mkdir(parents=True, exist_ok=True)
        path = self._download(video["url"], video["video_id"], self.dest)
        thumb = normalize_thumbnail(self.dest, video["video_id"])
        return MediaResult(
            media_path=str(path.relative_to(self.home)),
            thumb_path=str(thumb.relative_to(self.home)) if thumb else None,
            media_bytes=path.stat().st_size,
        )

    def probe(self, video: sqlite3.Row) -> Any:
        """Cheap reachability check for the runner's canary (no download)."""
        if self._probe_fetch is None:
            self._probe_fetch = ytdlp_fetcher(self.cookies)
        return self._probe_fetch(video["url"])

    def apply(self, conn: sqlite3.Connection, video: sqlite3.Row, r: MediaResult) -> list[Stage]:
        conn.execute(
            "UPDATE videos SET media_path=?, thumb_path=?, media_bytes=?, availability='available', "
            "updated_at=? WHERE video_id=?",
            (r.media_path, r.thumb_path, r.media_bytes, utcnow(), video["video_id"]),
        )
        return [Stage.TRANSCRIBE]
