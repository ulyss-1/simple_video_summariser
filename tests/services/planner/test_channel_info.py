"""The ``channel_info`` task: bounded, failure-isolated, outside transactions (#446).

Needs Postgres. The source is a fake; no yt-dlp, no network.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import psycopg
import pytest
from psycopg.pq import TransactionStatus
from structlog.testing import capture_logs

from common.models import ChannelInfo, ChannelLogo
from services.planner.channel_info import run_channel_info

pytestmark = pytest.mark.integration

A, B, C = "UC" + "a" * 22, "UC" + "b" * 22, "UC" + "c" * 22
NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
DAY = 86400.0
LOGO = ChannelLogo(b"\xff\xd8\xff\xe0" + b"j" * 20, "image/jpeg")


class FakeSource:
    def __init__(
        self, by_id: dict[str, Any] | None = None, *, conn: psycopg.Connection[Any] | None = None
    ) -> None:
        self.by_id = by_id or {}
        self.conn = conn
        self.fetched: list[str] = []
        self.statuses: list[TransactionStatus] = []

    def fetch(self, channel_id: str) -> ChannelInfo:
        self.fetched.append(channel_id)
        if self.conn is not None:
            self.statuses.append(self.conn.info.transaction_status)
        result = self.by_id.get(channel_id, ChannelInfo(LOGO, 10))
        if isinstance(result, BaseException):
            raise result
        assert isinstance(result, ChannelInfo)
        return result


class Clock:
    """A monotonic clock that advances ``step`` per reading."""

    def __init__(self, step: float = 0.0) -> None:
        self.t = 0.0
        self.step = step

    def __call__(self) -> float:
        value = self.t
        self.t += self.step
        return value


@pytest.fixture
def db(head_dsn: str) -> Iterator[psycopg.Connection[Any]]:
    with psycopg.connect(head_dsn, autocommit=True) as conn:
        for cid in (A, B, C):
            conn.execute(
                "INSERT INTO channels (channel_id, title) VALUES (%s, %s)", (cid, cid[:4])
            )
        yield conn


def _run(db: psycopg.Connection[Any], source: Any, **kw: Any) -> int:
    kw.setdefault("now", lambda: NOW)
    return run_channel_info(db, source, **kw)


def _row(db: psycopg.Connection[Any], cid: str) -> tuple[Any, ...]:
    row = db.execute(
        "SELECT logo_content_type, youtube_video_count, youtube_checked_at, info_attempted_at"
        " FROM channels WHERE channel_id = %s",
        (cid,),
    ).fetchone()
    assert row is not None
    return tuple(row)


def test_a_tick_fills_every_pre_existing_active_channel_with_all_six_columns_null(
    db: psycopg.Connection[Any],
) -> None:
    assert db.execute("SELECT count(*) FROM channels WHERE info_attempted_at IS NOT NULL").fetchone() == (0,)
    source = FakeSource(conn=db)

    assert _run(db, source) == 3

    assert sorted(source.fetched) == [A, B, C]
    for cid in (A, B, C):
        assert _row(db, cid) == ("image/jpeg", 10, NOW, NOW)


def test_no_transaction_is_open_while_a_channel_is_fetched(db: psycopg.Connection[Any]) -> None:
    source = FakeSource(conn=db)

    _run(db, source)

    assert source.statuses == [TransactionStatus.IDLE] * 3


def test_a_connection_with_an_open_transaction_is_refused(db: psycopg.Connection[Any]) -> None:
    db.autocommit = False
    db.execute("SELECT 1")
    source = FakeSource()

    with pytest.raises(RuntimeError, match="no open transaction"):
        _run(db, source)

    assert source.fetched == []
    db.rollback()


def test_the_batch_size_bounds_a_tick_and_the_rest_wait_for_the_next(
    db: psycopg.Connection[Any],
) -> None:
    source = FakeSource()

    assert _run(db, source, batch_size=2) == 2
    assert _run(db, source, batch_size=2) == 1  # the one channel left; the others are fresh

    assert sorted(source.fetched) == [A, B, C]


def test_no_new_channel_is_started_after_the_time_budget(db: psycopg.Connection[Any]) -> None:
    source = FakeSource()
    clock = Clock(step=40.0)  # readings: start 0, then 40, 80, 120 ...

    assert _run(db, source, budget_sec=90.0, clock=clock) == 2

    assert len(source.fetched) == 2


def test_never_attempted_channels_come_first_then_the_oldest_attempt(
    db: psycopg.Connection[Any],
) -> None:
    db.execute("UPDATE channels SET info_attempted_at = %s WHERE channel_id = %s", (NOW - timedelta(days=9), B))
    db.execute("UPDATE channels SET info_attempted_at = %s WHERE channel_id = %s", (NOW - timedelta(days=3), A))
    source = FakeSource()

    _run(db, source, batch_size=2, max_age_sec=DAY)

    assert source.fetched == [C, B]  # C never attempted, then B (oldest) before A


def test_a_channel_attempted_within_the_max_age_is_left_alone_and_an_older_one_is_not(
    db: psycopg.Connection[Any],
) -> None:
    db.execute("UPDATE channels SET info_attempted_at = %s WHERE channel_id = %s", (NOW - timedelta(seconds=50), A))
    db.execute("UPDATE channels SET info_attempted_at = %s WHERE channel_id = %s", (NOW - timedelta(seconds=500), B))
    source = FakeSource()

    _run(db, source, max_age_sec=100.0)

    assert sorted(source.fetched) == [B, C]


def test_inactive_channels_are_not_considered(db: psycopg.Connection[Any]) -> None:
    db.execute("UPDATE channels SET active = false WHERE channel_id = %s", (A,))
    source = FakeSource()

    _run(db, source)

    assert sorted(source.fetched) == [B, C]
    assert _row(db, A) == (None, None, None, None)


def test_a_channel_that_always_fails_is_tried_once_per_max_age_not_once_per_tick(
    db: psycopg.Connection[Any],
) -> None:
    db.execute("DELETE FROM channels WHERE channel_id <> %s", (A,))
    source = FakeSource({A: RuntimeError("boom")})

    assert _run(db, source) == 1
    assert _run(db, source) == 0  # still within the max age: no second call

    assert source.fetched == [A]
    assert _row(db, A) == (None, None, None, NOW)  # attempted, nothing else


def test_a_failure_is_isolated_and_logged_with_the_class_only(
    db: psycopg.Connection[Any],
) -> None:
    source = FakeSource({B: RuntimeError("secret upstream text")})

    with capture_logs() as logs:
        assert _run(db, source) == 3

    assert _row(db, A) == ("image/jpeg", 10, NOW, NOW)
    assert _row(db, B) == (None, None, None, NOW)
    assert _row(db, C) == ("image/jpeg", 10, NOW, NOW)
    failed = [e for e in logs if e["event"] == "channel_info.failed"]
    assert [(e["channel_id"], e["error_class"]) for e in failed] == [(B, "RuntimeError")]
    assert "secret upstream text" not in str(logs)


def test_system_exit_is_not_swallowed(db: psycopg.Connection[Any]) -> None:
    source = FakeSource({A: SystemExit(1)})

    with pytest.raises(SystemExit):
        _run(db, source)


def test_a_partial_result_keeps_the_old_value_of_the_part_that_failed(
    db: psycopg.Connection[Any],
) -> None:
    db.execute("DELETE FROM channels WHERE channel_id <> %s", (A,))
    _run(db, FakeSource({A: ChannelInfo(LOGO, 10)}))

    later = NOW + timedelta(days=2)
    _run(db, FakeSource({A: ChannelInfo(None, 12)}), now=lambda: later)
    assert _row(db, A) == ("image/jpeg", 12, later, later)

    latest = NOW + timedelta(days=4)
    _run(db, FakeSource({A: ChannelInfo(None, None)}), now=lambda: latest)
    assert _row(db, A) == ("image/jpeg", 12, later, latest)


def test_a_channel_deleted_during_the_fetch_is_not_recreated(db: psycopg.Connection[Any]) -> None:
    class Deleting(FakeSource):
        def fetch(self, channel_id: str) -> ChannelInfo:
            db.execute("DELETE FROM channels WHERE channel_id = %s", (channel_id,))
            return super().fetch(channel_id)

    _run(db, Deleting())

    assert db.execute("SELECT count(*) FROM channels").fetchone() == (0,)


def _title(db: psycopg.Connection[Any], cid: str) -> str | None:
    row = db.execute("SELECT title FROM channels WHERE channel_id = %s", (cid,)).fetchone()
    assert row is not None
    return row[0]  # type: ignore[no-any-return]


def test_a_new_title_updates_the_channel_and_a_second_tick_does_not_fetch_again(
    db: psycopg.Connection[Any],
) -> None:
    source = FakeSource({A: ChannelInfo(LOGO, 10, "Renamed")})

    _run(db, source, max_age_sec=DAY)
    assert _title(db, A) == "Renamed"
    assert _title(db, B) == B[:4]  # no title from the source: kept

    source.by_id = {A: ChannelInfo(LOGO, 10, "Renamed again")}
    _run(db, source, max_age_sec=DAY)

    assert source.fetched.count(A) == 1
    assert _title(db, A) == "Renamed"


def test_an_unknown_title_keeps_the_stored_one_and_still_stamps_the_attempt(
    db: psycopg.Connection[Any],
) -> None:
    _run(db, FakeSource({A: ChannelInfo(LOGO, 10, None)}))

    assert _title(db, A) == A[:4]
    assert _row(db, A)[3] == NOW


def test_a_source_that_raises_keeps_that_title_and_the_next_channel_still_updates(
    db: psycopg.Connection[Any],
) -> None:
    source = FakeSource({A: RuntimeError("boom"), B: ChannelInfo(None, None, "Bee")})

    _run(db, source)

    assert _title(db, A) == A[:4]
    assert _title(db, B) == "Bee"


def test_an_inactive_channels_title_is_not_changed_and_never_fetched(
    db: psycopg.Connection[Any],
) -> None:
    db.execute("DELETE FROM channels WHERE channel_id <> %s", (A,))
    db.execute("UPDATE channels SET active = false WHERE channel_id = %s", (A,))
    source = FakeSource({A: ChannelInfo(LOGO, 10, "Renamed")})

    assert _run(db, source) == 0

    assert source.fetched == []
    assert _title(db, A) == A[:4]


def test_a_changed_title_logs_once_with_both_names_and_never_the_custom_name(
    db: psycopg.Connection[Any],
) -> None:
    db.execute("UPDATE channels SET custom_title = 'Secret Mine' WHERE channel_id = %s", (A,))
    db.execute("UPDATE channels SET title = 'Same' WHERE channel_id = %s", (B,))
    source = FakeSource(
        {A: ChannelInfo(LOGO, 10, "Renamed"), B: ChannelInfo(LOGO, 10, "Same")}  # C: unknown
    )

    with capture_logs() as logs:
        _run(db, source)

    changed = [e for e in logs if e["event"] == "channel_info.title_changed"]
    assert [(e["channel_id"], e["old_title"], e["new_title"]) for e in changed] == [
        (A, A[:4], "Renamed")
    ]
    assert [e for e in logs if e["event"] == "channel_info"] == [
        {"event": "channel_info", "attempted": 3, "log_level": "info"}
    ]
    assert "Secret Mine" not in str(logs)


def test_the_title_is_written_with_no_extra_query_between_the_fetch_and_the_write(
    db: psycopg.Connection[Any],
) -> None:
    statuses: list[TransactionStatus] = []

    class Watching(FakeSource):
        def fetch(self, channel_id: str) -> ChannelInfo:
            statuses.append(db.info.transaction_status)
            return ChannelInfo(LOGO, 10, "New " + channel_id[2:4])

    _run(db, Watching())

    assert statuses == [TransactionStatus.IDLE] * 3
    assert _title(db, A) == "New aa"


def test_the_task_is_registered_with_its_own_lock_and_interval() -> None:
    from common.config import Settings
    from services.planner import main as planner_main

    settings = Settings(DATABASE_URL="postgresql://u:p@h/db", CHANNEL_INFO_INTERVAL_SEC=77)  # type: ignore[arg-type]

    tasks = {t.name: t for t in planner_main.build_registry(settings, lambda: None)}  # type: ignore[arg-type,return-value]

    assert tasks["channel_info"].interval_sec == 77
    assert planner_main.LOCK_KEYS["channel_info"] == (planner_main.LOCK_NAMESPACE, 11)


# --- the @handle (#468) ---


def _stored_handle(db: psycopg.Connection[Any], cid: str) -> str | None:
    row = db.execute("SELECT handle FROM channels WHERE channel_id = %s", (cid,)).fetchone()
    assert row is not None
    return row[0]  # type: ignore[no-any-return]


class _RecordingCursor(psycopg.Cursor[Any]):
    queries: ClassVar[list[str]] = []

    def execute(self, query: Any, *args: Any, **kwargs: Any) -> Any:
        type(self).queries.append(str(query))
        return super().execute(query, *args, **kwargs)


def test_a_fetched_handle_is_stored_in_the_same_single_update_as_the_rest(
    head_dsn: str, db: psycopg.Connection[Any]
) -> None:
    db.execute("DELETE FROM channels WHERE channel_id <> %s", (A,))
    source = FakeSource({A: ChannelInfo(LOGO, 10, "Renamed", "@Alpha")})
    _RecordingCursor.queries = []

    with psycopg.connect(head_dsn, autocommit=True, cursor_factory=_RecordingCursor) as counted:
        _run(counted, source)

    updates = [q for q in _RecordingCursor.queries if "UPDATE channels" in q]
    assert len(updates) == 1
    assert all(f in updates[0] for f in ("handle =", "title =", "logo_image =", "youtube_video_count ="))
    assert _stored_handle(db, A) == "@Alpha"
    assert (_title(db, A), _row(db, A)) == ("Renamed", ("image/jpeg", 10, NOW, NOW))


def test_an_unknown_handle_keeps_the_stored_one_and_still_stamps_the_attempt(
    db: psycopg.Connection[Any],
) -> None:
    db.execute("UPDATE channels SET handle = '@Keep' WHERE channel_id IN (%s, %s)", (A, B))
    source = FakeSource({A: ChannelInfo(LOGO, 10, None, None), B: RuntimeError("boom")})

    with capture_logs() as logs:
        _run(db, source)

    assert _stored_handle(db, A) == "@Keep"
    assert _stored_handle(db, B) == "@Keep"  # the whole fetch raised
    assert _row(db, A)[3] == NOW and _row(db, B)[3] == NOW
    assert [e for e in logs if e["event"] == "channel_info.handle_changed"] == []


def test_a_changed_handle_overwrites_and_logs_once_and_an_unchanged_one_logs_nothing(
    db: psycopg.Connection[Any],
) -> None:
    db.execute("UPDATE channels SET handle = '@Old', custom_title = 'Secret Mine'"
               " WHERE channel_id = %s", (A,))
    db.execute("UPDATE channels SET handle = '@Same' WHERE channel_id = %s", (B,))
    source = FakeSource(
        {
            A: ChannelInfo(LOGO, 10, None, "@New"),
            B: ChannelInfo(LOGO, 10, None, "@Same"),
            C: ChannelInfo(LOGO, 10, None, "@Fresh"),  # NULL before: a change from None
        }
    )

    with capture_logs() as logs:
        _run(db, source)

    changed = [e for e in logs if e["event"] == "channel_info.handle_changed"]
    assert sorted((e["channel_id"], e["old_handle"], e["new_handle"]) for e in changed) == [
        (A, "@Old", "@New"),
        (C, None, "@Fresh"),
    ]
    assert {e["log_level"] for e in changed} == {"info"}
    assert "Secret Mine" not in str(logs)
    assert [_stored_handle(db, c) for c in (A, B, C)] == ["@New", "@Same", "@Fresh"]


def test_an_unfollowed_channel_is_not_refreshed_and_keeps_its_handle(
    db: psycopg.Connection[Any],
) -> None:
    db.execute("DELETE FROM channels WHERE channel_id <> %s", (A,))
    db.execute("UPDATE channels SET active = false, handle = '@Kept' WHERE channel_id = %s", (A,))
    source = FakeSource({A: ChannelInfo(LOGO, 10, None, "@Other")})

    assert _run(db, source) == 0

    assert source.fetched == []
    assert _stored_handle(db, A) == "@Kept"


def test_a_refresh_reindexes_the_videos_in_the_same_write_and_keeps_the_custom_name(
    db: psycopg.Connection[Any],
) -> None:
    db.execute("DELETE FROM channels WHERE channel_id <> %s", (A,))
    db.execute("UPDATE channels SET custom_title = 'Mine' WHERE channel_id = %s", (A,))
    db.execute("INSERT INTO videos (video_id, channel_id, title) VALUES ('hdl00000001', %s, 'P')", (A,))

    _run(db, FakeSource({A: ChannelInfo(LOGO, 10, None, "@Zebrafish")}))

    row = db.execute("SELECT custom_title FROM channels WHERE channel_id = %s", (A,)).fetchone()
    assert row == ("Mine",)
    found = db.execute(
        "SELECT video_id FROM search_docs WHERE fts @@ plainto_tsquery('english', 'zebrafish')"
    ).fetchall()
    assert found == [("hdl00000001",)]
