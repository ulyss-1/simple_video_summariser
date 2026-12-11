"""YouTube implementation of the ``ChannelInfoSource`` port (issue #446).

Two yt-dlp calls, because neither alone has both facts (checked 2026-12-11):

* the channel tab (``/channel/<id>``) carries the avatar, but its
  ``playlist_count`` is not the video count;
* the uploads playlist carries the real count (``YouTubeCatalog.list_uploads``,
  as the backfill uses it) but only video thumbnails.

The avatar is the thumbnail with id ``avatar_uncropped``, served as ``...=s0``
(full size, too big to store); the size is rewritten to ``=s176`` before the
fetch. A URL that does not end in ``=s<digits>`` is skipped, not fetched as-is.
Everything yt-dlp prints is untrusted: each part that does not validate is
"unknown", and one part failing never loses the other.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from adapters.youtube.catalog import YouTubeCatalog
from adapters.youtube.errors import decode_ytdlp_json
from adapters.youtube.logo import fetch_logo
from adapters.youtube.ytdlp import ProcessRunner, run_process, run_ytdlp
from common.errors import PermanentSourceError
from common.models import ChannelInfo, ChannelLogo
from common.youtube_refs import validate_channel_id

_logger = logging.getLogger(__name__)

YTDLP_TIMEOUT_SEC = 45.0
LOGO_SIZE = 176
_SIZE_SUFFIX = re.compile(r"=s[0-9]+$", re.ASCII)
_FLAGS = ("--flat-playlist", "--dump-single-json", "--playlist-items", "0", "--no-warnings")


def avatar_url(info: Any) -> str | None:
    """The size-rewritten avatar URL of a channel-tab ``info`` dict, or ``None``."""
    if not isinstance(info, dict):
        return None
    thumbnails = info.get("thumbnails")
    if not isinstance(thumbnails, list):
        return None
    for item in thumbnails:
        if not isinstance(item, dict) or item.get("id") != "avatar_uncropped":
            continue
        url = item.get("url")
        if not isinstance(url, str) or urlsplit(url).scheme != "https":
            return None
        if _SIZE_SUFFIX.search(url) is None:
            return None
        return _SIZE_SUFFIX.sub(f"=s{LOGO_SIZE}", url)
    return None


class YouTubeChannelInfo:
    def __init__(
        self,
        *,
        timeout: float = YTDLP_TIMEOUT_SEC,
        runner: ProcessRunner = run_process,
        cookie_file: Path | None = None,
        logo_fetcher: Callable[[str], ChannelLogo | None] = fetch_logo,
    ) -> None:
        self._timeout = min(timeout, YTDLP_TIMEOUT_SEC)
        self._runner = runner
        self._cookie_file = cookie_file
        self._logo_fetcher = logo_fetcher

    def avatar_url(self, channel_id: str) -> str | None:
        stdout = run_ytdlp(
            [*_FLAGS, f"https://www.youtube.com/channel/{channel_id}"],
            timeout=self._timeout,
            runner=self._runner,
            cookie_file=self._cookie_file,
        )
        return avatar_url(decode_ytdlp_json(stdout))

    def video_count(self, channel_id: str) -> int | None:
        catalog = YouTubeCatalog(
            timeout=self._timeout, runner=self._runner, cookie_file=self._cookie_file
        )
        try:
            return catalog.list_uploads(channel_id, limit=1).total_count
        except PermanentSourceError:
            return None  # nothing listable (8.3.1): unknown, never 0

    def fetch(self, channel_id: str) -> ChannelInfo:
        validate_channel_id(channel_id)
        logo: ChannelLogo | None = None
        count: int | None = None
        try:
            url = self.avatar_url(channel_id)
            if url is not None:
                logo = self._logo_fetcher(url)
        except Exception as exc:  # noqa: BLE001 - the other part must survive
            _logger.warning("channel avatar failed: %s", type(exc).__name__)
        try:
            count = self.video_count(channel_id)
        except Exception as exc:  # noqa: BLE001
            _logger.warning("channel video count failed: %s", type(exc).__name__)
        return ChannelInfo(logo, count)
