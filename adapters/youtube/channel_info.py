"""YouTube implementation of the ``ChannelInfoSource`` port (issue #446).

Two yt-dlp calls, because neither alone has all the facts (checked 2026-12-11):

* the channel tab (``/channel/<id>``) carries the avatar and the channel name
  (its ``channel`` key, as ``channel_resolver`` reads it; #456), but its
  ``playlist_count`` is not the video count;
* the uploads playlist carries the real count (``YouTubeCatalog.list_uploads``,
  as the backfill uses it) but only video thumbnails.

The avatar is the thumbnail with id ``avatar_uncropped``, served as ``...=s0``
(full size, too big to store); the size is rewritten to ``=s176`` before the
fetch. A URL that does not end in ``=s<digits>`` is skipped, not fetched as-is.
Everything yt-dlp prints is untrusted: each part that does not validate is
"unknown", and one part failing never loses the other. The name is read from
the same tab response as the avatar (no third call); a tab that names a
different channel ID gives no name. The ``@handle`` (#468) is that response's
``uploader_id`` and nothing else: ``channel_url`` is the ``/channel/UC...`` URL and
carries no handle, and ``uploader_url`` is not parsed. It is validated by
``common.youtube_refs.normalise_handle``; a tab for another channel gives none.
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
from common.youtube_refs import normalise_handle, validate_channel_id

_logger = logging.getLogger(__name__)

YTDLP_TIMEOUT_SEC = 45.0
LOGO_SIZE = 176
_SIZE_SUFFIX = re.compile(r"=s[0-9]+$", re.ASCII)
_TITLE_CHARS = 200
_FLAGS = ("--flat-playlist", "--dump-single-json", "--playlist-items", "0", "--no-warnings")


def normalise_title(value: Any) -> str | None:
    """A channel name as stored: NULs removed, stripped, at most 200 characters.

    Anything that is not a non-empty string once cleaned is ``None`` (unknown).
    Shared with ``channel_resolver``.
    """
    if not isinstance(value, str):
        return None
    return value.replace("\x00", "").strip()[:_TITLE_CHARS].strip() or None


def channel_title(info: Any, channel_id: str) -> str | None:
    """The ``channel`` name of a channel-tab ``info`` dict, or ``None`` if unknown.

    The whole tab is ignored when it names a channel ID other than ``channel_id``.
    ``title`` and ``uploader`` are not used: a tab's ``title`` can carry a suffix.
    """
    if not _names_channel(info, channel_id):
        return None
    return normalise_title(info.get("channel"))


def _names_channel(info: Any, channel_id: str) -> bool:
    """False for a non-object, or a tab that names a channel ID other than ``channel_id``."""
    if not isinstance(info, dict):
        return False
    return all(info.get(key) in (None, channel_id) for key in ("channel_id", "id"))


def channel_handle(info: Any, channel_id: str) -> str | None:
    """The ``uploader_id`` handle of a channel-tab ``info`` dict, or ``None`` if unknown.

    Same guard as ``channel_title``: a tab naming another channel ID is ignored.
    """
    if not _names_channel(info, channel_id):
        return None
    return normalise_handle(info.get("uploader_id"))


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

    def channel_tab(self, channel_id: str) -> Any:
        """The decoded channel-tab JSON: one call gives the avatar and the name."""
        stdout = run_ytdlp(
            [*_FLAGS, f"https://www.youtube.com/channel/{channel_id}"],
            timeout=self._timeout,
            runner=self._runner,
            cookie_file=self._cookie_file,
        )
        return decode_ytdlp_json(stdout)

    def avatar_url(self, channel_id: str) -> str | None:
        return avatar_url(self.channel_tab(channel_id))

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
        title: str | None = None
        tab: Any = None
        try:
            tab = self.channel_tab(channel_id)
        except Exception as exc:  # noqa: BLE001 - the other parts must survive
            _logger.warning("channel tab failed: %s", type(exc).__name__)
        title = channel_title(tab, channel_id)
        handle = channel_handle(tab, channel_id)
        try:
            url = avatar_url(tab)
            if url is not None:
                logo = self._logo_fetcher(url)
        except Exception as exc:  # noqa: BLE001 - the other parts must survive
            _logger.warning("channel avatar failed: %s", type(exc).__name__)
        try:
            count = self.video_count(channel_id)
        except Exception as exc:  # noqa: BLE001
            _logger.warning("channel video count failed: %s", type(exc).__name__)
        return ChannelInfo(logo, count, title, handle)
