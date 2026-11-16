from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class SaveList(StrEnum):
    FAVORITES = "favorites"
    LIKES = "likes"


class Stage(StrEnum):
    METADATA = "metadata"
    MEDIA = "media"
    TRANSCRIBE = "transcribe"
    INDEX = "index"


class StageState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class Capture:
    """A single observation from a source: "video X was saved to list L at time T"."""

    video_id: str
    url: str
    saved_at: datetime | None
    list: str
    source: str
    source_ref: str | None = None
