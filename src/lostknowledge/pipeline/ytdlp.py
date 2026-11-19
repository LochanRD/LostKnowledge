"""Shared yt-dlp setup: quiet logging, browser impersonation, optional browser cookies."""

from __future__ import annotations

from typing import Any

BrowserCookies = tuple[str, str | None, None, None]


class CookieError(RuntimeError):
    """Browser cookies are configured but can't be read."""


class SilentLogger:
    """yt-dlp prints ERROR lines to stderr even with quiet=True; we report errors ourselves."""

    def debug(self, msg: str) -> None: ...
    def info(self, msg: str) -> None: ...
    def warning(self, msg: str) -> None: ...
    def error(self, msg: str) -> None: ...


def impersonate_target():
    """Use browser impersonation (via curl_cffi) when available; TikTok blocks plain clients more."""
    try:
        from yt_dlp.networking.impersonate import ImpersonateTarget

        import curl_cffi  # noqa: F401
    except ImportError:
        return None
    return ImpersonateTarget()  # any available target


def parse_browser_spec(spec: str | None) -> BrowserCookies | None:
    """`"chrome"` or `"chrome:Profile 1"` -> yt-dlp's cookiesfrombrowser tuple. Empty -> None."""
    if not spec or not spec.strip():
        return None
    from yt_dlp.cookies import SUPPORTED_BROWSERS

    browser, _, profile = spec.strip().partition(":")
    browser = browser.lower()
    if browser not in SUPPORTED_BROWSERS:
        raise ValueError(
            f"unsupported browser {browser!r}; use one of: {', '.join(sorted(SUPPORTED_BROWSERS))}")
    return (browser, profile or None, None, None)


def base_params(cookies: BrowserCookies | None = None) -> dict[str, Any]:
    params: dict[str, Any] = {
        "logger": SilentLogger(),
        "quiet": True,
        "no_color": True,
        "no_warnings": True,
        "noprogress": True,
        "socket_timeout": 30,
        "impersonate": impersonate_target(),
    }
    if cookies:
        params["cookiesfrombrowser"] = cookies
    return params


def check_browser_cookies(cookies: BrowserCookies) -> bool:
    """Load the browser's cookies once, up front. Returns True if a TikTok login was found.

    yt-dlp loads cookies lazily on the first request, so without this a denied
    Keychain prompt or locked database would show up as one confusing failure per
    video. Cookies are read locally and only ever sent to tiktok.com by yt-dlp.
    """
    import re

    import yt_dlp

    try:
        # With impersonation on, YoutubeDL() itself builds the cookie jar, so the
        # constructor can fail too, not just the first `.cookiejar` access.
        jar = yt_dlp.YoutubeDL(base_params(cookies)).cookiejar
    except Exception as e:
        cause = re.sub(r"^(\x1b\[[0-9;]*m)*ERROR:(\x1b\[[0-9;]*m)*\s*", "", str(e))
        raise CookieError(f"couldn't read {cookies[0]} cookies: {cause}") from e
    return any(c.domain.endswith("tiktok.com") and c.name == "sessionid" and c.value for c in jar)
