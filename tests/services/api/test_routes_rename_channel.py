"""``PATCH /channels/{channel_id}``: HTTP layer (issue #449).

No Postgres: ``get_conn`` yields a sentinel and ``routes_write.rename_channel`` is
replaced, so trimming, validation, the no-echo rule, status codes and the log line are
tested without a database.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from psycopg.pq import TransactionStatus

from common.repo.channels import ChannelDetail
from services.api import deps, routes_write
from tests.services.api.conftest import LogSink

CHANNEL = "UCuAXFkgsw1L7xaCfnd5JJOw"
SENTINEL = "ZZSENTINEL42"
NOW = datetime(2026, 12, 1, tzinfo=UTC)


class _Info:
    transaction_status = TransactionStatus.IDLE


class _Conn:
    info = _Info()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        yield


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []
        self.exists = True
        self.error: Exception | None = None

    def __call__(self, conn: Any, channel_id: str, name: str | None) -> ChannelDetail | None:
        self.calls.append((channel_id, name))
        if self.error is not None:
            raise self.error
        if not self.exists:
            return None
        return ChannelDetail(
            channel_id, name or "Foo", "Foo", name, True, NOW, NOW, 2, "@Foo"
        )


@pytest.fixture
def recorder(monkeypatch: pytest.MonkeyPatch) -> Recorder:
    rec = Recorder()
    monkeypatch.setattr(routes_write, "rename_channel", rec)
    return rec


@pytest.fixture
def api(app: FastAPI, recorder: Recorder) -> Iterator[TestClient]:
    def fake_conn() -> Iterator[_Conn]:
        yield _Conn()

    app.dependency_overrides[deps.get_conn] = fake_conn
    with TestClient(app) as client:
        yield client


def _patch(api: TestClient, body: Any, channel: str = CHANNEL) -> Any:
    return api.patch(f"/channels/{channel}", json=body)


def test_a_name_is_stored_and_the_detail_object_comes_back(
    api: TestClient, recorder: Recorder
) -> None:
    response = _patch(api, {"custom_title": "My Name"})

    assert response.status_code == 200
    body = response.json()
    assert (body["title"], body["custom_title"], body["youtube_title"]) == (
        "My Name",
        "My Name",
        "Foo",
    )
    assert set(body) == {
        "channel_id", "title", "youtube_title", "custom_title", "active", "monitor_from",
        "added_at", "video_count", "handle",
    }  # fmt: skip
    assert body["handle"] == "@Foo"
    assert recorder.calls == [(CHANNEL, "My Name")]


@pytest.mark.parametrize(
    ("sent", "stored"),
    [
        ("  My Name \t", "My Name"),
        ("a  b", "a  b"),  # internal whitespace is kept as sent
        (" Ünï côdé 名前　", "Ünï côdé 名前"),
    ],
)
def test_the_name_is_trimmed_and_unicode_is_kept(
    api: TestClient, recorder: Recorder, sent: str, stored: str
) -> None:
    assert _patch(api, {"custom_title": sent}).status_code == 200

    assert recorder.calls == [(CHANNEL, stored)]


@pytest.mark.parametrize("value", ["", "   ", None, " \t "])
def test_a_blank_or_null_resets(api: TestClient, recorder: Recorder, value: str | None) -> None:
    response = _patch(api, {"custom_title": value})

    assert response.status_code == 200
    assert response.json()["custom_title"] is None
    assert recorder.calls == [(CHANNEL, None)]


def test_the_cap_is_read_per_request_and_counts_code_points_after_trimming(
    api: TestClient, recorder: Recorder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routes_write, "MAX_CHANNEL_NAME_CHARS", 5)

    assert _patch(api, {"custom_title": "abcde"}).status_code == 200
    assert _patch(api, {"custom_title": "名前名前名"}).status_code == 200
    assert _patch(api, {"custom_title": "  abcde  "}).status_code == 200
    over = _patch(api, {"custom_title": "abcdef" + SENTINEL})

    assert over.status_code == 422
    assert routes_write.CHANNEL_NAME_TOO_LONG.format(limit=5) in over.text
    assert SENTINEL not in over.text
    assert len(recorder.calls) == 3


def test_the_default_cap_is_100(api: TestClient, recorder: Recorder) -> None:
    assert routes_write.MAX_CHANNEL_NAME_CHARS == 100
    assert _patch(api, {"custom_title": "x" * 100}).status_code == 200
    assert _patch(api, {"custom_title": "x" * 101}).status_code == 422


@pytest.mark.parametrize(
    "value",
    [
        SENTINEL + "\x00",
        "a\nb" + SENTINEL,
        SENTINEL + "\tx",
        "\x7f" + SENTINEL,
        "\x00",
        "\n",
        "\x7f",
    ],
)
def test_control_characters_are_422_and_never_a_reset(
    api: TestClient, recorder: Recorder, value: str
) -> None:
    response = _patch(api, {"custom_title": value})

    assert response.status_code == 422
    assert SENTINEL not in response.text
    assert routes_write.BAD_CHANNEL_NAME_CHARS in response.text
    assert recorder.calls == []


@pytest.mark.parametrize(
    "body",
    [
        {"custom_title": 12345},
        {"custom_title": [SENTINEL]},
        {"custom_title": {"k": SENTINEL}},
        {"custom_title": True},
        {"other": SENTINEL},
        {},
        {"custom_title": "x", SENTINEL: SENTINEL},
        [SENTINEL],
        SENTINEL,
        12345,
    ],
)
def test_every_other_bad_body_is_422_and_nothing_submitted_is_echoed(
    api: TestClient, recorder: Recorder, body: Any
) -> None:
    response = _patch(api, body)

    assert response.status_code == 422
    assert SENTINEL not in response.text
    assert recorder.calls == []


def test_a_body_that_is_not_json_is_422_without_echo(api: TestClient, recorder: Recorder) -> None:
    response = api.patch(
        f"/channels/{CHANNEL}",
        content='{"custom_title": "' + SENTINEL,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 422
    assert SENTINEL not in response.text
    assert recorder.calls == []


def test_a_non_json_content_type_is_415(api: TestClient, recorder: Recorder) -> None:
    response = api.patch(
        f"/channels/{CHANNEL}",
        content='{"custom_title": "x"}',
        headers={"content-type": "text/plain"},
    )

    assert response.status_code == 415
    assert recorder.calls == []


def test_an_unknown_channel_is_404_with_the_fixed_body(
    api: TestClient, recorder: Recorder
) -> None:
    recorder.exists = False

    response = _patch(api, {"custom_title": "x"})

    assert response.status_code == 404
    assert response.json() == {"detail": routes_write.CHANNEL_NOT_REGISTERED}


def test_a_database_failure_is_the_write_503(api: TestClient, recorder: Recorder) -> None:
    recorder.error = psycopg.OperationalError("forced")

    response = _patch(api, {"custom_title": "x"})

    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}


@pytest.mark.parametrize(
    "channel",
    [
        "UC" + "a" * 21,
        "UC" + "a" * 23,
        "@" + SENTINEL,
        CHANNEL + "%0A",
        CHANNEL[:2] + "%" + format(ord(CHANNEL[2]), "02X") + CHANNEL[3:],
        "UC" + SENTINEL + "a" * 11,
    ],
)
def test_a_malformed_channel_id_is_422_without_echo_and_before_any_call(
    api: TestClient, recorder: Recorder, channel: str
) -> None:
    response = _patch(api, {"custom_title": "x"}, channel)

    assert response.status_code == 422
    assert SENTINEL not in response.text
    assert recorder.calls == []


def test_one_info_line_carries_the_id_and_reset_never_the_name(
    api: TestClient, recorder: Recorder, logs: LogSink
) -> None:
    _patch(api, {"custom_title": SENTINEL})
    _patch(api, {"custom_title": None})

    lines = [r for r in logs.records() if r.get("event") == "channel.renamed"]
    assert [(r["channel_id"], r["reset"], r["level"]) for r in lines] == [
        (CHANNEL, False, "info"),
        (CHANNEL, True, "info"),
    ]
    assert SENTINEL not in logs.text()
