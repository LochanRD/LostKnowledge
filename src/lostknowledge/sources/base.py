from __future__ import annotations

from collections.abc import Iterator
from typing import Protocol

from lostknowledge.models import Capture


class Source(Protocol):
    """Anything that can produce captures: the export today, a scraper later."""

    name: str

    def iter_captures(self) -> Iterator[Capture]: ...
