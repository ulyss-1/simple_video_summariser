"""``channels.handle`` in the repository layer (#468): ``record_channel_info`` and the fill."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest

from common.models import ChannelInfo
from common.repo import channels as channels_repo
from common.repo.channels import fill_channel_handle, record_channel_info

pytestmark = pytest.mark.integration

CH = "UC" + "k" * 22
NOW = datetime(2026, 12, 1, tzinfo=UTC)


def _seed(conn: psycopg.Connection[Any], handle: str | None = None) -> None:
    conn.execute(
        "INSERT INTO channels (channel_id, title, custom_title, handle)"
        " VALUES (%s, 'Alpha', 'Mine', %s)",
        (CH, handle),
    )


def _handle(conn: psycopg.Connection[Any]) -> str | None:
    row = conn.execute("SELECT handle FROM channels WHERE channel_id = %s", (CH,)).fetchone()
    assert row is not None
    return row[0]  # type: ignore[no-any-return]


def test_channel_info_keeps_working_with_three_arguments() -> None:
    info = ChannelInfo(None, 3, "T")

    assert info.handle is None
    assert ChannelInfo(None, 3, "T", "@h").handle == "@h"


def test_a_handle_is_written_by_the_one_update_with_the_other_parts(
    conn: psycopg.Connection[Any],
) -> None:
    _seed(conn, "@Old")

    written = record_channel_info(
        conn, CH, now=NOW, logo=None, video_count=7, title="Beta", handle="@New"
    )

    assert (written.found, written.handle_changed, written.old_handle) == (True, True, "@Old")
    assert written.title_changed
    row = conn.execute(
        "SELECT handle, title, youtube_video_count, info_attempted_at, custom_title"
        " FROM channels WHERE channel_id = %s",
        (CH,),
    ).fetchone()
    assert row == ("@New", "Beta", 7, NOW, "Mine")


def test_a_null_handle_is_filled_and_reported_as_a_change_from_none(
    conn: psycopg.Connection[Any],
) -> None:
    _seed(conn)

    written = record_channel_info(conn, CH, now=NOW, logo=None, video_count=None, handle="@New")

    assert (written.handle_changed, written.old_handle) == (True, None)
    assert _handle(conn) == "@New"


def test_the_same_handle_reports_no_change(conn: psycopg.Connection[Any]) -> None:
    _seed(conn, "@Same")

    written = record_channel_info(conn, CH, now=NOW, logo=None, video_count=None, handle="@Same")

    assert (written.handle_changed, written.old_handle) == (False, "@Same")


def test_an_unknown_handle_keeps_the_stored_one(conn: psycopg.Connection[Any]) -> None:
    _seed(conn, "@Keep")

    written = record_channel_info(conn, CH, now=NOW, logo=None, video_count=5, handle=None)

    assert (written.found, written.handle_changed, written.old_handle) == (True, False, "@Keep")
    assert _handle(conn) == "@Keep"


@pytest.mark.parametrize("bad", ["bad handle", "", "@", "veritasium", "@a<b", "@" + "x" * 61])
def test_an_invalid_handle_is_dropped_and_the_rest_of_the_row_still_updates(
    conn: psycopg.Connection[Any], bad: str
) -> None:
    _seed(conn, "@Keep")

    written = record_channel_info(
        conn, CH, now=NOW, logo=None, video_count=9, title="Beta", handle=bad
    )

    assert (written.found, written.handle_changed) == (True, False)
    assert _handle(conn) == "@Keep"
    row = conn.execute(
        "SELECT title, youtube_video_count FROM channels WHERE channel_id = %s", (CH,)
    ).fetchone()
    assert row == ("Beta", 9)


def test_a_handle_is_normalised_before_it_is_stored(conn: psycopg.Connection[Any]) -> None:
    _seed(conn)

    record_channel_info(conn, CH, now=NOW, logo=None, video_count=None, handle="  @Padded\x00 ")

    assert _handle(conn) == "@Padded"


def test_a_deleted_channel_is_not_recreated_by_a_handle_write(
    conn: psycopg.Connection[Any],
) -> None:
    written = record_channel_info(conn, CH, now=NOW, logo=None, video_count=None, handle="@Gone")

    assert not written
    assert conn.execute("SELECT count(*) FROM channels").fetchone() == (0,)


def test_the_statement_never_names_custom_title() -> None:
    import inspect

    assert "custom_title" not in inspect.getsource(record_channel_info).split('"""')[2]


def test_fill_sets_only_a_null_handle_and_never_overwrites(
    conn: psycopg.Connection[Any],
) -> None:
    _seed(conn)

    fill_channel_handle(conn, CH, "@First")
    fill_channel_handle(conn, CH, "@Second")

    assert _handle(conn) == "@First"


@pytest.mark.parametrize("ignored", [None, "", "bad handle", "veritasium", "@a/b"])
def test_fill_ignores_none_and_an_invalid_value(
    conn: psycopg.Connection[Any], ignored: str | None
) -> None:
    _seed(conn)

    fill_channel_handle(conn, CH, ignored)

    assert _handle(conn) is None


def test_fill_for_an_unknown_channel_creates_nothing(conn: psycopg.Connection[Any]) -> None:
    fill_channel_handle(conn, CH, "@Ghost")

    assert conn.execute("SELECT count(*) FROM channels").fetchone() == (0,)


def test_the_list_and_detail_objects_do_not_carry_the_handle(
    conn: psycopg.Connection[Any],
) -> None:
    _seed(conn, "@Hidden")

    detail = channels_repo.get_channel(conn, CH)
    page = channels_repo.list_channels(conn, offset=0, limit=10)

    assert detail is not None
    assert not hasattr(detail, "handle")
    assert not any(hasattr(item, "handle") for item in page.items)
