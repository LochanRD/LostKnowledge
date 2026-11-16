"""Turn TikTok URLs into canonical numeric video IDs."""

from __future__ import annotations

import re

# Matches /video/<id> (tiktok.com/@user/video/<id>, tiktokv.com/share/video/<id>/)
# and /v/<id>(.html) (older share links).
_VIDEO_ID_RE = re.compile(r"/(?:video|v)/(\d{6,25})(?:[/?#.]|$)")


def canonical_video_id(url: str) -> str | None:
    """Return the numeric video ID in ``url``, or None if it has none.

    Short links (vm.tiktok.com/XXXX) carry no ID and return None; resolving
    them needs a network redirect and belongs to sources that produce them.
    """
    if not url:
        return None
    m = _VIDEO_ID_RE.search(url.strip())
    return m.group(1) if m else None

