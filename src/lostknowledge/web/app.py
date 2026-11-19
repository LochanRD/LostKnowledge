"""Local web UI: a JSON API over the archive plus the built React app.

Security model: this serves personal data, so it is meant for one person on one
machine. `lk serve` binds to 127.0.0.1 only, and TrustedHostMiddleware rejects
any request whose Host header isn't localhost, which blocks DNS-rebinding
attacks (a malicious website pointing its own domain at 127.0.0.1 to read the
API). Media is served by video ID, never by a client-supplied path.

Endpoints that change state (import, start/stop sync) additionally require a
custom `X-LostKnowledge` header and a localhost Origin. A malicious website can
make your browser *send* a simple cross-site POST to localhost (the Host check
doesn't stop that), but it can't add a custom header without a CORS preflight,
which this server never approves.
"""

# No `from __future__ import annotations` here: FastAPI resolves string annotations
# against module globals, and the `Conn` dependency alias is local to create_app().
import json
import re
import shutil
import sqlite3
import tempfile
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from importlib import resources
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from lostknowledge import db
from lostknowledge.config import Config
from lostknowledge.importer import import_export
from lostknowledge.pipeline.runner import RunConfig
from lostknowledge.pipeline.setup import build_sync
from lostknowledge.pipeline.transcribe import transcription_available
from lostknowledge.search import Hit, search_page
from lostknowledge.sources.export import ExportFormatError
from lostknowledge.web.jobs import SetupFactory, SyncJob

LOCAL_HOSTS = ["localhost", "127.0.0.1", "[::1]"]

# The web UI is a favorites archive. Likes stay in the database (the CLI can still
# search them) but are deliberately not exposed here: every endpoint is scoped.
SCOPE = ["favorites"]
_IN_SCOPE = f"video_id IN (SELECT video_id FROM saves WHERE list IN ({','.join(repr(s) for s in SCOPE)}))"
MAX_PAGE = 100
MAX_UPLOAD = 512 * 1024 * 1024  # a full "all data" export JSON can be large; ours is ~1 MB
CSRF_HEADER = "x-lostknowledge"
_LOCAL_HOSTNAMES = {"localhost", "127.0.0.1", "::1"}


def require_local_origin(request: Request) -> None:
    """Guard for state-changing endpoints (see module docstring)."""
    if request.headers.get(CSRF_HEADER) != "1":
        raise HTTPException(403, "missing X-LostKnowledge header")
    origin = request.headers.get("origin")
    if origin and urlparse(origin).hostname not in _LOCAL_HOSTNAMES:
        raise HTTPException(403, "cross-origin request refused")


Guard = Depends(require_local_origin)

_NOT_BUILT = """<!doctype html><meta charset="utf-8"><title>LostKnowledge</title>
<body style="font:16px system-ui;max-width:40rem;margin:4rem auto;padding:0 1rem">
<h1>The web UI hasn't been built</h1>
<p>The API is running (<a href="/api/docs">/api/docs</a>). To build the UI:</p>
<pre>cd web && npm install && npm run build</pre></body>"""


def static_dir() -> Path:
    return Path(str(resources.files("lostknowledge.web") / "static"))


