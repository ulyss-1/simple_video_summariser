"""``GET /search?channel=`` on Postgres (issue #467).

Two channels with three videos each, all matching ``zebra`` in the title, plus one
video without a channel. Real ``get_conn`` and the real SQL.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from common.config import get_settings
from common.repo.search import search_transcripts
from services.api.main import create_app

pytestmark = pytest.mark.integration

A, B = "UC" + "a" * 22, "UC" + "b" * 22
UNKNOWN = "UC" + "z" * 22
# One video per day: equal rank, so newest first, then video_id.
VIDEOS_A = ["fa000000001", "fa000000002", "fa000000003"]
VIDEOS_B = ["fb000000001", "fb000000002", "fb000000003"]
NO_CHANNEL = "fn000000001"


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
        for channel, ids in ((A, VIDEOS_A), (B, VIDEOS_B)):
            for day, vid in enumerate(ids, start=1):
                conn.execute(
                    "INSERT INTO videos (video_id, channel_id, title, published_at)"
                    " VALUES (%s, %s, 'Zebra', %s::timestamptz)",
                    (vid, channel, f"2026-01-0{day}T00:00:00Z"),
                )
        conn.execute(
            "INSERT INTO videos (video_id, channel_id, title, published_at)"
            " VALUES (%s, NULL, 'Zebra', '2026-02-01T00:00:00Z')",
            (NO_CHANNEL,),
        )
        yield conn


@pytest.fixture
def api(db: psycopg.Connection[Any]) -> Iterator[TestClient]:
    with TestClient(create_app()) as client:
        yield client


def _get(api: TestClient, *channels: str, q: str = "zebra", **params: Any) -> dict[str, Any]:
    response = api.get("/search", params={"q": q, **params, "channel": list(channels)})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _ids(body: dict[str, Any]) -> list[str]:
    return [r["video_id"] for r in body["results"]]


def test_the_unfiltered_search_sees_every_video(api: TestClient) -> None:
    assert len(_ids(_get(api))) == 7


def test_one_channel_returns_only_its_videos(api: TestClient) -> None:
    assert sorted(_ids(_get(api, A))) == VIDEOS_A
    assert sorted(_ids(_get(api, B))) == VIDEOS_B


def test_videos_without_a_channel_are_never_returned_with_a_filter(api: TestClient) -> None:
    assert NO_CHANNEL not in _ids(_get(api, A, B))


def test_repeated_channels_are_or_ed_and_their_order_does_not_matter(api: TestClient) -> None:
    ab, ba = _ids(_get(api, A, B)), _ids(_get(api, B, A))

    assert len(ab) == 6
    # rank, then published_at newest first, then video_id: inside one channel,
    # equal ranks leave the newest video first
    assert [v for v in ab if v in VIDEOS_A] == VIDEOS_A[::-1]
    assert [v for v in ab if v in VIDEOS_B] == VIDEOS_B[::-1]
    assert ba == ab


def test_pagination_runs_over_the_filtered_set(api: TestClient) -> None:
    first = _get(api, A, limit=2)
    second = _get(api, A, limit=2, offset=2)

    assert len(first["results"]) == 2 and first["has_more"] is True
    assert len(second["results"]) == 1 and second["has_more"] is False
    assert sorted(_ids(first) + _ids(second)) == VIDEOS_A


def test_a_channel_with_exactly_limit_matches_has_no_more(api: TestClient) -> None:
    body = _get(api, A, limit=3)

    assert len(body["results"]) == 3
    assert body["has_more"] is False


@pytest.mark.parametrize(
    ("channels", "q"),
    [((UNKNOWN,), "zebra"), ((A,), "initech"), ((B,), "acme"), ((A,), "nomatchword")],
)
def test_an_empty_filtered_set_is_a_200_with_no_results(
    api: TestClient, channels: tuple[str, ...], q: str
) -> None:
    body = _get(api, *channels, q=q, limit=5, offset=0)

    assert body["results"] == []
    assert body["has_more"] is False
    assert (body["offset"], body["limit"]) == (0, 5)


def test_a_query_without_a_positive_term_and_a_channel_is_an_empty_200(
    api: TestClient,
) -> None:
    for q in ("-dogs", "the"):
        body = _get(api, A, q=q)
        assert body["results"] == [] and body["has_more"] is False


def test_a_channel_name_hit_still_works_inside_the_filter(api: TestClient) -> None:
    body = _get(api, A, q="acme")

    assert sorted(_ids(body)) == VIDEOS_A
    for result in body["results"]:
        assert "channel" in result["matched_in"]
        assert result["channel_match"] is not None
    assert _get(api, B, q="acme")["results"] == []


def test_the_repo_binds_ids_as_parameters(db: psycopg.Connection[Any]) -> None:
    hostile = "UC'; DROP TABLE videos; --"

    page = search_transcripts(db, "zebra", 10, 0, channel_ids=[hostile])

    assert page.results == () and page.has_more is False
    assert db.execute("SELECT count(*) FROM videos").fetchone() == (7,)


def test_none_and_an_empty_sequence_mean_no_filter(db: psycopg.Connection[Any]) -> None:
    channels: Any
    for channels in (None, []):
        assert len(search_transcripts(db, "zebra", 20, 0, channel_ids=channels).results) == 7
