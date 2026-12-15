"""The ``channel_info`` planner task (issue #446).

Fills and refreshes each active channel's logo, YouTube video count, YouTube
title (#456) and @handle (#468, for search), never on a request path. The title
and the handle come from the same channel-tab call as the logo; an unknown or
blank one keeps the stored value, a changed title overwrites ``channels.title``
only (never ``custom_title``, #449) and logs ``channel_info.title_changed``, and a
changed handle logs ``channel_info.handle_changed``. Unfollowed channels are not
refreshed. One tick looks at active channels whose
``info_attempted_at`` is NULL or older than ``max_age_sec``, never-attempted
first and then the oldest attempt, at most ``batch_size`` of them, and starts no
new one after ``budget_sec`` on the injected monotonic ``clock`` (the planner
runs its tasks one after another, so a slow YouTube must not hold ``reap``
behind it).

Each channel is fetched with no transaction open, then written by one short
``UPDATE`` (never an upsert: a channel deleted during the fetch stays deleted).
``info_attempted_at`` is always set, so a channel that fails every time is tried
once per ``max_age_sec``, not once per tick; a part that failed keeps its old
value. A failure on one channel is logged with the exception class only and does
not stop the batch.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
import structlog
from psycopg.pq import TransactionStatus

from common.models import ChannelInfo, ChannelInfoSource
from common.repo.channels import list_channels_due_for_info, record_channel_info

_log = structlog.get_logger(__name__)

CHANNEL_INFO_BATCH_SIZE = 10
CHANNEL_INFO_MAX_AGE_SEC = 86400.0
CHANNEL_INFO_BUDGET_SEC = 90.0


def run_channel_info(
    conn: psycopg.Connection[Any],
    source: ChannelInfoSource,
    *,
    batch_size: int = CHANNEL_INFO_BATCH_SIZE,
    max_age_sec: float = CHANNEL_INFO_MAX_AGE_SEC,
    budget_sec: float = CHANNEL_INFO_BUDGET_SEC,
    clock: Callable[[], float] = time.monotonic,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    """Refresh up to ``batch_size`` due channels; return how many were attempted.

    ``conn`` must have no open transaction, so none is held while yt-dlp runs.
    """
    if conn.info.transaction_status != TransactionStatus.IDLE:
        raise RuntimeError("run_channel_info expects a connection with no open transaction")
    started = clock()
    cutoff = now() - timedelta(seconds=max_age_sec)
    with conn.transaction():
        due = list_channels_due_for_info(conn, attempted_before=cutoff, limit=batch_size)
    attempted = 0
    for channel_id in due:
        if clock() - started >= budget_sec:
            break
        attempted += 1
        try:
            info = source.fetch(channel_id)
        except Exception as exc:  # noqa: BLE001 - per-channel isolation; SystemExit passes
            _log.warning(
                "channel_info.failed", channel_id=channel_id, error_class=type(exc).__name__
            )
            info = ChannelInfo(None, None)
        try:
            with conn.transaction():
                written = record_channel_info(
                    conn,
                    channel_id,
                    now=now(),
                    logo=info.logo,
                    video_count=info.video_count,
                    title=info.title,
                    handle=info.handle,
                )
            if written.title_changed:
                _log.info(
                    "channel_info.title_changed",
                    channel_id=channel_id,
                    old_title=written.old_title,
                    new_title=info.title,
                )
            if written.handle_changed:
                _log.info(
                    "channel_info.handle_changed",
                    channel_id=channel_id,
                    old_handle=written.old_handle,
                    new_handle=info.handle,
                )
        except Exception as exc:  # noqa: BLE001
            _log.warning(
                "channel_info.write_failed", channel_id=channel_id, error_class=type(exc).__name__
            )
    if attempted:
        _log.info("channel_info", attempted=attempted)
    return attempted
