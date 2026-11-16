"""Parser for TikTok's "Download your data" JSON export.

TikTok renames keys between export versions and nests sections differently
depending on which categories were requested, so instead of fixed paths this
parser searches the whole document for known list keys, compares keys
case- and punctuation-insensitively, and reads entry fields the same way
(favorites use ``Date``/``Link``, likes use ``date``/``link``).
"""

from __future__ import annotations

import hashlib
import json
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from lostknowledge.ids import canonical_video_id
from lostknowledge.models import Capture, SaveList

SOURCE_NAME = "export"
EXPORT_JSON_NAME = "user_data_tiktok.json"

# TikTok appears to keep only the most recent N likes in the export.
LIKES_EXPORT_CAP = 6000

# Normalized list-key aliases -> which save list they hold.
LIST_KEY_ALIASES: dict[str, SaveList] = {
    "favoritevideolist": SaveList.FAVORITES,
    "itemfavoritelist": SaveList.LIKES,  # yes, TikTok calls the likes list this
    "itemlikelist": SaveList.LIKES,
    "likelist": SaveList.LIKES,
}
DATE_FIELDS = ("date", "time", "timestamp")
LINK_FIELDS = ("link", "videolink", "url")
DATE_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d")


class ExportFormatError(ValueError):
    """The file isn't a TikTok export we know how to read."""


def _norm(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", key.lower())


@dataclass
class ParseReport:
    counts: dict[str, int] = field(default_factory=dict)
    skipped: dict[str, int] = field(default_factory=dict)
    collection_names: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def skip(self, reason: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1


def read_export_bytes(path: Path) -> bytes:
    """Return the raw JSON bytes from a ``.zip`` or ``.json`` export."""
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            names = [n for n in zf.namelist() if n.lower().endswith(".json")]
            preferred = [n for n in names if Path(n).name == EXPORT_JSON_NAME]
            if not (preferred or names):
                raise ExportFormatError(f"{path.name}: zip contains no .json file")
            return zf.read((preferred or names)[0])
    return path.read_bytes()


def parse_date(value: Any) -> datetime | None:
    """Export timestamps are UTC with no zone marker."""
    if not isinstance(value, str) or not value.strip():
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value.strip(), fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def _get_field(entry: dict, names: tuple[str, ...]) -> Any:
    by_norm = {_norm(k): v for k, v in entry.items()}
    for n in names:
        if n in by_norm:
            return by_norm[n]
    return None


def _find_lists(node: Any) -> Iterator[tuple[SaveList, list | None]]:
    """Yield every (save list, entries) pair found anywhere in the document."""
    if isinstance(node, dict):
        for key, value in node.items():
            kind = LIST_KEY_ALIASES.get(_norm(key))
            if kind is not None and (value is None or isinstance(value, list)):
                yield kind, value
            elif isinstance(value, (dict, list)):
                yield from _find_lists(value)
    elif isinstance(node, list):
        for item in node:
            if isinstance(item, (dict, list)):
                yield from _find_lists(item)


def _find_collection_names(node: Any) -> list[str]:
    names: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if _norm(key) == "favoritecollectionlist" and isinstance(value, list):
                for e in value:
                    if isinstance(e, dict):
                        name = _get_field(e, ("favoritecollection", "name", "collectionname"))
                        if isinstance(name, str) and name.strip():
                            names.append(name.strip())
            elif isinstance(value, (dict, list)):
                names.extend(_find_collection_names(value))
    elif isinstance(node, list):
        for item in node:
            names.extend(_find_collection_names(item))
    return names


class ExportSource:
    """Captures from one TikTok data export file."""

    name = SOURCE_NAME

    def __init__(self, raw: bytes, filename: str = "export"):
        self.raw = raw
        self.filename = filename
        self.source_ref = hashlib.sha256(raw).hexdigest()
        self.report = ParseReport()
        try:
            self._doc = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise ExportFormatError(f"{filename}: not valid JSON ({e})") from e
        self._lists = list(_find_lists(self._doc))
        if not self._lists:
            top = list(self._doc)[:20] if isinstance(self._doc, dict) else type(self._doc).__name__
            raise ExportFormatError(
                f"{filename}: no favorites or likes found. Top-level keys: {top}. "
                "If this is a real TikTok export, please open an issue with these keys."
            )

    @classmethod
    def from_path(cls, path: Path) -> "ExportSource":
        return cls(read_export_bytes(path), filename=path.name)

    def iter_captures(self) -> Iterator[Capture]:
        report = self.report
        report.collection_names = _find_collection_names(self._doc)
        for kind, entries in self._lists:
            n = 0
            for entry in entries or []:
                if not isinstance(entry, dict):
                    report.skip("not an object")
                    continue
                link = _get_field(entry, LINK_FIELDS)
                if not isinstance(link, str) or not link.strip():
                    report.skip("missing link")
                    continue
                video_id = canonical_video_id(link)
                if video_id is None:
                    report.skip("no video id in link")
                    continue
                raw_date = _get_field(entry, DATE_FIELDS)
                saved_at = parse_date(raw_date)
                if raw_date and saved_at is None:
                    report.skip("unparseable date (kept without date)")
                n += 1
                yield Capture(
                    video_id=video_id,
                    url=link.strip(),
                    saved_at=saved_at,
                    list=kind.value,
                    source=self.name,
                    source_ref=self.source_ref,
                )
            report.counts[kind.value] = report.counts.get(kind.value, 0) + n

        likes = report.counts.get(SaveList.LIKES.value, 0)
        if likes == LIKES_EXPORT_CAP:
            report.warnings.append(
                f"Exactly {LIKES_EXPORT_CAP} likes found: TikTok appears to cap the export at the "
                "most recent 6,000 likes, so older likes are missing. Favorites are not affected."
            )
        if report.collection_names:
            report.warnings.append(
                f"{len(report.collection_names)} collection(s) found, but the export only includes "
                "their names, not which videos are in them."
            )
