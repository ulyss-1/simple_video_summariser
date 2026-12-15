"""Channel repository functions (issue #14, architecture.md §6)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

import psycopg
import structlog

from common.models import Channel, ChannelListItem, ChannelLogo, ChannelPage
from common.repo._hygiene import clean_text
from common.youtube_refs import normalise_handle

_log = structlog.get_logger(__name__)


def display_name_sql(alias: str = "") -> str:
    """The one SQL expression for a channel's display name (#449).

    ``COALESCE(custom_title, title)``: the owner's name, else the YouTube title.
    Every read that shows a channel name uses this, so the rule lives here only.
    ``alias`` is the table alias of ``channels`` in that query, if it has one.
    """
    prefix = f"{alias}." if alias else ""
    return f"COALESCE({prefix}custom_title, {prefix}title)"

FEED_GAP_REASONS = ("suspected", "no_anchor", "listing_window_exhausted")


def add_channel(conn: psycopg.Connection[Any], channel_id: str, title: str | None) -> None:
    """Create an active channel with ``monitor_from = now()``.

    A no-op if ``channel_id`` already has a row, active or not. Calling
    this again for an already-active channel changes nothing, not even
    ``monitor_from``. To also re-activate an inactive channel (one that
    ``upsert_video`` created for an ad-hoc video, or one that was
    deactivated), use ``register_channel``.
    """
    conn.execute(
        """
        INSERT INTO channels (channel_id, title, active, monitor_from)
        VALUES (%s, %s, true, now())
        ON CONFLICT (channel_id) DO NOTHING
        """,
        (channel_id, clean_text(title)),
    )


@dataclass(frozen=True, slots=True)
class RegisteredChannel:
    channel: Channel
    created: bool


def register_channel(conn: psycopg.Connection[Any], channel_id: str) -> RegisteredChannel:
    """Start forward-only monitoring of ``channel_id`` (#40, D9b) in one statement.

    - Unknown channel: inserted with ``active = true`` and ``monitor_from = now()``.
    - Inactive channel: set ``active = true`` and ``monitor_from = now()``, so
      the gap is never backfilled; ``title`` and ``added_at`` are kept.
    - Active channel: nothing changes, not even ``monitor_from``.

    The state change is the single ``INSERT ... ON CONFLICT DO UPDATE ... WHERE``
    statement; an already-active channel is then read back. ``created`` is true
    only for the insert. Concurrent calls for the same new channel are safe:
    ``ON CONFLICT`` waits for the other insert, then takes the no-op path.
    """
    row = conn.execute(
        """
        INSERT INTO channels AS c (channel_id, active, monitor_from)
        VALUES (%(id)s, true, now())
        ON CONFLICT (channel_id) DO UPDATE
            SET active = true, monitor_from = now()
            WHERE c.active = false
        RETURNING c.channel_id, c.title, c.active, c.monitor_from, c.last_polled,
                   c.last_poll_err, c.added_at, c.poll_failing_since, c.poll_failures,
                   c.feed_gap_detected_at, c.feed_gap_reason, (c.xmax = 0) AS created
        """,
        {"id": channel_id},
    ).fetchone()
    if row is not None:
        return RegisteredChannel(channel=_channel(row[:11]), created=bool(row[11]))
    # Already active: the upsert changed nothing and returned nothing. Read it
    # in a new statement, whose snapshot also sees a row a concurrent
    # registration has just committed.
    existing = conn.execute(
        """
        SELECT channel_id, title, active, monitor_from, last_polled, last_poll_err, added_at,
               poll_failing_since, poll_failures, feed_gap_detected_at, feed_gap_reason
        FROM channels WHERE channel_id = %(id)s
        """,
        {"id": channel_id},
    ).fetchone()
    assert existing is not None
    return RegisteredChannel(channel=_channel(existing), created=False)


def channel_exists(conn: psycopg.Connection[Any], channel_id: str) -> bool:
    """Whether ``channel_id`` has a ``channels`` row, active or not."""
    row = conn.execute(
        "SELECT 1 FROM channels WHERE channel_id = %s", (channel_id,)
    ).fetchone()
    return row is not None


def lock_active_channel(conn: psycopg.Connection[Any], channel_id: str) -> bool:
    """Read ``channel_id`` ``FOR SHARE`` and say whether it is still active (#235).

    The discovery guard: planner paths call this first inside the transaction
    that inserts a video. Unfollow takes the same row ``FOR UPDATE``, so an
    insert either holds the share lock and commits before the unfollow, or
    waits for it and then reads ``active = false``. False also for an unknown
    channel. The lock lasts until the surrounding transaction ends.
    """
    row = conn.execute(
        "SELECT active FROM channels WHERE channel_id = %s FOR SHARE", (channel_id,)
    ).fetchone()
    return row is not None and bool(row[0])


def lock_registered_channel(conn: psycopg.Connection[Any], channel_id: str) -> bool:
    """Read ``channel_id`` ``FOR SHARE`` and say whether the row exists, active or not (#339).

    The guard for writes that may run for an unfollowed channel (a backfill, a
    catalog selection) but must not recreate a deleted one: ``delete_channel`` takes the
    row ``FOR NO KEY UPDATE``, so such a write either holds the share lock and
    commits first, or waits and then finds no row. The lock lasts until the
    surrounding transaction ends.
    """
    row = conn.execute(
        "SELECT 1 FROM channels WHERE channel_id = %s FOR SHARE", (channel_id,)
    ).fetchone()
    return row is not None


def lock_channel_for_delete(conn: psycopg.Connection[Any], channel_id: str) -> bool:
    """Lock the ``channels`` row ``FOR NO KEY UPDATE``; whether it exists (#339).

    Not ``FOR UPDATE``: an ingest holding its job lock takes ``KEY SHARE`` on the
    channel through the ``videos`` foreign key, which ``FOR UPDATE`` would deadlock
    with. ``FOR NO KEY UPDATE`` still conflicts with the ``FOR SHARE`` guards.
    """
    row = conn.execute(
        "SELECT 1 FROM channels WHERE channel_id = %s FOR NO KEY UPDATE", (channel_id,)
    ).fetchone()
    return row is not None


def delete_channel_row(conn: psycopg.Connection[Any], channel_id: str) -> None:
    """Delete the ``channels`` row (catalog entries cascade); its videos must be gone (#339)."""
    conn.execute("DELETE FROM channels WHERE channel_id = %s", (channel_id,))


def deactivate_channel(conn: psycopg.Connection[Any], channel_id: str) -> bool | None:
    """Unfollow ``channel_id`` (#235); ``None`` if it has no row, else whether it changed.

    Locks the row ``FOR UPDATE`` first (the channel row precedes any job or
    video row), then, only if it was active, sets ``active = false`` and
    clears the poll-health and feed-gap columns so an unmonitored channel never
    shows as needing attention. ``monitor_from``, ``title``, ``added_at`` and
    ``last_polled`` are kept. The caller owns the transaction.
    """
    row = conn.execute(
        "SELECT active FROM channels WHERE channel_id = %s FOR UPDATE", (channel_id,)
    ).fetchone()
    if row is None:
        return None
    if not row[0]:
        return False
    conn.execute(
        """
        UPDATE channels
        SET active = false, poll_failing_since = NULL, poll_failures = 0,
            last_poll_err = NULL, feed_gap_detected_at = NULL, feed_gap_reason = NULL
        WHERE channel_id = %s
        """,
        (channel_id,),
    )
    return True


@dataclass(frozen=True, slots=True)
class ChannelDetail:
    channel_id: str
    title: str | None  # the display name (#449)
    youtube_title: str | None
    custom_title: str | None
    active: bool
    monitor_from: datetime
    added_at: datetime
    video_count: int
    handle: str | None = None  # stored as YouTube returned it, with the @ (#468, #476)


def get_channel(conn: psycopg.Connection[Any], channel_id: str) -> ChannelDetail | None:
    """One channel with its ``videos`` row count, or ``None`` (#235). Read-only."""
    row = conn.execute(
        """
        SELECT c.channel_id, {display}, c.title, c.custom_title, c.active, c.monitor_from,
               c.added_at, (SELECT count(*) FROM videos v WHERE v.channel_id = c.channel_id),
               c.handle
        FROM channels c WHERE c.channel_id = %s
        """.format(display=display_name_sql("c")),
        (channel_id,),
    ).fetchone()
    if row is None:
        return None
    return _channel_detail(row)


def _channel_detail(row: tuple[Any, ...]) -> ChannelDetail:
    return ChannelDetail(
        row[0], row[1], row[2], row[3], row[4], row[5], row[6], int(row[7]), row[8]
    )


def rename_channel(
    conn: psycopg.Connection[Any], channel_id: str, custom_title: str | None
) -> ChannelDetail | None:
    """Set the owner's name of ``channel_id``; ``None`` clears it (#449).

    One ``UPDATE ... WHERE channel_id = ... RETURNING`` and never an upsert: a
    channel deleted concurrently gives ``None`` and is not recreated. Takes only
    the row lock the ``UPDATE`` takes. ``title`` (the YouTube title) is untouched,
    and this is the only statement that writes ``custom_title``. The caller has
    trimmed and validated the value; the CHECKs are the backstop.
    """
    row = conn.execute(
        """
        UPDATE channels c SET custom_title = %(name)s WHERE c.channel_id = %(id)s
        RETURNING c.channel_id, {display}, c.title, c.custom_title, c.active, c.monitor_from,
                  c.added_at, (SELECT count(*) FROM videos v WHERE v.channel_id = c.channel_id),
                  c.handle
        """.format(display=display_name_sql("c")),
        {"name": custom_title, "id": channel_id},
    ).fetchone()
    return None if row is None else _channel_detail(row)


def list_active_channels(conn: psycopg.Connection[Any]) -> list[Channel]:
    """Every channel with ``active = true``."""
    rows = conn.execute(
        """
        SELECT channel_id, title, active, monitor_from, last_polled,
               last_poll_err, added_at, poll_failing_since, poll_failures,
               feed_gap_detected_at, feed_gap_reason
        FROM channels
        WHERE active = true
        ORDER BY channel_id
        """
    ).fetchall()
    return [_channel(row) for row in rows]


def list_channels(conn: psycopg.Connection[Any], *, offset: int, limit: int) -> ChannelPage:
    """One page of every channel, active or not, plus the total count (#119).

    Ordered by the display name (``COALESCE(custom_title, title)``, #449) ``ASC
    NULLS LAST, channel_id ASC`` (a total order). ``title`` is the display name;
    ``youtube_title`` and ``custom_title`` are the two parts.
    ``video_count`` is the number of ``videos`` rows with that ``channel_id``;
    videos without a channel count nowhere. ``decoded_count`` is how many of
    them have at least one ``analyses`` row (the Library's ``done``). The logo
    bytes are never selected, only ``has_logo`` (#446). Two statements, however large
    ``limit`` is: the page with its counts, and the total.
    """
    rows = conn.execute(
        f"""
        SELECT c.channel_id, c.display, c.active,
               (SELECT count(*) FROM videos v WHERE v.channel_id = c.channel_id),
               c.added_at,
               (SELECT count(*) FROM videos v
                WHERE v.channel_id = c.channel_id
                  AND EXISTS (SELECT 1 FROM analyses a WHERE a.video_id = v.video_id)),
               c.youtube_video_count, c.youtube_checked_at, c.has_logo,
               c.title, c.custom_title, c.handle
        FROM (
            SELECT channel_id, {display_name_sql()} AS display, title, custom_title, handle, active, added_at,
                   youtube_video_count, youtube_checked_at, logo_image IS NOT NULL AS has_logo
            FROM channels
            ORDER BY display ASC NULLS LAST, channel_id ASC
            OFFSET %(offset)s LIMIT %(limit)s
        ) c
        ORDER BY c.display ASC NULLS LAST, c.channel_id ASC
        """,
        {"offset": offset, "limit": limit},
    ).fetchall()
    total_row = conn.execute("SELECT count(*) FROM channels").fetchone()
    assert total_row is not None
    return ChannelPage(
        items=tuple(
            ChannelListItem(
                channel_id=r[0],
                title=r[1],
                active=r[2],
                video_count=int(r[3]),
                added_at=r[4],
                decoded_count=int(r[5]),
                youtube_video_count=r[6],
                youtube_checked_at=r[7],
                has_logo=bool(r[8]),
                youtube_title=r[9],
                custom_title=r[10],
                handle=r[11],
            )
            for r in rows
        ),
        total=int(total_row[0]),
    )


@dataclass(frozen=True, slots=True)
class PollHealth:
    """A channel's failure run after ``record_poll`` (see its docstring)."""

    poll_failing_since: datetime | None
    poll_failures: int


def record_poll(
    conn: psycopg.Connection[Any], channel_id: str, error: str | None = None
) -> PollHealth | None:
    """Record one RSS poll outcome in a single ``UPDATE`` (#34, #90).

    Always sets ``last_polled = now()`` and ``last_poll_err = error`` (``None``
    clears the previous error). The failure-run columns mean:

    - ``poll_failing_since``: when the current run of failed polls started
      (the ``now()`` of its first failure); ``NULL`` when the last poll
      succeeded or the channel was never polled.
    - ``poll_failures``: how many polls in a row have failed; ``0`` iff
      ``poll_failing_since`` is ``NULL``.

    A failure (``error`` is not ``None``) on a healthy channel starts a run
    (``poll_failing_since = now()``, ``poll_failures = 1``); on an already
    failing channel it keeps the start and adds 1. A success resets both. Every
    failure class counts the same. List failing feeds with::

        SELECT channel_id, poll_failing_since, poll_failures, last_poll_err
        FROM channels WHERE poll_failing_since IS NOT NULL
        ORDER BY poll_failing_since

    Returns the two columns as stored after this call, or ``None`` when
    ``channel_id`` has no row.
    """
    row = conn.execute(
        """
        UPDATE channels
        SET last_polled = now(),
            last_poll_err = %(err)s,
            poll_failing_since = CASE WHEN %(failed)s
                THEN coalesce(poll_failing_since, now()) END,
            poll_failures = CASE WHEN %(failed)s THEN poll_failures + 1 ELSE 0 END
        WHERE channel_id = %(id)s
        RETURNING poll_failing_since, poll_failures
        """,
        {"err": clean_text(error), "failed": error is not None, "id": channel_id},
    ).fetchone()
    if row is None:
        return None
    return PollHealth(poll_failing_since=row[0], poll_failures=row[1])


def _channel(row: tuple[Any, ...]) -> Channel:
    (
        channel_id,
        title,
        active,
        monitor_from,
        last_polled,
        last_poll_err,
        added_at,
        poll_failing_since,
        poll_failures,
        feed_gap_detected_at,
        feed_gap_reason,
    ) = row
    return Channel(
        channel_id=channel_id,
        title=title,
        active=active,
        monitor_from=monitor_from,
        last_polled=last_polled,
        last_poll_err=last_poll_err,
        added_at=added_at,
        poll_failing_since=poll_failing_since,
        poll_failures=poll_failures,
        feed_gap_detected_at=feed_gap_detected_at,
        feed_gap_reason=feed_gap_reason,
    )


@dataclass(frozen=True, slots=True)
class FeedGapState:
    detected_at: datetime
    reason: str


@dataclass(frozen=True, slots=True)
class OpsChannel:
    channel_id: str
    title: str | None
    poll_failing_since: datetime | None
    poll_failures: int
    last_poll_err: str | None
    feed_gap_detected_at: datetime | None
    feed_gap_reason: str | None


def _log_gap_transition(
    channel_id: str, previous_reason: str | None, reason: str | None, source: str
) -> None:
    if previous_reason != reason:
        _log.info(
            "channel.feed_gap_state_changed",
            channel_id=channel_id,
            previous_reason=previous_reason,
            reason=reason,
            source=source,
        )


def mark_feed_gap_suspected(
    conn: psycopg.Connection[Any], channel_id: str, *, source: str
) -> FeedGapState | None:
    row = conn.execute(
        """
        WITH previous AS (
            SELECT channel_id, feed_gap_reason FROM channels WHERE channel_id = %s FOR UPDATE
        )
        UPDATE channels c
        SET feed_gap_detected_at = coalesce(c.feed_gap_detected_at, now()),
            feed_gap_reason = 'suspected'
        FROM previous p
        WHERE c.channel_id = p.channel_id
        RETURNING c.feed_gap_detected_at, c.feed_gap_reason, p.feed_gap_reason
        """,
        (channel_id,),
    ).fetchone()
    if row is None:
        return None
    previous = row[2]
    _log_gap_transition(channel_id, previous, "suspected", source)
    return FeedGapState(row[0], row[1])


def set_feed_gap_reason(
    conn: psycopg.Connection[Any], channel_id: str, reason: str, *, source: str
) -> FeedGapState | None:
    if reason not in FEED_GAP_REASONS:
        raise ValueError("invalid feed gap reason")
    row = conn.execute(
        """
        WITH previous AS (
            SELECT channel_id, feed_gap_reason FROM channels
            WHERE channel_id = %(id)s AND feed_gap_reason IS NOT NULL FOR UPDATE
        )
        UPDATE channels c
        SET feed_gap_reason = %(reason)s
        FROM previous p
        WHERE c.channel_id = p.channel_id
        RETURNING c.feed_gap_detected_at, c.feed_gap_reason, p.feed_gap_reason
        """,
        {"id": channel_id, "reason": reason},
    ).fetchone()
    if row is None:
        return None
    previous = row[2]
    _log_gap_transition(channel_id, previous, reason, source)
    return FeedGapState(row[0], row[1])


def clear_feed_gap(
    conn: psycopg.Connection[Any], channel_id: str, *, source: str
) -> FeedGapState | None:
    row = conn.execute(
        """
        WITH previous AS (
            SELECT channel_id, feed_gap_detected_at, feed_gap_reason FROM channels
            WHERE channel_id = %s AND feed_gap_reason IS NOT NULL FOR UPDATE
        )
        UPDATE channels c
        SET feed_gap_detected_at = NULL, feed_gap_reason = NULL
        FROM previous p
        WHERE c.channel_id = p.channel_id
        RETURNING p.feed_gap_detected_at, p.feed_gap_reason
        """,
        (channel_id,),
    ).fetchone()
    if row is None:
        return None
    _log_gap_transition(channel_id, row[1], None, source)
    return FeedGapState(row[0], row[1])


def list_ops_channels(
    conn: psycopg.Connection[Any], *, failing: bool, attention: bool
) -> list[OpsChannel]:
    where = "poll_failing_since IS NOT NULL" if failing else (
        "poll_failing_since IS NOT NULL OR feed_gap_reason IS NOT NULL" if attention else "true"
    )
    display = display_name_sql()
    rows = conn.execute(
        f"""
        SELECT channel_id, {display}, poll_failing_since, poll_failures, last_poll_err,
               feed_gap_detected_at, feed_gap_reason
        FROM channels
        WHERE {where}
        ORDER BY CASE WHEN poll_failing_since IS NOT NULL THEN 0
                      WHEN feed_gap_reason IS NOT NULL THEN 1 ELSE 2 END,
                 CASE WHEN poll_failing_since IS NOT NULL THEN poll_failing_since END ASC,
                 CASE WHEN poll_failing_since IS NULL THEN feed_gap_detected_at END ASC,
                 {display} ASC NULLS LAST, channel_id ASC
        """
    ).fetchall()
    return [OpsChannel(*row) for row in rows]


def feed_gap_counts(conn: psycopg.Connection[Any]) -> dict[str, int]:
    row = conn.execute(
        """
        SELECT count(*) FILTER (WHERE feed_gap_reason = 'suspected'),
               count(*) FILTER (WHERE feed_gap_reason = 'no_anchor'),
               count(*) FILTER (WHERE feed_gap_reason = 'listing_window_exhausted')
        FROM channels
        """
    ).fetchone()
    assert row is not None
    return dict(zip(FEED_GAP_REASONS, (int(value) for value in row), strict=True))


def get_channel_title(conn: psycopg.Connection[Any], channel_id: str) -> str | None:
    """The display name of ``channel_id`` (#45, #449), read-only.

    The owner's name, else the YouTube title. ``None`` for an empty or unknown
    ``channel_id`` and for a channel with neither (or an empty one).
    """
    if not channel_id:
        return None
    row = conn.execute(
        f"SELECT {display_name_sql()} FROM channels WHERE channel_id = %s", (channel_id,)
    ).fetchone()
    if row is None or not row[0]:
        return None
    return str(row[0])


def fill_channel_title(conn: psycopg.Connection[Any], channel_id: str, title: str | None) -> None:
    """Set ``title`` on a channel whose title is NULL; a title already set is kept (#81)."""
    if title is None:
        return
    conn.execute(
        "UPDATE channels SET title = %(title)s WHERE channel_id = %(id)s AND title IS NULL",
        {"id": channel_id, "title": title},
    )


def fill_channel_handle(conn: psycopg.Connection[Any], channel_id: str, handle: str | None) -> None:
    """Set ``handle`` on a channel whose handle is NULL; a stored one is kept (#468).

    ``handle`` goes through ``normalise_handle``: ``None`` and an invalid value
    change nothing. Fill-only, like ``fill_channel_title``, so registering a
    channel again never overwrites a handle the planner refreshed.
    """
    clean = normalise_handle(handle)
    if clean is None:
        return
    conn.execute(
        "UPDATE channels SET handle = %(handle)s WHERE channel_id = %(id)s AND handle IS NULL",
        {"id": channel_id, "handle": clean},
    )


def get_channel_logo(conn: psycopg.Connection[Any], channel_id: str) -> ChannelLogo | None:
    """The stored logo of ``channel_id``, or ``None`` (no logo, or no such channel) (#446)."""
    row = conn.execute(
        "SELECT logo_image, logo_content_type FROM channels"
        " WHERE channel_id = %s AND logo_image IS NOT NULL",
        (channel_id,),
    ).fetchone()
    if row is None:
        return None
    return ChannelLogo(bytes(row[0]), row[1])


def list_channels_due_for_info(
    conn: psycopg.Connection[Any], *, attempted_before: datetime, limit: int
) -> list[str]:
    """Active channels never attempted, then those last attempted before the cutoff (#446).

    Never-attempted first, then the oldest attempt; at most ``limit``.
    """
    rows = conn.execute(
        """
        SELECT channel_id FROM channels
        WHERE active = true
          AND (info_attempted_at IS NULL OR info_attempted_at < %s)
        ORDER BY info_attempted_at ASC NULLS FIRST, channel_id ASC
        LIMIT %s
        """,
        (attempted_before, limit),
    ).fetchall()
    return [r[0] for r in rows]


@dataclass(frozen=True, slots=True)
class ChannelInfoWrite:
    """What ``record_channel_info`` did; falsy when the channel no longer exists."""

    found: bool
    title_changed: bool = False
    old_title: str | None = None  # the stored title the same statement replaced
    handle_changed: bool = False
    old_handle: str | None = None  # the stored handle the same statement replaced

    def __bool__(self) -> bool:
        return self.found


def record_channel_info(
    conn: psycopg.Connection[Any],
    channel_id: str,
    *,
    now: datetime,
    logo: ChannelLogo | None,
    video_count: int | None,
    title: str | None = None,
    handle: str | None = None,
) -> ChannelInfoWrite:
    """Store one refresh outcome with a single ``UPDATE``; falsy if the channel is gone (#446).

    ``info_attempted_at`` is always set. The logo columns move together and only
    with a ``logo``; the count and its check time move together and only with a
    ``video_count``; ``title`` (#456) overwrites the stored YouTube title only when
    it is not blank, and ``handle`` (#468) only when ``normalise_handle`` accepts it
    (an invalid one is dropped here, so it can never fail the CHECK and lose the
    other parts). A part that is ``None`` keeps its old value. Never an upsert,
    so a channel deleted during the fetch is not recreated. ``custom_title`` is
    never mentioned: ``rename_channel`` is its only writer (#449).

    The result says whether the stored title and handle changed and what they were;
    the old values are read by the same statement (a locking CTE), so it is right under a
    concurrent write.
    """
    sets = ["info_attempted_at = %(now)s"]
    params: dict[str, Any] = {"now": now, "channel_id": channel_id}
    if logo is not None:
        sets += [
            "logo_image = %(image)s",
            "logo_content_type = %(ctype)s",
            "logo_fetched_at = %(now)s",
        ]
        params |= {"image": logo.image, "ctype": logo.content_type}
    if video_count is not None:
        sets += ["youtube_video_count = %(count)s", "youtube_checked_at = %(now)s"]
        params["count"] = video_count
    new_title = clean_text(title)
    if new_title is not None and new_title.strip():
        sets.append("title = %(title)s")
        params["title"] = new_title
    else:
        new_title = None
    new_handle = normalise_handle(handle)
    if new_handle is not None:
        sets.append("handle = %(handle)s")
        params["handle"] = new_handle
    row = conn.execute(
        "WITH old AS (SELECT title, handle FROM channels"
        " WHERE channel_id = %(channel_id)s FOR UPDATE)"
        f" UPDATE channels SET {', '.join(sets)} FROM old"
        " WHERE channels.channel_id = %(channel_id)s RETURNING old.title, old.handle",
        params,
    ).fetchone()
    if row is None:
        return ChannelInfoWrite(False)
    old, old_handle = row
    return ChannelInfoWrite(
        True,
        new_title is not None and new_title != old,
        old,
        new_handle is not None and new_handle != old_handle,
        old_handle,
    )
