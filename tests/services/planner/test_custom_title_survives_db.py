"""Every writer of ``channels.title`` leaves the owner's ``custom_title`` alone (#449).

The title refresh (#456) now exists in ``record_channel_info`` and ``run_channel_info``;
besides it and the fill of a NULL, no path writes ``channels.title``. This pins that each
writes only ``title`` and that ``rename_channel`` is the only writer of ``custom_title``.
Needs Postgres. Two channels at most, one video.
"""

from __future__ import annotations

import pathlib
import re
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from pydantic import SecretStr

from common.config import Settings
from common.models import (
    CatalogEntry,
    ChannelCatalog,
    ChannelInfo,
    FeedEntry,
    VideoMeta,
)
from common.queue import PostgresQueue
from common.repo.channels import (
    add_channel,
    display_name_sql,
    fill_channel_title,
    get_channel,
    record_channel_info,
    record_poll,
    register_channel,
)
from common.repo.videos import upsert_video
from services.planner.channel_info import run_channel_info
from services.planner.poll import poll_channels
from services.planner.reconcile import reconcile_channels

pytestmark = pytest.mark.integration

CH = "UC" + "m" * 22
NOW = datetime(2026, 12, 1, tzinfo=UTC)
LATER = datetime(2026, 12, 2, tzinfo=UTC)
MINE = "Mine"


@pytest.fixture
def db(head_dsn: str) -> Any:
    with psycopg.connect(head_dsn, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO channels (channel_id, title, custom_title, active, monitor_from)"
            " VALUES (%s, NULL, %s, true, %s)",
            (CH, MINE, NOW),
        )
        yield conn


def _stored(db: psycopg.Connection[Any]) -> tuple[str | None, str | None, str | None]:
    row = db.execute(
        f"SELECT title, custom_title, {display_name_sql()} FROM channels WHERE channel_id = %s",
        (CH,),
    ).fetchone()
    assert row is not None
    return (row[0], row[1], row[2])


def _queue(conn: psycopg.Connection[Any]) -> PostgresQueue:
    return PostgresQueue(conn, settings=Settings(DATABASE_URL=SecretStr("postgresql://u:p@h/db")))


def test_fill_channel_title_learns_the_youtube_title_beneath_the_custom_name(
    db: psycopg.Connection[Any],
) -> None:
    fill_channel_title(db, CH, "Foo")
    fill_channel_title(db, CH, "Changed")  # a title already set is kept

    assert _stored(db) == ("Foo", MINE, MINE)


def test_add_channel_and_register_channel_keep_the_custom_name(
    db: psycopg.Connection[Any],
) -> None:
    add_channel(db, CH, "Other")  # an existing row is a no-op
    assert _stored(db) == (None, MINE, MINE)

    db.execute("UPDATE channels SET active = false WHERE channel_id = %s", (CH,))
    registered = register_channel(db, CH)  # re-follow

    assert registered.channel.active
    assert _stored(db) == (None, MINE, MINE)


def test_upsert_video_keeps_the_custom_name(db: psycopg.Connection[Any]) -> None:
    meta = VideoMeta(
        video_id="vid00000001",
        channel_id=CH,
        title="T",
        description="",
        duration_sec=60,
        published_at=NOW,
        language="en",
        live_status=None,
        manual_subtitle_langs=(),
        auto_caption_langs=(),
    )

    upsert_video(db, meta, "adhoc")

    assert _stored(db) == (None, MINE, MINE)


def test_record_channel_info_keeps_the_custom_name(db: psycopg.Connection[Any]) -> None:
    assert record_channel_info(db, CH, now=NOW, logo=None, video_count=7)

    assert _stored(db) == (None, MINE, MINE)


def test_record_channel_info_refreshes_the_title_and_keeps_the_custom_name(
    db: psycopg.Connection[Any],
) -> None:
    assert record_channel_info(db, CH, now=NOW, logo=None, video_count=7, title="New Name")

    assert _stored(db) == ("New Name", MINE, MINE)


class _Source:
    def fetch(self, channel_id: str) -> ChannelInfo:
        return ChannelInfo(None, None, "Renamed")


def test_run_channel_info_refreshes_the_title_beneath_the_custom_name(
    db: psycopg.Connection[Any],
) -> None:
    db.execute("UPDATE channels SET title = 'Old' WHERE channel_id = %s", (CH,))

    assert run_channel_info(db, _Source(), now=lambda: NOW) == 1

    assert _stored(db) == ("Renamed", MINE, MINE)


def test_run_channel_info_without_a_custom_name_shows_the_new_title(
    db: psycopg.Connection[Any],
) -> None:
    db.execute("UPDATE channels SET title = 'Old', custom_title = NULL WHERE channel_id = %s", (CH,))

    run_channel_info(db, _Source(), now=lambda: NOW)

    assert _stored(db) == ("Renamed", None, "Renamed")


def test_rename_channel_is_the_only_statement_that_assigns_custom_title() -> None:
    root = pathlib.Path(__file__).resolve().parents[3]
    # `SET ... custom_title =` inside one string literal, or an INSERT naming the column
    writes = re.compile(
        r"\bSET\b[^\"']*?\bcustom_title\s*=|INSERT\s+INTO\s+channels\s*\([^)]*custom_title",
        re.IGNORECASE,
    )
    hits = [
        path.relative_to(root).as_posix()
        for folder in ("common", "services")
        for path in sorted((root / folder).rglob("*.py"))
        if writes.search(path.read_text(encoding="utf-8"))
    ]
    assert hits == ["common/repo/channels.py"]
    channels_src = (root / "common/repo/channels.py").read_text(encoding="utf-8")
    assert len(writes.findall(channels_src)) == 1
    assert writes.search(channels_src[channels_src.index("def rename_channel") :]) is not None


def test_record_poll_and_poll_channels_keep_the_custom_name(db: psycopg.Connection[Any]) -> None:
    record_poll(db, CH, "boom")

    class Feed:
        def fetch(self, channel_id: str) -> list[FeedEntry]:
            return [FeedEntry("vid00000002", channel_id, "Feed title", LATER)]

    poll_channels(db, Feed(), _queue(db))

    assert _stored(db) == (None, MINE, MINE)
    assert db.execute("SELECT count(*) FROM videos WHERE channel_id = %s", (CH,)).fetchone() == (1,)


def test_reconcile_channels_keeps_the_custom_name(db: psycopg.Connection[Any]) -> None:
    class Catalog:
        def list_uploads(self, channel_id: str, *, limit: int) -> ChannelCatalog:
            entries = (CatalogEntry("vid00000003", "Listed", 100),)
            return ChannelCatalog(channel_id, entries, 1)

    reconcile_channels(db, Catalog(), _queue(db), clock=lambda: 0.0)

    assert _stored(db) == (None, MINE, MINE)


def test_get_channel_reports_the_display_name_and_both_parts(db: psycopg.Connection[Any]) -> None:
    fill_channel_title(db, CH, "Foo")

    detail = get_channel(db, CH)

    assert detail is not None
    assert (detail.title, detail.youtube_title, detail.custom_title) == (MINE, "Foo", MINE)
