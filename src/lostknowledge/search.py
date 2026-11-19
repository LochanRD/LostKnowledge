"""Full-text search over captions, hashtags, authors and transcripts."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass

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


def search(
    conn: sqlite3.Connection,
    query: str,
    *,
    lists: list[str] | None = None,
    author: str | None = None,
    limit: int = 20,
    raw: bool = False,
) -> list[Hit]:
    fts = query if raw else to_fts_query(query)
    if not fts:
        return []
    args: list = [fts]
    where = ""
    if lists:
        where += f" AND v.video_id IN (SELECT video_id FROM saves WHERE list IN ({','.join('?' * len(lists))}))"
        args += lists
    if author:
        where += " AND (v.author LIKE ? OR v.author_name LIKE ?)"
        args += [f"%{author.lstrip('@')}%"] * 2
    args.append(limit)
    rows = conn.execute(
        f"""
        SELECT v.video_id, v.url, v.author, v.availability, v.thumb_path, v.media_path,
               (SELECT segments FROM transcripts t WHERE t.video_id = v.video_id) AS segments,
               snippet(search, -1, '[', ']', '…', 16) AS snip,
               (SELECT group_concat(DISTINCT list) FROM saves WHERE video_id = v.video_id) AS lists,
               (SELECT MAX(saved_at) FROM saves WHERE video_id = v.video_id) AS saved_at
        FROM search JOIN videos v ON v.video_id = search.video_id
        WHERE search MATCH ? {where}
        ORDER BY bm25(search, {_WEIGHTS})
        LIMIT ?
        """,
        args,
    ).fetchall()
    return [
        Hit(
            video_id=r["video_id"],
            url=r["url"],
            author=r["author"],
            snippet=" ".join(r["snip"].split()),
            lists=sorted((r["lists"] or "").split(",")) if r["lists"] else [],
            saved_at=r["saved_at"],
            availability=r["availability"],
            thumb_path=r["thumb_path"],
            media_path=r["media_path"],
            at_seconds=None if raw else find_timestamp(r["segments"], query),
        )
        for r in rows
    ]
