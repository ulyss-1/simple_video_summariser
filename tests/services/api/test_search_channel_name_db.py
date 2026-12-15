"""``GET /search`` and the channel name, end to end on Postgres (issue #455).

Real ``get_conn`` and real SQL (the ``0029`` triggers). Three videos per channel; one test
renames a channel with 200 videos (the "Expected scale" backfill ceiling). The concurrent
rename and delete is forced with a held transaction and a bounded wait on ``pg_locks``.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from common.config import get_settings
from services.api.main import create_app

pytestmark = pytest.mark.integration

A, B = "UC" + "a" * 22, "UC" + "b" * 22
VIDEOS = ["ch000000001", "ch000000002", "ch000000003"]
OTHERS = ["ot000000001", "ot000000002"]
DEADLINE_SEC = 30.0


@pytest.fixture
def db(head_dsn: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[psycopg.Connection[Any]]:
    monkeypatch.setenv("DATABASE_URL", head_dsn)
    get_settings.cache_clear()
    with psycopg.connect(head_dsn, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO channels (channel_id, title, active) VALUES"
            " (%s, 'Acme Labs', true), (%s, 'Initech', true)",
            (A, B),
        )
        for vid in VIDEOS:
            conn.execute("INSERT INTO videos (video_id, channel_id, title) VALUES (%s, %s, 'Plain')", (vid, A))
        for vid in OTHERS:
            conn.execute("INSERT INTO videos (video_id, channel_id, title) VALUES (%s, %s, 'Plain')", (vid, B))
        yield conn


@pytest.fixture
def api(db: psycopg.Connection[Any]) -> Iterator[TestClient]:
    with TestClient(create_app()) as client:
        yield client


def _found(api: TestClient, q: str) -> list[str]:
    body = api.get("/search", params={"q": q, "limit": 50}).json()
    return sorted(r["video_id"] for r in body["results"])


def _docs(db: psycopg.Connection[Any]) -> dict[str, tuple[str, Any]]:
    rows = db.execute("SELECT video_id, fts::text, updated_at FROM search_docs").fetchall()
    return {r[0]: (r[1], r[2]) for r in rows}


def _assert_docs_are_fresh(db: psycopg.Connection[Any]) -> None:
    """Every ``fts`` equals what ``refresh_search_doc`` builds from scratch."""
    before = {k: v[0] for k, v in _docs(db).items()}
    db.execute("SELECT refresh_search_doc(video_id) FROM videos")
    assert {k: v[0] for k, v in _docs(db).items()} == before


def test_a_rename_moves_the_search_and_a_reset_restores_it(
    api: TestClient, db: psycopg.Connection[Any]
) -> None:
    assert _found(api, "acme") == VIDEOS

    assert api.patch(f"/channels/{A}", json={"custom_title": "Globex"}).status_code == 200

    assert _found(api, "globex") == VIDEOS
    assert _found(api, "acme") == []
    _assert_docs_are_fresh(db)

    assert api.patch(f"/channels/{A}", json={"custom_title": None}).status_code == 200

    assert _found(api, "acme") == VIDEOS
    assert _found(api, "globex") == []
    _assert_docs_are_fresh(db)


def test_a_youtube_title_refresh_changes_the_search_unless_the_value_is_equal(
    api: TestClient, db: psycopg.Connection[Any]
) -> None:
    db.execute("UPDATE channels SET title = 'Acme Studios' WHERE channel_id = %s", (A,))

    assert _found(api, "studios") == VIDEOS
    _assert_docs_are_fresh(db)

    before = _docs(db)
    db.execute("UPDATE channels SET title = 'Acme Studios' WHERE channel_id = %s", (A,))
    db.execute("UPDATE channels SET custom_title = NULL WHERE channel_id = %s", (A,))
    assert _docs(db) == before


def test_a_rename_updates_only_that_channels_videos(
    api: TestClient, db: psycopg.Connection[Any]
) -> None:
    before = _docs(db)

    api.patch(f"/channels/{A}", json={"custom_title": "Globex"})

    after = _docs(db)
    assert {v: after[v] for v in OTHERS} == {v: before[v] for v in OTHERS}
    assert all(after[v][1] > before[v][1] for v in VIDEOS)


def test_the_name_never_enters_the_analysis_text(
    api: TestClient, db: psycopg.Connection[Any]
) -> None:
    before = db.execute("SELECT video_id, analysis_text FROM search_docs ORDER BY 1").fetchall()

    api.patch(f"/channels/{A}", json={"custom_title": "Globex"})

    assert db.execute("SELECT video_id, analysis_text FROM search_docs ORDER BY 1").fetchall() == before


def test_deleting_a_channel_leaves_no_doc_and_touches_no_other_channel(
    api: TestClient, db: psycopg.Connection[Any]
) -> None:
    before = _docs(db)

    assert api.delete(f"/channels/{A}").status_code == 200

    after = _docs(db)
    assert sorted(after) == sorted(OTHERS)
    assert {v: after[v] for v in OTHERS} == {v: before[v] for v in OTHERS}
    assert _found(api, "acme") == []


def test_unfollowing_keeps_the_videos_findable_by_the_channel_name(
    api: TestClient, db: psycopg.Connection[Any]
) -> None:
    assert api.post(f"/channels/{A}/unfollow", json={}).status_code == 200

    assert _found(api, "acme") == VIDEOS


def test_a_channel_hit_has_a_marked_name_and_no_excerpt(api: TestClient) -> None:
    [first, *_] = api.get("/search", params={"q": "acme"}).json()["results"]

    assert first["matched_in"] == ["channel"]
    assert first["channel_title"] == "Acme Labs"
    assert first["channel_match"] == [
        {"text": "Acme", "match": True},
        {"text": " Labs", "match": False},
    ]
    assert first["excerpts"] == []


def test_a_script_in_a_channel_name_comes_out_as_plain_text(
    api: TestClient, db: psycopg.Connection[Any]
) -> None:
    name = "Zebra <script>alert(1)</script>"
    db.execute("UPDATE channels SET custom_title = %s WHERE channel_id = %s", (name, A))

    [first, *_] = api.get("/search", params={"q": "zebra"}).json()["results"]

    assert "".join(s["text"] for s in first["channel_match"]) == name


def test_a_rename_of_a_channel_with_200_videos_leaves_200_correct_rows(
    api: TestClient, db: psycopg.Connection[Any]
) -> None:
    db.execute(
        "INSERT INTO videos (video_id, channel_id, title)"
        " SELECT 'bulk' || lpad(g::text, 7, '0'), %s, 'Plain' FROM generate_series(1, 200) g",
        (B,),
    )

    assert api.patch(f"/channels/{B}", json={"custom_title": "Globex"}).status_code == 200

    count = db.execute(
        "SELECT count(*) FROM search_docs sd JOIN videos v USING (video_id)"
        " WHERE v.channel_id = %s AND sd.fts @@ plainto_tsquery('english', 'globex')",
        (B,),
    ).fetchone()
    assert count == (202,)
    _assert_docs_are_fresh(db)


def test_a_rename_waits_for_a_video_being_deleted_and_skips_it(
    head_dsn: str, api: TestClient, db: psycopg.Connection[Any]
) -> None:
    victim = VIDEOS[1]
    with (
        psycopg.connect(head_dsn) as deleter,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):
        row = deleter.execute("SELECT pg_backend_pid()").fetchone()
        assert row is not None
        holder = row[0]
        deleter.execute("DELETE FROM videos WHERE video_id = %s", (victim,))  # not committed

        patch = pool.submit(api.patch, f"/channels/{A}", json={"custom_title": "Globex"})
        deadline = time.monotonic() + DEADLINE_SEC
        while not _blocked_on(db, holder):
            assert time.monotonic() < deadline, "the PATCH never blocked on the deleting video"
            assert not patch.done(), "the PATCH finished without waiting for the deleter"
            time.sleep(0.02)
        deleter.commit()

        response = patch.result(timeout=DEADLINE_SEC)

    assert response.status_code == 200
    assert db.execute("SELECT count(*) FROM search_docs WHERE video_id = %s", (victim,)).fetchone() == (0,)
    assert _found(api, "globex") == [v for v in VIDEOS if v != victim]
    _assert_docs_are_fresh(db)


def _blocked_on(observer: psycopg.Connection[Any], holder: int) -> bool:
    row = observer.execute(
        "SELECT count(*) FROM pg_stat_activity WHERE %s = ANY(pg_blocking_pids(pid))", (holder,)
    ).fetchone()
    return bool(row and row[0])
