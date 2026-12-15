"""``PATCH /channels/{id}`` and the display name everywhere, on Postgres (issue #449).

Real ``get_conn`` and real SQL. A handful of channels and videos only; the length cap
is exercised by patching ``MAX_CHANNEL_NAME_CHARS`` in the unit file.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from common.config import get_settings
from services.api.main import create_app
from tests.common.repo import read_seed as seed

pytestmark = pytest.mark.integration

A, B, STUB = "UC" + "a" * 22, "UC" + "b" * 22, "UC" + "s" * 22
VID, VID_B, TOMB = "vid00000001", "vid00000002", "vid00000003"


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


def _rename(api: TestClient, channel: str, name: str | None) -> Any:
    return api.patch(f"/channels/{channel}", json={"custom_title": name})


def _row(db: psycopg.Connection[Any], channel: str) -> tuple[Any, ...] | None:
    return db.execute(
        "SELECT title, custom_title FROM channels WHERE channel_id = %s", (channel,)
    ).fetchone()


def test_a_name_shows_in_the_detail_and_the_list_and_the_youtube_title_is_kept(
    api: TestClient, db: psycopg.Connection[Any]
) -> None:
    seed.channel(db, A, "Foo")

    response = _rename(api, A, "  My Name \t")

    assert response.status_code == 200
    expected = {"title": "My Name", "custom_title": "My Name", "youtube_title": "Foo"}
    detail = api.get(f"/channels/{A}").json()
    assert {k: detail[k] for k in expected} == expected
    assert response.json() == detail
    [item] = api.get("/channels").json()["items"]
    assert {k: item[k] for k in expected} == expected
    assert _row(db, A) == ("Foo", "My Name")


def test_rename_and_reset_return_the_stored_handle_and_leave_the_column(
    api: TestClient, db: psycopg.Connection[Any]
) -> None:
    seed.channel(db, A, "Foo", handle="@FooBar")

    handles = [_rename(api, A, name).json()["handle"] for name in ("Mine", None)]

    assert handles == ["@FooBar", "@FooBar"]
    row = db.execute("SELECT handle FROM channels WHERE channel_id = %s", (A,)).fetchone()
    assert row == ("@FooBar",)


@pytest.mark.parametrize("blank", ["", "   ", None])
def test_a_blank_resets_and_resetting_twice_is_a_no_op(
    api: TestClient, db: psycopg.Connection[Any], blank: str | None
) -> None:
    seed.channel(db, A, "Foo")
    _rename(api, A, "Mine")

    for _ in range(2):
        body = _rename(api, A, blank).json()
        assert (body["title"], body["youtube_title"], body["custom_title"]) == ("Foo", "Foo", None)

    assert _row(db, A) == ("Foo", None)


def test_naming_an_ad_hoc_stub_channel_without_a_title(
    api: TestClient, db: psycopg.Connection[Any]
) -> None:
    db.execute("INSERT INTO channels (channel_id, active) VALUES (%s, false)", (STUB,))

    body = _rename(api, STUB, "Stub name").json()

    assert (body["title"], body["youtube_title"], body["custom_title"], body["active"]) == (
        "Stub name",
        None,
        "Stub name",
        False,
    )


def test_a_deleted_channel_answers_404_and_is_not_recreated(
    api: TestClient, db: psycopg.Connection[Any]
) -> None:
    seed.channel(db, A, "Foo")
    assert api.delete(f"/channels/{A}").status_code == 200

    response = _rename(api, A, "Mine")

    assert response.status_code == 404
    assert _row(db, A) is None


def test_unfollow_and_refollow_keep_the_custom_name(
    api: TestClient, db: psycopg.Connection[Any]
) -> None:
    db.execute("INSERT INTO channels (channel_id, title, active) VALUES (%s, 'Foo', true)", (A,))
    _rename(api, A, "Mine")

    assert api.post(f"/channels/{A}/unfollow", json={}).status_code == 200
    assert api.get(f"/channels/{A}").json()["title"] == "Mine"
    assert api.post("/channels", json={"url": A}).status_code in (200, 201)

    detail = api.get(f"/channels/{A}").json()
    assert (detail["title"], detail["youtube_title"], detail["active"]) == ("Mine", "Foo", True)


def _seed_everywhere(db: psycopg.Connection[Any]) -> None:
    """Channel A (YouTube ``Foo``) with an analysed, searchable video and a tombstone."""
    seed.channel(db, A, "Foo")
    seed.video(db, VID, channel_id=A, title="Real title", duration_sec=60)
    segments = [{"start": 0.0, "end": 1.0, "text": "zebra crossing"}]
    transcript_id = seed.transcript(db, VID, segments=segments)
    seed.analysis(db, VID, transcript_id, created=1, tldr="A TLDR")
    db.execute(
        "INSERT INTO deleted_videos (video_id, title, channel_id) VALUES (%s, 'Gone', %s)",
        (TOMB, A),
    )


def _names(api: TestClient) -> dict[str, Any]:
    return {
        "channels": api.get("/channels").json()["items"][0]["title"],
        "channel": api.get(f"/channels/{A}").json()["title"],
        "videos": api.get("/videos").json()["items"][0]["channel_title"],
        "video": api.get(f"/videos/{VID}").json()["channel_title"],
        "search": api.get("/search", params={"q": "zebra"}).json()["results"][0]["channel_title"],
        "deleted": api.get("/deleted-videos").json()["items"][0]["channel_title"],
        "ops": api.get("/ops/channels").json()["items"][0]["title"],
    }


def test_every_read_shows_the_display_name_and_a_reset_brings_the_youtube_title_back(
    api: TestClient, db: psycopg.Connection[Any]
) -> None:
    _seed_everywhere(db)

    _rename(api, A, "Mine")

    assert _names(api) == dict.fromkeys(
        ("channels", "channel", "videos", "video", "search", "deleted", "ops"), "Mine"
    )
    page = api.get(f"/videos/{VID}/render").text
    assert "Mine" in page and "Foo" not in page

    _rename(api, A, None)

    assert _names(api) == dict.fromkeys(
        ("channels", "channel", "videos", "video", "search", "deleted", "ops"), "Foo"
    )
    assert "Foo" in api.get(f"/videos/{VID}/render").text


def test_the_render_page_escapes_the_custom_name(
    api: TestClient, db: psycopg.Connection[Any]
) -> None:
    _seed_everywhere(db)

    _rename(api, A, "<b>x</b>")

    page = api.get(f"/videos/{VID}/render").text
    assert "&lt;b&gt;x&lt;/b&gt;" in page
    assert "<b>x</b>" not in page


def test_a_custom_name_shows_when_the_youtube_title_is_null_and_neither_changes_nothing(
    api: TestClient, db: psycopg.Connection[Any]
) -> None:
    seed.channel(db, STUB, None)
    seed.video(db, VID, channel_id=STUB, title="T")

    assert api.get("/videos").json()["items"][0]["channel_title"] is None
    assert api.get("/channels").json()["items"][0]["title"] is None

    _rename(api, STUB, "Named")

    assert api.get("/videos").json()["items"][0]["channel_title"] == "Named"
    assert api.get(f"/videos/{VID}").json()["channel_title"] == "Named"
    assert api.get("/channels").json()["items"][0]["title"] == "Named"


def test_ordering_follows_the_display_name(api: TestClient, db: psycopg.Connection[Any]) -> None:
    seed.channel(db, A, "Zed")
    seed.channel(db, B, "Mid")
    seed.video(db, VID, channel_id=A, title="va")
    seed.video(db, VID_B, channel_id=B, title="vb")

    def order() -> tuple[list[str], list[str], list[str]]:
        channels = [c["title"] for c in api.get("/channels").json()["items"]]
        videos = api.get("/videos", params={"sort": "channel", "order": "asc"}).json()["items"]
        ops = [c["title"] for c in api.get("/ops/channels").json()["items"]]
        return channels, [v["channel_title"] for v in videos], ops

    assert order() == (["Mid", "Zed"],) * 3

    _rename(api, A, "Alpha")

    assert order() == (["Alpha", "Mid"],) * 3
