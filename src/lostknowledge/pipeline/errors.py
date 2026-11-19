"""Classify failures as transient (retry later) or permanent (video is gone)."""

from __future__ import annotations

import re
from enum import StrEnum


class ErrorKind(StrEnum):
    TRANSIENT = "transient"      # network, rate limit, TikTok hiccup: retry with backoff
    PERMANENT = "permanent"      # private / removed: don't retry automatically
    UNAVAILABLE = "unavailable"  # TikTok status 10204: deleted or region-restricted (see below)
    LOGIN_REQUIRED = "login_required"  # exists, but age-restricted: needs a logged-in session
    OFFLINE = "offline"          # this machine has no network: stop the run, don't count an attempt


class StageError(Exception):
    def __init__(self, kind: ErrorKind, message: str, rate_limited: bool = False):
        super().__init__(message)
        self.kind = kind
        self.rate_limited = rate_limited


# yt-dlp prints "Your IP address is blocked from accessing this post" for TikTok
# status 10204. In practice this shows up for old/deleted posts while newer posts
# load fine from the same IP, so it is *usually* "video gone". The runner guards
# against a real IP block with a canary check (see runner.py).
_UNAVAILABLE = ("ip address is blocked from accessing this post",)
_PERMANENT = (
    "do not have permission to view this post",  # 10216/10222 private post/account
    "video not available",
    "this post may not comply",
    "has been removed",
    "unsupported url",
    "no video formats found",   # e.g. photo slideshow posts
)
_LOGIN_REQUIRED = (
    "log in for access",
    "comfortable for some audiences",   # age-restricted posts
)
_OFFLINE = (
    "could not resolve host",
    "could not contact dns servers",
    "nodename nor servname provided",
    "temporary failure in name resolution",
    "name or service not known",
    "network is unreachable",
    "no route to host",
)
_RATE_LIMIT = re.compile(r"\b(429|too many requests|rate.?limit)\b", re.I)


def classify_ytdlp_error(message: str) -> StageError:
    msg = message.lower()
    if any(s in msg for s in _OFFLINE):
        return StageError(ErrorKind.OFFLINE, "No internet connection (couldn't reach TikTok)")
    if any(s in msg for s in _LOGIN_REQUIRED):
        return StageError(ErrorKind.LOGIN_REQUIRED, "Age-restricted: TikTok requires a logged-in session")
    if any(s in msg for s in _UNAVAILABLE):
        return StageError(
            ErrorKind.UNAVAILABLE,
            "Unavailable (TikTok status 10204: deleted or region-restricted)",
        )
    if any(s in msg for s in _PERMANENT):
        return StageError(ErrorKind.PERMANENT, _short(message))
    return StageError(ErrorKind.TRANSIENT, _short(message), rate_limited=bool(_RATE_LIMIT.search(msg)))


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _short(message: str) -> str:
    message = _ANSI_RE.sub("", message).strip()   # yt-dlp colors "ERROR:" when stderr is a terminal
    message = re.sub(r"^ERROR:\s*", "", message)
    message = re.sub(r"^\[TikTok\]\s*\d+:\s*", "", message)          # "[TikTok] <id>: " prefix
    message = re.sub(r";\s*please report this issue.*$", "", message, flags=re.S)
    return message[:500]
