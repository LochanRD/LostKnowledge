"""Full-text search over captions, hashtags, authors and transcripts."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field

# bm25 column weights: video_id (unindexed), caption, hashtags, author, transcript
_WEIGHTS = "0.0, 5.0, 3.0, 2.0, 1.0"
_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


@dataclass
class Hit:
    video_id: str
    url: str
    author: str | None
    snippet: str
    lists: list[str]
    saved_at: str | None
    availability: str
    thumb_path: str | None = None
    media_path: str | None = None
    at_seconds: float | None = None   # where in the video the words are spoken, if found in the transcript
    author_name: str | None = None
    caption: str | None = None
    duration_s: int | None = None
    posted_at: str | None = None
    snippet_parts: list[tuple[str, bool]] = field(default_factory=list)


def find_timestamp(segments_json: str | None, query: str) -> float | None:
    """Start time of the transcript segment that best matches the query words (prefix match)."""
    if not segments_json:
        return None
    try:
        segments = json.loads(segments_json)
    except ValueError:
        return None
    words = [w.lower() for w in _TOKEN_RE.findall(query)]
    best, best_score = None, 0
    for seg in segments:
        seg_words = [w.lower() for w in _TOKEN_RE.findall(seg.get("text", ""))]
        score = sum(any(sw.startswith(w) for sw in seg_words) for w in words)
        if score > best_score:
            best, best_score = seg.get("start"), score
    return best


def to_fts_query(text: str) -> str:
    """Turn free text into a safe FTS5 query: every word must match, prefix-matched.

    `budget japan trav` -> `"budget"* "japan"* "trav"*`. Raw FTS syntax
    (OR, NEAR, column filters) is available via ``raw=True``.
    """
    tokens = _TOKEN_RE.findall(text)
    return " ".join(f'"{t}"*' for t in tokens)


# Snippet highlight markers: control characters that can't appear in captions/transcripts,
# so text containing "[" or "]" can never be mistaken for a highlight.
_HL_START, _HL_END = "\x02", "\x03"


def snippet_parts(marked: str) -> list[tuple[str, bool]]:
    """Split a marked snippet into (text, is_highlight) parts."""
    parts: list[tuple[str, bool]] = []
    for i, chunk in enumerate(re.split(f"[{_HL_START}{_HL_END}]", marked)):
        if chunk:
            parts.append((chunk, i % 2 == 1))
    return parts


@dataclass
class Page:
    items: list[Hit]
    total: int


def _filters(lists: list[str] | None, author: str | None) -> tuple[str, list]:
    where, args = "", []
    if lists:
        where += f" AND v.video_id IN (SELECT video_id FROM saves WHERE list IN ({','.join('?' * len(lists))}))"
        args += lists
    if author:
        where += " AND (v.author LIKE ? OR v.author_name LIKE ?)"
        args += [f"%{author.lstrip('@')}%"] * 2
    return where, args


_COLUMNS = """
    v.video_id, v.url, v.author, v.author_name, v.caption, v.availability, v.thumb_path,
    v.media_path, v.duration_s, v.posted_at,
    (SELECT segments FROM transcripts t WHERE t.video_id = v.video_id) AS segments,
    (SELECT group_concat(DISTINCT list) FROM saves WHERE video_id = v.video_id) AS lists,
    (SELECT MAX(saved_at) FROM saves WHERE video_id = v.video_id) AS saved_at
"""


def _hit(r: sqlite3.Row, marked: str, query: str | None) -> Hit:
    marked = " ".join(marked.split())
    return Hit(
        video_id=r["video_id"],
        url=r["url"],
        author=r["author"],
        snippet=marked.replace(_HL_START, "[").replace(_HL_END, "]"),
        lists=sorted(r["lists"].split(",")) if r["lists"] else [],
        saved_at=r["saved_at"],
        availability=r["availability"],
        thumb_path=r["thumb_path"],
        media_path=r["media_path"],
        at_seconds=find_timestamp(r["segments"], query) if query else None,
        author_name=r["author_name"],
        caption=r["caption"],
        duration_s=r["duration_s"],
        posted_at=r["posted_at"],
        snippet_parts=snippet_parts(marked),
    )


def search_page(
    conn: sqlite3.Connection,
    query: str,
    *,
    lists: list[str] | None = None,
    author: str | None = None,
    limit: int = 20,
    offset: int = 0,
    raw: bool = False,
) -> Page:
    """Ranked full-text search. An empty query browses saves, newest first."""
    where, fargs = _filters(lists, author)
    fts = query if raw else to_fts_query(query)
    if not fts:
        if query.strip() and not raw:
            return Page([], 0)  # only punctuation: nothing can match
        # Browse: everything we know something about, newest save first.
        base = f"FROM videos v WHERE (v.caption IS NOT NULL OR v.author IS NOT NULL) {where}"
        total = conn.execute(f"SELECT COUNT(*) {base}", fargs).fetchone()[0]
        rows = conn.execute(
            f"SELECT {_COLUMNS} {base} ORDER BY saved_at DESC, v.video_id LIMIT ? OFFSET ?",
            [*fargs, limit, offset],
        ).fetchall()
        return Page([_hit(r, r["caption"] or "", None) for r in rows], total)

    base = f"FROM search JOIN videos v ON v.video_id = search.video_id WHERE search MATCH ? {where}"
    total = conn.execute(f"SELECT COUNT(*) {base}", [fts, *fargs]).fetchone()[0]
    rows = conn.execute(
        f"""SELECT {_COLUMNS}, snippet(search, -1, '{_HL_START}', '{_HL_END}', '…', 16) AS snip
            {base} ORDER BY bm25(search, {_WEIGHTS}) LIMIT ? OFFSET ?""",
        [fts, *fargs, limit, offset],
    ).fetchall()
    return Page([_hit(r, r["snip"], None if raw else query) for r in rows], total)


def search(
    conn: sqlite3.Connection,
    query: str,
    *,
    lists: list[str] | None = None,
    author: str | None = None,
    limit: int = 20,
    raw: bool = False,
) -> list[Hit]:
    if not (query if raw else to_fts_query(query)):
        return []
    return search_page(conn, query, lists=lists, author=author, limit=limit, raw=raw).items
