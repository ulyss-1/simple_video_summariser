"""Fetch one channel logo from YouTube's image host (issue #446).

The URL comes from yt-dlp output and the body from the network: both are
untrusted. ``fetch_logo`` refuses, before anything is stored, a URL that is not
``https`` on the one allowed host, any redirect, a body over 100 KB, a content
type other than JPEG/PNG/WebP, and bytes whose magic number does not match the
header. A refusal is one WARNING with the reason only (never the URL or any
upstream text) and returns ``None``. No cookies or credentials are sent.
"""

from __future__ import annotations

import logging
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from common.models import ChannelLogo

_logger = logging.getLogger(__name__)

#: Seen in real yt-dlp output (2026-12-11). A new host is added only after it is
#: observed there, with its own test.
ALLOWED_HOSTS = frozenset({"yt3.googleusercontent.com"})
MAX_LOGO_BYTES = 102400
DEFAULT_TIMEOUT_SEC = 15.0
_USER_AGENT = "simple-video-summary/1.0 (channel logo)"
_TYPES = ("image/jpeg", "image/png", "image/webp")

# The opener takes a Request and a ``timeout`` keyword, like ``urlopen``.
Opener = Callable[..., Any]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: Any, **_kwargs: Any) -> urllib.request.Request | None:
        return None  # the 3xx then surfaces as an HTTPError and is refused


def _default_opener() -> Opener:
    # No HTTPCookieProcessor: nothing is stored or sent back.
    return urllib.request.build_opener(_NoRedirect).open


def _magic_type(body: bytes) -> str | None:
    if body.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if body.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return "image/webp"
    return None


def _refuse(reason: str) -> ChannelLogo | None:
    _logger.warning("channel logo refused: %s", reason)
    return None


def fetch_logo(
    url: str, *, timeout: float = DEFAULT_TIMEOUT_SEC, opener: Opener | None = None
) -> ChannelLogo | None:
    """The logo at ``url``, or ``None`` after one WARNING naming the reason."""
    parts = urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        port = -1
    if parts.scheme != "https":
        return _refuse("scheme is not https")
    if parts.hostname not in ALLOWED_HOSTS or parts.username or parts.password or port is not None:
        return _refuse("host is not allowed")

    request = urllib.request.Request(
        url, headers={"User-Agent": _USER_AGENT, "Accept": ", ".join(_TYPES)}
    )
    try:
        response = (opener or _default_opener())(request, timeout=min(timeout, DEFAULT_TIMEOUT_SEC))
    except urllib.error.HTTPError as exc:
        exc.close()
        return _refuse("redirect" if 300 <= exc.code < 400 else "HTTP error status")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return _refuse(f"request failed ({type(exc).__name__})")
    try:
        status = response.status
        if 300 <= status < 400:
            return _refuse("redirect")
        if status != 200:
            return _refuse("HTTP error status")
        header = response.headers.get("Content-Type")
        declared = header.split(";")[0].strip().lower() if isinstance(header, str) else ""
        if declared not in _TYPES:
            return _refuse("content type is not allowed")
        try:
            body = bytes(response.read(MAX_LOGO_BYTES + 1))
        except (OSError, ValueError) as exc:
            return _refuse(f"read failed ({type(exc).__name__})")
    finally:
        response.close()
    if len(body) > MAX_LOGO_BYTES:
        return _refuse("body is too large")
    if _magic_type(body) != declared:
        return _refuse("bytes do not match the content type")
    return ChannelLogo(body, declared)
