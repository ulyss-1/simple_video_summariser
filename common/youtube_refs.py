"""YouTube identifier and reference parsing (trust boundary; #31, #40).

Pure functions with no I/O. IDs reach URLs, yt-dlp arguments and the
database, so they are validated here before any request, process or write.
Used by the RSS feed adapter (#26), the channel catalog adapter (#27), the
video metadata adapter, the CLI (#31) and the HTTP API (#40). It lives in
``common/`` so the API can use it without importing an adapter.

Only video hosts are accepted; ``music.youtube.com`` is rejected on purpose
(owner decision, 2026-10-03: the product is about video).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import SplitResult, unquote, urlsplit

# ``UC`` plus 22 characters, 24 in all. Always use ``fullmatch``: unlike
# ``$``, it never accepts a trailing newline.
CHANNEL_ID_PATTERN = re.compile(r"UC[A-Za-z0-9_-]{22}")
VIDEO_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{11}")
# A public, bounded playlist (#342): a user playlist (PL), an album or artist
# mix-in (OL), a channel's uploads (UU) or a favourites list (FL). 12 to 64
# characters in all. Mixes (RD), liked videos (LL) and watch later (WL) are
# personalised, private or endless, so they are not matched.
PLAYLIST_ID_PATTERN = re.compile(r"(?:PL|OL|UU|FL)[A-Za-z0-9_-]{10,62}")
_CHANNEL_ID = CHANNEL_ID_PATTERN
_VIDEO_ID = VIDEO_ID_PATTERN

MAX_REF_CHARS = 2048
_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com"})
_SHORT_HOST = "youtu.be"
_ID_PATH_PREFIXES = ("shorts", "live", "embed")
_SCHEME = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*)://")
_BAD_CHARS = re.compile(r"[\x00-\x20\x7f-\x9f\\]")
_STORED_HANDLE = re.compile(r"@[\w.\-]{1,60}")


def normalise_handle(value: object) -> str | None:
    """A channel ``@handle`` as stored in ``channels.handle`` (#468), or ``None``.

    ``None`` means unknown: the value is not a ``str``, or after NULs are removed
    and whitespace is stripped it does not match ``@`` plus 1 to 60 of ``\\w``
    (Unicode), ``.`` and ``-``. Other control characters, ``%``, spaces, ``<``,
    ``>``, ``&`` and ``/`` therefore make it unknown, never a half-decoded value.
    The ``@`` and the case are kept as YouTube returns them. Pure; the database
    CHECK ``channels_handle_shape_check`` is a weaker mirror of this shape.
    """
    if not isinstance(value, str):
        return None
    cleaned = value.replace("\x00", "").strip()
    return cleaned if _STORED_HANDLE.fullmatch(cleaned) else None


def is_channel_id(value: object) -> bool:
    return isinstance(value, str) and _CHANNEL_ID.fullmatch(value) is not None


def is_video_id(value: object) -> bool:
    """A video ID may start with ``-``; never pass a bare one to a process."""
    return isinstance(value, str) and _VIDEO_ID.fullmatch(value) is not None


def is_playlist_id(value: object) -> bool:
    return isinstance(value, str) and PLAYLIST_ID_PATTERN.fullmatch(value) is not None


def playlist_url(playlist_id: str) -> str:
    """The only form of playlist reference a process may get (#342)."""
    if not is_playlist_id(playlist_id):
        raise ValueError(f"not a YouTube playlist ID: {playlist_id!r}")
    return f"https://www.youtube.com/playlist?list={playlist_id}"


def validate_channel_id(value: object) -> str:
    """Return ``value`` if it is a canonical ``UC...`` channel ID, else ``ValueError``."""
    if not isinstance(value, str) or _CHANNEL_ID.fullmatch(value) is None:
        raise ValueError(f"not a YouTube channel ID: {value!r}")
    return value


def parse_video_ref(text: str) -> str:
    """The 11-character video ID in ``text``, a bare ID or a YouTube video URL.

    Accepts a bare ID, ``watch?v=``, ``youtu.be/`` and ``/shorts/``, ``/live/``,
    ``/embed/`` URLs on ``youtube.com``, ``www.youtube.com``, ``m.youtube.com``
    and ``youtu.be`` only (http, https or no scheme; host case-insensitive).
    Anything else raises ``ValueError`` with a one-line message that never echoes
    more than a short, escaped prefix of the input: channels, playlists,
    handles, other hosts (also ones with a port or user info), other schemes,
    a missing, repeated or empty ``v``, and input over ``MAX_REF_CHARS``.

    Only the returned ID may be passed on. It can start with ``-``, so a
    process must get ``watch_url(id)``, never the bare ID.
    """
    raw = text if isinstance(text, str) else ""
    if len(raw) > MAX_REF_CHARS:
        raise ValueError(f"input is longer than {MAX_REF_CHARS} characters")
    ref = raw.strip()
    if not ref:
        raise ValueError("a video ID or URL is required")
    shown = repr(ref[:60]) + ("..." if len(ref) > 60 else "")
    if is_video_id(ref):
        return ref
    if _BAD_CHARS.search(ref):
        raise ValueError(f"not a YouTube video ID or URL: {shown}")

    parts = _split_url(ref, shown, what="video ID or URL")

    # ``netloc`` keeps user info and a port, so those never match a host.
    host = parts.netloc.lower()
    segments = parts.path.split("/")[1:]
    if segments and segments[-1] == "":
        segments.pop()
    candidate: str | None = None
    if host == _SHORT_HOST:
        if len(segments) == 1:
            candidate = segments[0]
    elif host in _HOSTS:
        if segments == ["watch"]:
            # Raw, not ``parse_qsl``: that would decode ``%51`` into ``Q``.
            values = [p[2:] for p in parts.query.split("&") if p.startswith("v=") or p == "v"]
            if len(values) == 1:
                candidate = values[0]
        elif len(segments) == 2 and segments[0] in _ID_PATH_PREFIXES:
            candidate = segments[1]
    else:
        raise ValueError(f"not a YouTube video URL (host {host[:60]!r}): {shown}")
    if candidate is None or not is_video_id(candidate):
        raise ValueError(f"no single valid video ID in the input: {shown}")
    return candidate


def parse_playlist_ref(text: str) -> str:
    """The playlist ID in ``text``: a bare ID, a ``/playlist?list=`` or a ``watch?v=&list=`` URL.

    Accepts ``youtube.com``, ``www.youtube.com`` and ``m.youtube.com`` (http,
    https or no scheme; host case-insensitive), as ``parse_video_ref`` does. The
    ID must match ``PLAYLIST_ID_PATTERN``: mixes (``RD``), liked videos (``LL``),
    watch later (``WL``) and any other prefix are refused (#342). A missing,
    empty or repeated ``list``, another host (also one with a port or user info),
    another scheme and input over ``MAX_REF_CHARS`` raise ``ValueError`` with a
    one-line message that never echoes more than a short, escaped prefix.

    A process must get ``playlist_url(id)``, never the bare ID.
    """
    raw = text if isinstance(text, str) else ""
    if len(raw) > MAX_REF_CHARS:
        raise ValueError(f"input is longer than {MAX_REF_CHARS} characters")
    ref = raw.strip()
    if not ref:
        raise ValueError("a playlist ID or URL is required")
    shown = repr(ref[:60]) + ("..." if len(ref) > 60 else "")
    if is_playlist_id(ref):
        return ref
    if _BAD_CHARS.search(ref):
        raise ValueError(f"not a YouTube playlist ID or URL: {shown}")

    parts = _split_url(ref, shown, what="playlist ID or URL")
    host = parts.netloc.lower()
    if host not in _HOSTS:
        raise ValueError(f"not a YouTube playlist URL (host {host[:60]!r}): {shown}")
    segments = parts.path.split("/")[1:]
    if segments and segments[-1] == "":
        segments.pop()
    if segments not in (["playlist"], ["watch"]):
        raise ValueError(f"not a YouTube playlist URL: {shown}")
    # Raw, not ``parse_qsl``: that would decode ``%50`` into ``P``.
    values = [p[5:] for p in parts.query.split("&") if p.startswith("list=") or p == "list"]
    if len(values) != 1 or not is_playlist_id(values[0]):
        raise ValueError(f"no single supported playlist ID in the input: {shown}")
    return values[0]


def parse_channel_ref(text: str) -> str:
    """The ``UC...`` channel ID in ``text``, a bare ID or a ``/channel/<id>`` URL.

    Accepts a bare channel ID or ``/channel/<id>`` on ``youtube.com``,
    ``www.youtube.com`` and ``m.youtube.com`` (http, https or no scheme; host
    case-insensitive), optionally followed by ``/``, ``/videos``, a query or a
    fragment. ``@handle``, ``/c/`` and ``/user/`` URLs are rejected: resolving
    them needs a network call (#81). Everything else is rejected as in
    ``parse_video_ref``, with the same short, escaped message.
    """
    raw = text if isinstance(text, str) else ""
    if len(raw) > MAX_REF_CHARS:
        raise ValueError(f"input is longer than {MAX_REF_CHARS} characters")
    ref = raw.strip()
    if not ref:
        raise ValueError("a channel ID or URL is required")
    shown = repr(ref[:60]) + ("..." if len(ref) > 60 else "")
    if is_channel_id(ref):
        return ref
    if ref.startswith("@"):
        raise UnsupportedChannelRef(_CHANNEL_ID_ONLY)
    if _BAD_CHARS.search(ref):
        raise ValueError(f"not a YouTube channel ID or URL: {shown}")

    parts = _split_url(ref, shown, what="channel ID or URL")
    host = parts.netloc.lower()
    if host not in _HOSTS:
        raise ValueError(f"not a YouTube channel URL (host {host[:60]!r}): {shown}")
    segments = parts.path.split("/")[1:]
    if segments and segments[-1] == "":
        segments.pop()
    if segments and (segments[0].startswith("@") or segments[0] in ("c", "user")):
        raise UnsupportedChannelRef(_CHANNEL_ID_ONLY)
    if (
        len(segments) in (2, 3)
        and segments[0] == "channel"
        and (len(segments) == 2 or segments[2] == "videos")
        and is_channel_id(segments[1])
    ):
        return segments[1]
    raise ValueError(f"no valid channel ID in the input: {shown}")


class UnsupportedChannelRef(ValueError):
    """An ``@handle``, ``/c/`` or ``/user/`` reference: valid, but needs a lookup (#81)."""


_CHANNEL_ID_ONLY = (
    "only channel-ID URLs (youtube.com/channel/UC...) are supported, "
    "not @handle, /c/ or /user/ URLs"
)


def _split_url(ref: str, shown: str, *, what: str) -> SplitResult:
    """``ref`` as URL parts; ``https://`` is assumed when there is no scheme.

    Only ``http`` and ``https`` are accepted. A bare ``name:`` prefix
    (``javascript:...``, ``file:x``, ``youtube.com:443/...``) is a scheme or a
    port and is rejected.
    """
    scheme = _SCHEME.match(ref)
    if scheme is not None:
        if scheme.group(1).lower() not in ("http", "https"):
            raise ValueError(f"only http(s) YouTube URLs are accepted: {shown}")
        url = ref
    elif re.match(r"[^/?#]*:", ref):
        raise ValueError(f"not a YouTube {what}: {shown}")
    else:
        url = "https://" + ref
    try:
        return urlsplit(url)
    except ValueError:
        raise ValueError(f"not a YouTube {what}: {shown}") from None


_NAME_TABS = frozenset({"videos", "featured", "streams", "shorts"})
_NAME_KINDS = frozenset({"c", "user"})
_HANDLE_CHARS = (3, 30)
_LEGACY_NAME_CHARS = (1, 100)
_NAME_CHARS = re.compile(r"[\w.-]+")
_NAME_REF_MESSAGE = "not a YouTube channel ID, @handle, /c/ or /user/ reference"


@dataclass(frozen=True, slots=True)
class NameRef:
    """A channel named by ``@handle``, ``/c/<name>`` or ``/user/<name>`` (#81).

    ``kind`` is ``handle``, ``c`` or ``user``. The name is not a channel ID, so
    it needs a lookup before anything else uses it.
    """

    kind: str
    name: str


def parse_channel_input(text: str) -> str | NameRef:
    """The ``UC...`` channel ID in ``text``, or the ``NameRef`` it names (#81).

    Canonical input goes to ``parse_channel_ref`` unchanged, so it never reaches
    the resolver. Otherwise ``text`` is a ``@handle``, or a ``/c/`` or ``/user/``
    URL on the same hosts, with an optional trailing ``/``, one known tab (for
    example ``/videos``) and a query, which are ignored. Names are percent-decoded
    before the character check: a handle is 3-30 characters, a legacy name 1-100,
    each of Unicode letters, digits, ``_``, ``-`` and ``.``.

    Everything else raises ``ValueError`` with a fixed message that never echoes
    the input.
    """
    try:
        return parse_channel_ref(text)
    except UnsupportedChannelRef:
        return _parse_name_ref(text)


def _parse_name_ref(text: str) -> NameRef:
    raw = text if isinstance(text, str) else ""
    if len(raw) > MAX_REF_CHARS:
        raise ValueError(_NAME_REF_MESSAGE)
    ref = raw.strip()
    if not ref or _BAD_CHARS.search(ref):
        raise ValueError(_NAME_REF_MESSAGE)
    if ref.startswith("@"):
        return _checked_name("handle", ref[1:])

    try:
        parts = _split_url(ref, "", what="channel reference")
    except ValueError:
        raise ValueError(_NAME_REF_MESSAGE) from None
    if parts.netloc.lower() not in _HOSTS:
        raise ValueError(_NAME_REF_MESSAGE)
    segments = [unquote(s) for s in parts.path.split("/")[1:]]
    if segments and segments[-1] == "":
        segments.pop()
    if not segments:
        raise ValueError(_NAME_REF_MESSAGE)
    head = segments[0]
    if head.startswith("@"):
        kind, name, rest = "handle", head[1:], segments[1:]
    elif head in _NAME_KINDS and len(segments) >= 2:
        kind, name, rest = head, segments[1], segments[2:]
    else:
        raise ValueError(_NAME_REF_MESSAGE)
    if rest and not (len(rest) == 1 and rest[0] in _NAME_TABS):
        raise ValueError(_NAME_REF_MESSAGE)
    return _checked_name(kind, name)


def _checked_name(kind: str, name: str) -> NameRef:
    low, high = _HANDLE_CHARS if kind == "handle" else _LEGACY_NAME_CHARS
    if not low <= len(name) <= high or _NAME_CHARS.fullmatch(name) is None:
        raise ValueError(_NAME_REF_MESSAGE)
    return NameRef(kind, name)