def create_app(cfg: Config, allowed_hosts: list[str] | None = None, *,
               setup_factory: SetupFactory = build_sync, run_config: RunConfig | None = None) -> FastAPI:
    job = SyncJob(cfg, setup_factory, run_config)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        # Server shutting down (Ctrl-C): stop the sync between videos so nothing is left half-done.
        if job.running:
            job.stop()
            job.join(timeout=30)

    app = FastAPI(title="LostKnowledge", docs_url="/api/docs", openapi_url="/api/openapi.json",
                  lifespan=lifespan)
    app.state.job = job
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts or LOCAL_HOSTS)

    # Apply migrations once at startup; reads then use read-only connections.
    db.connect(cfg.db_path).close()

    def get_conn() -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(f"file:{cfg.db_path}?mode=ro", uri=True, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    Conn = Annotated[sqlite3.Connection, Depends(get_conn)]

    def item(h: Hit) -> dict[str, Any]:
        return {
            "id": h.video_id,
            "url": h.url,
            "author": h.author,
            "author_name": h.author_name,
            "caption": h.caption,
            "snippet": [{"text": t, "hit": hit} for t, hit in h.snippet_parts],
            "lists": h.lists,
            "saved_at": h.saved_at,
            "posted_at": h.posted_at,
            "duration_s": h.duration_s,
            "availability": h.availability,
            "at_seconds": h.at_seconds,
            "has_video": bool(h.media_path),
            "has_thumb": bool(h.thumb_path),
        }

    @app.get("/api/search")
    def api_search(
        conn: Conn,
        q: str = "",
        author: str | None = None,
        limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = 30,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        """Ranked search over favorites; an empty `q` lists them, newest first."""
        try:
            page = search_page(conn, q, lists=SCOPE, author=author or None,
                               limit=limit, offset=offset)
        except sqlite3.OperationalError as e:
            raise HTTPException(400, f"bad query: {e}") from e
        return {"items": [item(h) for h in page.items], "total": page.total,
                "offset": offset, "limit": limit}

    def _video_row(conn: sqlite3.Connection, video_id: str) -> sqlite3.Row:
        if not video_id.isdigit():
            raise HTTPException(404, "not found")
        row = conn.execute(f"SELECT * FROM videos WHERE video_id = ? AND {_IN_SCOPE}", (video_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "not found")
        return row

    @app.get("/api/videos/{video_id}")
    def api_video(conn: Conn, video_id: str) -> dict[str, Any]:
        v = _video_row(conn, video_id)
        saves = [dict(r) for r in conn.execute(
            f"SELECT list, source, saved_at FROM saves WHERE video_id = ? AND list IN ({','.join('?' * len(SCOPE))}) "
            "ORDER BY saved_at", (video_id, *SCOPE))]
        t = conn.execute("SELECT language, model, text, segments FROM transcripts WHERE video_id = ?",
                         (video_id,)).fetchone()
        return {
            "id": v["video_id"],
            "url": v["url"],
            "author": v["author"],
            "author_name": v["author_name"],
            "caption": v["caption"],
            "hashtags": v["hashtags"].split() if v["hashtags"] else [],
            "music": v["music"],
            "duration_s": v["duration_s"],
            "posted_at": v["posted_at"],
            "availability": v["availability"],
            "has_video": bool(v["media_path"]),
            "has_thumb": bool(v["thumb_path"]),
            "saves": saves,
            "transcript": None if t is None else {
                "language": t["language"],
                "model": t["model"],
                "text": t["text"],
                "segments": json.loads(t["segments"] or "[]"),
            },
        }

    def _media_file(rel: str | None) -> Path:
        if not rel:
            raise HTTPException(404, "no local copy")
        media_root = (cfg.home / "media").resolve()
        path = (cfg.home / rel).resolve()
        # Paths come from our own DB, but never serve anything outside media/.
        if media_root not in path.parents or not path.is_file():
            raise HTTPException(404, "no local copy")
        return path

    @app.get("/api/videos/{video_id}/video")
    def api_video_file(conn: Conn, video_id: str) -> FileResponse:
        path = _media_file(_video_row(conn, video_id)["media_path"])
        return FileResponse(path, media_type="video/mp4")  # supports Range requests (seeking)

    @app.get("/api/videos/{video_id}/thumb")
    def api_thumb(conn: Conn, video_id: str) -> FileResponse:
        path = _media_file(_video_row(conn, video_id)["thumb_path"])
        return FileResponse(path, headers={"Cache-Control": "private, max-age=86400"})

    @app.get("/api/creators")
    def api_creators(conn: Conn, limit: Annotated[int, Query(ge=1, le=500)] = 200) -> list[dict[str, Any]]:
        rows = conn.execute(
            f"""SELECT author, MAX(author_name) AS author_name, COUNT(*) AS count FROM videos
               WHERE author IS NOT NULL AND {_IN_SCOPE}
               GROUP BY author ORDER BY count DESC, author LIMIT ?""",
            (limit,),
        )
        return [dict(r) for r in rows]

    @app.get("/api/status")
    def api_status(conn: Conn) -> dict[str, Any]:
        """Counts for favorites only."""
        one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
        return {
            "favorites": one(f"SELECT COUNT(*) FROM videos WHERE {_IN_SCOPE}"),
            "searchable": one(f"SELECT COUNT(*) FROM search WHERE {_IN_SCOPE}"),
            "media_files": one(f"SELECT COUNT(*) FROM videos WHERE media_path IS NOT NULL AND {_IN_SCOPE}"),
            "transcripts": one(f"SELECT COUNT(*) FROM transcripts WHERE text != '' AND {_IN_SCOPE}"),
            "unavailable": one(f"SELECT COUNT(*) FROM videos WHERE availability = 'unavailable' AND {_IN_SCOPE}"),
            "newest_save": one(f"SELECT MAX(saved_at) FROM saves WHERE list IN ({','.join(repr(x) for x in SCOPE)})"),
        }

    # ---- first-run setup: import + background sync --------------------------------

    def _pending(conn: sqlite3.Connection) -> dict[str, int]:
        rows = conn.execute(
            f"""SELECT stage, COUNT(*) FROM stage_status
                WHERE state IN ('pending', 'running') AND {_IN_SCOPE} GROUP BY stage""")
        return {r[0]: r[1] for r in rows}

    @app.get("/api/setup")
    def api_setup(conn: Conn) -> dict[str, Any]:
        """Everything the UI needs to decide between onboarding, processing and normal use."""
        imports = [
            {"filename": r["filename"], "imported_at": r["imported_at"], "counts": json.loads(r["counts"])}
            for r in conn.execute("SELECT * FROM imports ORDER BY imported_at DESC")
        ]
        pending = _pending(conn)
        return {
            "imported": bool(imports),
            "imports": imports,
            "favorites": conn.execute(f"SELECT COUNT(*) FROM videos WHERE {_IN_SCOPE}").fetchone()[0],
            "searchable": conn.execute(f"SELECT COUNT(*) FROM search WHERE {_IN_SCOPE}").fetchone()[0],
            "pending": pending,
            "needs_processing": any(n for s, n in pending.items() if s != "index"),
            "transcription_available": transcription_available(),
            "job": job.snapshot(),
        }

    @app.post("/api/import", dependencies=[Guard])
    async def api_import(request: Request) -> dict[str, Any]:
        """Upload a TikTok export (.zip or .json) as the raw request body."""
        name = Path(request.headers.get("x-filename") or "export.zip").name
        name = re.sub(r"[^\w.\-]+", "_", name)[:120] or "export.zip"
        tmpdir = Path(tempfile.mkdtemp(prefix="lk-upload-"))
        try:
            path = tmpdir / name
            size = 0
            with path.open("wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise HTTPException(413, "file too large for a TikTok export")
                    f.write(chunk)
            if size == 0:
                raise HTTPException(400, "empty upload")
            conn = db.connect(cfg.db_path)
            try:
                out = import_export(cfg, conn, path)
            except ExportFormatError as e:
                raise HTTPException(400, str(e)) from e
            finally:
                conn.close()
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
        rep = out.report
        return {
            "already_imported": out.already_imported,
            "counts": rep.counts,
            "new_videos": out.result.new_videos,
            "new_saves": out.result.new_saves,
            "skipped": rep.skipped,
            "warnings": rep.warnings,
        }

    @app.get("/api/sync")
    def api_sync() -> dict[str, Any]:
        return job.snapshot()

    @app.post("/api/sync/start", dependencies=[Guard], status_code=202)
    def api_sync_start() -> dict[str, Any]:
        if not job.start():
            raise HTTPException(409, "a sync is already running")
        return job.snapshot()

    @app.post("/api/sync/stop", dependencies=[Guard])
    def api_sync_stop() -> dict[str, Any]:
        job.stop()
        return job.snapshot()

    @app.get("/api/{rest:path}", include_in_schema=False)
    def api_404(rest: str) -> None:
        raise HTTPException(404, "not found")

    static = static_dir()
    if (static / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

        @app.get("/{rest:path}", include_in_schema=False)
        def spa(rest: str) -> FileResponse:
            # Single-page app: every non-API path gets index.html (React handles routing).
            candidate = (static / rest).resolve()
            if rest and static.resolve() in candidate.parents and candidate.is_file():
                return FileResponse(candidate)
            return FileResponse(static / "index.html", headers={"Cache-Control": "no-cache"})
    else:
        @app.get("/{rest:path}", include_in_schema=False)
        def not_built(rest: str) -> HTMLResponse:
            return HTMLResponse(_NOT_BUILT)

    return app
