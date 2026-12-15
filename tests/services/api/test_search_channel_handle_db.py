"""``GET /search``, the channel ``@handle`` and its writers, end to end on Postgres (#468).

Real ``get_conn`` and real SQL (the ``0030`` triggers). Three videos per channel. The two
forced races hold one transaction open and wait, with a bounded deadline, until
``pg_blocking_pids`` shows the other one blocked on it; nothing is retried or slept blindly.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from common.config import get_settings
from common.repo.channels import record_channel_info, rename_channel
from services.api.main import create_app

pytestmark = pytest.mark.integration

A, B = "UC" + "a" * 22, "UC" + "b" * 22
VIDEOS = ["hd000000001", "hd000000002", "hd000000003"]
OTHERS = ["ho000000001", "ho000000002"]
DEADLINE_SEC = 30.0
NOW = datetime(2026, 12, 15, tzinfo=UTC)


@pytest.fixture
def db(head_dsn: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[psycopg.Connection[Any]]:
    monkeypatch.setenv("DATABASE_URL", head_dsn)
    get_settings.cache_clear()
    with psycopg.connect(head_dsn, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO channels (channel_id, title, handle, active) VALUES"
            " (%s, 'Acme Labs', '@AcmeOfficial', true), (%s, 'Initech', '@initech', true)",
            (A, B),
        )
        for vid in VIDEOS:
            conn.execute(
                "INSERT INTO videos (video_id, channel_id, title) VALUES (%s, %s, 'Plain')",
                (vid, A),
            )
        for vid in OTHERS:
            conn.execute(
                "INSERT INTO videos (video_id, channel_id, title) VALUES (%s, %s, 'Plain')",
                (vid, B),
            )
        yield conn


@pytest.fixture
def api(db: psycopg.Connection[Any]) -> Iterator[TestClient]:
    with TestClient(create_app()) as client:
        yield client


def _found(api: TestClient, q: str) -> list[str]:
    body = api.get("/search", params={"q": q, "limit": 50}).json()
    return sorted(r["video_id"] for r in body["results"])


def _fts(db: psycopg.Connection[Any], video_id: str) -> str:
    row = db.execute("SELECT fts::text FROM search_docs WHERE video_id = %s", (video_id,)).fetchone()
    assert row is not None
    return str(row[0])


def _wait_until(predicate: Callable[[], bool], what: str) -> None:
    deadline = time.monotonic() + DEADLINE_SEC
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    raise AssertionError(f"never happened within {DEADLINE_SEC}s: {what}")


def _blocked_by(observer: psycopg.Connection[Any], waiter: int, holder: int) -> Callable[[], bool]:
    def check() -> bool:
        row = observer.execute(
            "SELECT pg_blocking_pids(%s) @> ARRAY[%s]::int[]", (waiter, holder)
        ).fetchone()
        return bool(row and row[0])

    return check


# --- the response ---------------------------------------------------------------------------


def test_a_handle_hit_carries_the_marked_handle_and_the_plain_name_in_the_json(
    api: TestClient,
) -> None:
    [first, *_] = api.get("/search", params={"q": "@acmeofficial"}).json()["results"]

    assert first["matched_in"] == ["channel"]
    assert first["channel_match"] == [{"text": "Acme Labs", "match": False}]
    assert first["channel_handle_match"] == [
        {"text": "@", "match": False},
        {"text": "AcmeOfficial", "match": True},
    ]
    assert first["excerpts"] == []


def test_a_name_hit_has_a_null_handle_match(api: TestClient) -> None:
    [first, *_] = api.get("/search", params={"q": "acme"}).json()["results"]

    assert first["channel_match"] is not None
    assert first["channel_handle_match"] is None


def test_at_and_bare_queries_return_the_same_json(api: TestClient) -> None:
    bare = api.get("/search", params={"q": "initech"}).json()
    at = api.get("/search", params={"q": "@initech"}).json()

    assert bare["results"] == at["results"] != []


# --- the lifecycle of the channel --------------------------------------------------------------


def test_unfollowing_keeps_the_videos_findable_by_the_handle(api: TestClient) -> None:
    assert api.post(f"/channels/{A}/unfollow", json={}).status_code == 200

    assert _found(api, "acmeofficial") == VIDEOS


def test_deleting_the_channel_leaves_no_doc_and_the_handle_finds_nothing(
    api: TestClient, db: psycopg.Connection[Any]
) -> None:
    assert api.delete(f"/channels/{A}").status_code == 200

    assert _found(api, "acmeofficial") == []
    assert db.execute("SELECT count(*) FROM search_docs").fetchone() == (len(OTHERS),)


def test_a_custom_name_keeps_the_handle_searchable(api: TestClient) -> None:
    assert api.patch(f"/channels/{A}", json={"custom_title": "Globex"}).status_code == 200

    assert _found(api, "acmeofficial") == VIDEOS
    assert _found(api, "acme") == []  # the YouTube title is hidden, the handle is not


def test_a_new_handle_moves_the_search_in_the_same_transaction_and_the_old_one_is_gone(
    head_dsn: str, api: TestClient, db: psycopg.Connection[Any]
) -> None:
    with psycopg.connect(head_dsn) as writer:  # not the autocommit connection
        assert record_channel_info(
            writer, A, now=NOW, logo=None, video_count=None, handle="@Renamed"
        )
        assert _found(api, "renamed") == []  # not visible before commit
        writer.commit()

    assert _found(api, "renamed") == VIDEOS
    assert _found(api, "acmeofficial") == []


# --- forced races -------------------------------------------------------------------------------


def test_a_handle_write_waits_for_a_video_being_deleted_and_skips_it(
    head_dsn: str, api: TestClient, db: psycopg.Connection[Any]
) -> None:
    victim = VIDEOS[1]
    with (
        psycopg.connect(head_dsn) as deleter,
        psycopg.connect(head_dsn) as writer,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        deleter.execute("DELETE FROM videos WHERE video_id = %s", (victim,))  # not committed

        def write() -> object:
            result = record_channel_info(
                writer, A, now=NOW, logo=None, video_count=None, handle="@Moved"
            )
            writer.commit()
            return result

        future = pool.submit(write)
        _wait_until(
            _blocked_by(db, writer.info.backend_pid, deleter.info.backend_pid),
            "the handle write blocked on the video being deleted",
        )
        assert not future.done()
        deleter.commit()

        written = future.result(timeout=DEADLINE_SEC)

    assert written  # no foreign-key error
    survivors = [v for v in VIDEOS if v != victim]
    assert db.execute("SELECT count(*) FROM search_docs WHERE video_id = %s", (victim,)).fetchone() == (0,)
    assert _found(api, "moved") == survivors
    assert _found(api, "acmeofficial") == []


def test_a_handle_write_and_a_rename_interleave_without_losing_either_value(
    head_dsn: str, api: TestClient, db: psycopg.Connection[Any]
) -> None:
    with (
        psycopg.connect(head_dsn) as handle_tx,
        psycopg.connect(head_dsn) as rename_tx,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        assert record_channel_info(  # holds the channel row, uncommitted
            handle_tx, A, now=NOW, logo=None, video_count=None, handle="@Zebrafish"
        )

        def rename() -> object:
            detail = rename_channel(rename_tx, A, "Globex")
            rename_tx.commit()
            return detail

        future = pool.submit(rename)
        _wait_until(
            _blocked_by(db, rename_tx.info.backend_pid, handle_tx.info.backend_pid),
            "the rename blocked on the handle write",
        )
        assert not future.done()
        handle_tx.commit()

        renamed = future.result(timeout=DEADLINE_SEC)  # no deadlock

    assert renamed is not None
    for vid in VIDEOS:
        fts = _fts(db, vid)
        assert "'zebrafish'" in fts and "'globex'" in fts
        assert "'acmeofficial'" not in fts and "'acm'" not in fts and "'lab'" not in fts
    row = db.execute("SELECT custom_title, handle FROM channels WHERE channel_id = %s", (A,)).fetchone()
    assert row == ("Globex", "@Zebrafish")
    before = db.execute("SELECT video_id, fts::text FROM search_docs ORDER BY 1").fetchall()
    db.execute("SELECT refresh_search_doc(video_id) FROM videos")
    assert db.execute("SELECT video_id, fts::text FROM search_docs ORDER BY 1").fetchall() == before
