"""Build a sync run (stages, settings, cookie check). Shared by `lk sync` and the web UI."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from lostknowledge.config import Config
from lostknowledge.models import Stage
from lostknowledge.pipeline.index import IndexStage
from lostknowledge.pipeline.media import MediaStage
from lostknowledge.pipeline.metadata import MetadataStage
from lostknowledge.pipeline.runner import Handler, plan_media
from lostknowledge.pipeline.transcribe import TranscribeStage, transcription_available
from lostknowledge.settings import Settings, SettingsError


class SetupError(Exception):
    """Configuration problem that prevents a sync from starting."""


@dataclass
class SyncSetup:
    handlers: list[Handler]
    planner: Callable[[Stage], int]
    browser: str | None = None
    transcription: bool = True
    # (level, message) pairs for the user: level is "info" or "warning"
    notes: list[tuple[str, str]] = field(default_factory=list)


def build_sync(cfg: Config, conn: sqlite3.Connection, stages: Iterable[Stage] | None = None) -> SyncSetup:
    from lostknowledge.pipeline.ytdlp import CookieError, check_browser_cookies, parse_browser_spec

    stages = set(stages) if stages is not None else None
    try:
        settings = Settings.load(cfg.home)
    except SettingsError as e:
        raise SetupError(f"Error in config: {e}") from e
    try:
        cookies = parse_browser_spec(settings.cookies_from_browser)
    except ValueError as e:
        raise SetupError(f"Error in config: tiktok.cookies_from_browser: {e}") from e

    notes: list[tuple[str, str]] = []
    if cookies and stages is not None and not {Stage.METADATA, Stage.MEDIA} & stages:
        cookies = None  # local-only run; don't touch the browser
    if cookies:
        try:
            logged_in = check_browser_cookies(cookies)
        except CookieError as e:
            raise SetupError(
                f"{e}\nFix access, or remove tiktok.cookies_from_browser from config.toml.") from e
        if logged_in:
            notes.append(("info", f"Using your TikTok login from {cookies[0]}."))
        else:
            notes.append(("warning", f"No TikTok login found in {cookies[0]}; age-restricted posts will "
                                     "still fail. Log in to tiktok.com in that browser first."))

    handlers: list[Handler] = [
        MetadataStage(cfg.raw_dir, cookies=cookies),
        MediaStage(cfg.home, settings.media_max_res, cookies=cookies),
        IndexStage(),
    ]
    transcription = transcription_available()
    if transcription:
        handlers.append(TranscribeStage(cfg.home, settings.transcribe_model,
                                        settings.transcribe_device, settings.transcribe_language))
    elif stages is None or Stage.TRANSCRIBE in stages:
        notes.append(("warning", "Transcription is off: install it with `uv sync --extra transcribe`."))

    def planner(s: Stage) -> int:
        return plan_media(conn, settings.media_lists) if s is Stage.MEDIA else 0

    return SyncSetup(handlers, planner, cookies[0] if cookies else None, transcription, notes)
