"""``GET /channels`` info fields and ``GET /channels/{id}/logo`` on Postgres (#446)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from common.config import get_settings
from services.api.main import create_app
from tests.common.repo import read_seed

pytestmark = pytest.mark.integration

A, B, C = "UC" + "a" * 22, "UC" + "b" * 22, "UC" + "c" * 22
JPEG = b"\xff\xd8\xff\xe0" + b"j" * 30
CHECKED = datetime(2026, 12, 10, 8, 0, tzinfo=UTC)


@pytest.fixture
def db(head_dsn: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[psycopg.Connection[Any]]:
    monkeypatch.setenv("DATABASE_URL", head_dsn)
    get_settings.cache_clear()
    with psycopg.connect(head_dsn, autocommit=True) as conn:
        yield conn


@pytest.fixture
def api(db: psycopg.Connection[Any]) -> Iterator[TestClient]:
    with TestClient(create_app()) as client:
        yield client


def _channel(db: psycopg.Connection[Any], cid: str, title: str) -> None:
    db.execute("INSERT INTO channels (channel_id, title) VALUES (%s, %s)", (cid, title))


def _with_logo(db: psycopg.Connection[Any], cid: str, body: bytes, ctype: str) -> None:
    db.execute(
        "UPDATE channels SET logo_image = %s, logo_content_type = %s, logo_fetched_at = %s,"
        " youtube_video_count = 455, youtube_checked_at = %s WHERE channel_id = %s",
        (body, ctype, CHECKED, CHECKED, cid),
    )


def test_the_list_gives_the_new_fields_and_the_never_checked_defaults(
    db: psycopg.Connection[Any], api: TestClient
) -> None:
    _channel(db, A, "Alpha")
    _channel(db, B, "Bravo")
    _with_logo(db, A, JPEG, "image/jpeg")
    for n in range(3):
        db.execute("INSERT INTO videos (video_id, channel_id) VALUES (%s, %s)", (f"v{n:010d}", A))
    tid = read_seed.transcript(db, "v0000000000")
    read_seed.analysis(db, "v0000000000", tid, created=1)

    body = api.get("/channels").json()

    alpha, bravo = body["items"]
    assert set(alpha) == {
        "channel_id", "title", "youtube_title", "custom_title", "active", "video_count",
        "added_at", "decoded_count", "youtube_video_count", "youtube_checked_at", "has_logo",
        "handle",
    }  # fmt: skip
    assert (alpha["video_count"], alpha["decoded_count"]) == (3, 1)
    assert (alpha["youtube_video_count"], alpha["has_logo"]) == (455, True)
    assert alpha["youtube_checked_at"].startswith("2026-12-10T08:00:00")
    assert alpha["added_at"]
    assert (bravo["video_count"], bravo["decoded_count"]) == (0, 0)
    assert (bravo["youtube_video_count"], bravo["youtube_checked_at"], bravo["has_logo"]) == (
        None,
        None,
        False,
    )


def test_decoded_count_equals_the_library_done_total(
    db: psycopg.Connection[Any], api: TestClient
) -> None:
    _channel(db, A, "Alpha")
    for n in range(4):
        db.execute("INSERT INTO videos (video_id, channel_id) VALUES (%s, %s)", (f"v{n:010d}", A))
    db.execute("UPDATE videos SET unavailable = 'removed' WHERE video_id = 'v0000000003'")
    for n in range(2):
        vid = f"v{n:010d}"
        read_seed.analysis(db, vid, read_seed.transcript(db, vid), created=n)

    decoded = api.get("/channels").json()["items"][0]["decoded_count"]
    done = api.get("/videos", params={"channel": A, "status": "done"}).json()["total"]

    assert decoded == done == 2


def test_the_get_channel_detail_keeps_its_shape(
    db: psycopg.Connection[Any], api: TestClient
) -> None:
    _channel(db, A, "Alpha")
    _with_logo(db, A, JPEG, "image/jpeg")

    body = api.get(f"/channels/{A}").json()

    assert set(body) == {
        "channel_id", "title", "youtube_title", "custom_title", "active", "monitor_from",
        "added_at", "video_count", "handle",
    }  # fmt: skip


def test_the_handle_is_returned_as_stored_or_null_in_the_list_and_the_detail(
    db: psycopg.Connection[Any], api: TestClient
) -> None:
    read_seed.channel(db, A, "Alpha", handle="@BusinessWithBrian")
    read_seed.channel(db, B, "Bravo")
    db.execute("UPDATE channels SET custom_title = 'Mine' WHERE channel_id = %s", (A,))

    items = {i["channel_id"]: i for i in api.get("/channels").json()["items"]}

    assert (items[A]["handle"], items[A]["title"]) == ("@BusinessWithBrian", "Mine")
    assert items[B]["handle"] is None
    assert api.get(f"/channels/{A}").json()["handle"] == "@BusinessWithBrian"
    assert api.get(f"/channels/{B}").json()["handle"] is None


def test_the_logo_is_served_with_its_type_cache_and_nosniff_headers(
    db: psycopg.Connection[Any], api: TestClient
) -> None:
    _channel(db, A, "Alpha")
    _with_logo(db, A, JPEG, "image/jpeg")

    response = api.get(f"/channels/{A}/logo", follow_redirects=False)

    assert response.status_code == 200
    assert response.content == JPEG
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "public, max-age=3600"
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("ctype", ["image/png", "image/webp"])
def test_the_content_type_follows_the_stored_value(
    db: psycopg.Connection[Any], api: TestClient, ctype: str
) -> None:
    _channel(db, A, "Alpha")
    _with_logo(db, A, b"data", ctype)

    assert api.get(f"/channels/{A}/logo").headers["content-type"] == ctype


def test_no_logo_and_unknown_channel_answer_the_same_404(
    db: psycopg.Connection[Any], api: TestClient
) -> None:
    _channel(db, A, "Alpha")

    no_logo = api.get(f"/channels/{A}/logo")
    unknown = api.get(f"/channels/{C}/logo")

    assert (no_logo.status_code, unknown.status_code) == (404, 404)
    assert no_logo.content == unknown.content


@pytest.mark.parametrize("bad", ["abc", "UC123", "UC" + "a" * 21 + "!", "UC%41" + "a" * 20])
def test_a_malformed_channel_id_is_422(api: TestClient, bad: str) -> None:
    assert api.get(f"/channels/{bad}/logo").status_code == 422
