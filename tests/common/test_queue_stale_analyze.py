"""``resolve_stale_analyze`` argument handling and bound parameters, no Postgres (#435)."""

from __future__ import annotations

from typing import Any, Self

import pytest
from pydantic import SecretStr

from common.config import Settings
from common.queue import PostgresQueue, StaleAnalyzeResult


class _Cursor:
    def __init__(self, conn: _Conn) -> None:
        self._conn = conn

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def execute(self, sql: str, params: dict[str, Any]) -> None:
        self._conn.calls.append((sql, params))

    def fetchone(self) -> tuple[Any, ...]:
        return (1, 2, [7], [], False)


class _Conn:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def transaction(self) -> _Cursor:
        return _Cursor(self)

    def cursor(self) -> _Cursor:
        return _Cursor(self)


def _queue() -> tuple[PostgresQueue, _Conn]:
    conn = _Conn()
    settings = Settings(DATABASE_URL=SecretStr("postgresql://u:p@h/db"))
    return PostgresQueue(conn, settings=settings), conn  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"summarizer_name": ""}, "summarizer_name"),
        ({"summarizer_name": "a:b"}, "summarizer_name"),
        (
            {"summarizer_name": "free", "summarizer_grace_sec": -1},
            "summarizer_grace_sec",
        ),
        (
            {"summarizer_name": "free", "summarizer_max_per_run": 0},
            "summarizer_max_per_run",
        ),
    ],
)
def test_invalid_arguments_raise_before_any_sql(kwargs: dict[str, Any], match: str) -> None:
    queue, conn = _queue()

    with pytest.raises(ValueError, match=match):
        queue.resolve_stale_analyze("v1", **kwargs)

    assert conn.calls == []


def test_without_a_summarizer_the_rule_is_off_and_the_result_is_the_old_one() -> None:
    queue, conn = _queue()

    result = queue.resolve_stale_analyze("v1")

    assert result == StaleAnalyzeResult(1, 2, 1)
    assert result.dead_ids == (7,)
    ((_, params),) = conn.calls
    assert params["summarizer"] is None


def test_the_grace_the_bound_and_the_name_are_bound_parameters_not_sql() -> None:
    queue, conn = _queue()

    queue.resolve_stale_analyze(
        "v1",
        summarizer_name="x'; DROP TABLE jobs; --",
        summarizer_grace_sec=90,
        summarizer_max_per_run=4,
    )

    ((sql, params),) = conn.calls
    assert params["grace_sec"] == 90
    assert params["max_per_run"] == 4
    assert params["summarizer"] == "x'; DROP TABLE jobs; --"
    assert "DROP TABLE" not in sql
    assert params["summarizer_message"].startswith("superseded: SUMMARIZER is now ")


def test_the_result_keeps_its_old_construction_and_equality_ignores_ids() -> None:
    assert StaleAnalyzeResult(1, 2) == StaleAnalyzeResult(1, 2, 0, (), 0)
    assert StaleAnalyzeResult(
        0, 0, summarizer_superseded=1, summarizer_superseded_ids=(5,)
    ) == StaleAnalyzeResult(0, 0, summarizer_superseded=1, summarizer_superseded_ids=(9,))
    assert StaleAnalyzeResult(0, 0, summarizer_superseded=1) != StaleAnalyzeResult(0, 0)
