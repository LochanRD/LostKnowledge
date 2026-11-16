from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ENV_HOME = "LK_HOME"
DEFAULT_HOME = Path("~/.lostknowledge")


@dataclass(frozen=True)
class Config:
    home: Path

    @classmethod
    def load(cls, home: Path | str | None = None) -> "Config":
        raw = home or os.environ.get(ENV_HOME) or DEFAULT_HOME
        return cls(home=Path(raw).expanduser().resolve())

    @property
    def db_path(self) -> Path:
        return self.home / "lk.db"

    @property
    def exports_dir(self) -> Path:
        return self.home / "exports"

    @property
    def raw_dir(self) -> Path:
        return self.home / "raw"

    def ensure_dirs(self) -> None:
        for d in (self.home, self.exports_dir, self.raw_dir):
            d.mkdir(parents=True, exist_ok=True)
