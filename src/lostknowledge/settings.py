"""User settings from <home>/config.toml. Every key is optional.

    [media]
    lists = ["favorites"]       # which saves to download (add "likes" for everything)
    max_res = 720               # prefer at most this resolution (shorter side)

    [transcribe]
    model = "small"             # tiny | base | small | medium | large-v3 | turbo ...
    device = "auto"             # auto (GPU/MPS if available, else CPU) | cpu | cuda | mps
    language = ""               # "" = auto-detect per video, or e.g. "en"

    [tiktok]
    cookies_from_browser = ""   # off by default. e.g. "chrome", "safari", "firefox", "chrome:Profile 1".
                                # Lets yt-dlp use your TikTok login for age-restricted posts.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path


class SettingsError(ValueError):
    pass


@dataclass(frozen=True)
class Settings:
    media_lists: list[str] = field(default_factory=lambda: ["favorites"])
    media_max_res: int = 720
    transcribe_model: str = "small"
    transcribe_device: str = "auto"
    transcribe_language: str | None = None
    cookies_from_browser: str | None = None

    @classmethod
    def load(cls, home: Path) -> "Settings":
        path = home / "config.toml"
        if not path.exists():
            return cls()
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as e:
            raise SettingsError(f"{path}: {e}") from e
        media, tr, tt = data.get("media", {}), data.get("transcribe", {}), data.get("tiktok", {})
        defaults = cls()
        lists = media.get("lists", defaults.media_lists)
        if not isinstance(lists, list) or not all(isinstance(x, str) for x in lists):
            raise SettingsError(f"{path}: media.lists must be a list of strings")
        return cls(
            media_lists=lists,
            media_max_res=int(media.get("max_res", defaults.media_max_res)),
            transcribe_model=str(tr.get("model", defaults.transcribe_model)),
            transcribe_device=str(tr.get("device", defaults.transcribe_device)),
            transcribe_language=(tr.get("language") or None),
            cookies_from_browser=(str(tt.get("cookies_from_browser") or "").strip() or None),
        )
