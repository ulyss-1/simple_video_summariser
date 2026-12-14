"""Pending analyze jobs on another SUMMARIZER are superseded after a grace (#435). Needs Postgres."""

from __future__ import annotations

import logging
from typing import Any

import psycopg
import pytest
from pydantic import SecretStr

from common.config import Settings
from common.queue import StaleAnalyzeResult
from services.planner.stale_analyze import resolve_stale_analyze_jobs
from services.planner.sweep import run_reanalysis_sweep
from tests.services.planner.test_stale_analyze import (
    V,
    W,
    _analysis,
    _job,
    _queue,
    _row,
    _table,
    _video,
)
from tests.services.planner.test_sweep import _ready

pytestmark = pytest.mark.integration

LIVE_MESSAGE = "superseded: SUMMARIZER is now free"
_COLUMNS = "dedupe_key, attempts, priority, payload, created_at, run_after"


def _age(conn: psycopg.Connection[Any], job_id: int, interval: str = "2 days") -> None:
    conn.execute(
        "UPDATE jobs SET run_after = now() - %s::interval WHERE id = %s",
        (interval, job_id),
    )


def _old_job(conn: psycopg.Connection[Any], key: str, **kwargs: Any) -> int:
    job = _job(conn, key, **kwargs)
    _age(conn, job)
    return job


def _pass(
    conn: psycopg.Connection[Any],
    version: str = "v1",
    summarizer: str = "free",
    **kwargs: Any,
) -> StaleAnalyzeResult:
    return _queue(conn).resolve_stale_analyze(version, summarizer_name=summarizer, **kwargs)


def _count(conn: psycopg.Connection[Any]) -> int:
    row = conn.execute("SELECT count(*) FROM jobs").fetchone()
    assert row is not None
    return int(row[0])


def test_a_pending_job_on_another_summarizer_past_the_grace_is_superseded_and_kept(
    conn: psycopg.Connection[Any],
) -> None:
    _video(conn)
    job = _old_job(conn, "v1:ollama", priority=10, attempts=2, payload='{"force": true}')
    before = conn.execute(f"SELECT {_COLUMNS} FROM jobs WHERE id = %s", (job,)).fetchone()
    rows = _count(conn)

    result = _pass(conn)

    assert result == StaleAnalyzeResult(0, 0, summarizer_superseded=1)
    assert result.summarizer_superseded_ids == (job,)
    row = _row(conn, job)
    assert (row["state"], row["error_class"], row["last_error"]) == (
        "dead",
        None,
        LIVE_MESSAGE,
    )
    assert row["finished"] is True
    after = conn.execute(f"SELECT {_COLUMNS} FROM jobs WHERE id = %s", (job,)).fetchone()
    assert after == before
    assert _count(conn) == rows


@pytest.mark.parametrize("age", ["1 hour", "-1 hour"])
def test_a_job_inside_the_grace_or_deferred_is_untouched(
    conn: psycopg.Connection[Any], age: str
) -> None:
    _video(conn)
    job = _job(conn, "v1:ollama")
    _age(conn, job, age)
    before = _table(conn)

    assert _pass(conn) == StaleAnalyzeResult(0, 0)

    assert _table(conn) == before


def test_the_grace_is_injectable(conn: psycopg.Connection[Any]) -> None:
    _video(conn)
    job = _job(conn, "v1:ollama")
    _age(conn, job, "10 minutes")

    assert _pass(conn, summarizer_grace_sec=3600).summarizer_superseded == 0
    assert _pass(conn, summarizer_grace_sec=0).summarizer_superseded == 1
    assert _row(conn, job)["state"] == "dead"


def test_only_the_job_on_the_other_summarizer_is_superseded(
    conn: psycopg.Connection[Any],
) -> None:
    _video(conn)
    old = _old_job(conn, "v1:ollama")
    live = _old_job(conn, "v1:free")

    assert _pass(conn).summarizer_superseded_ids == (old,)

    assert _row(conn, live)["state"] == "pending"


def test_a_job_differing_in_version_and_summarizer_is_superseded_not_rekeyed(
    conn: psycopg.Connection[Any],
) -> None:
    _video(conn)
    job = _old_job(conn, "v1:ollama")

    result = _pass(conn, "v2")

    assert result == StaleAnalyzeResult(0, 0, summarizer_superseded=1)
    row = _row(conn, job)
    assert (row["state"], row["dedupe_key"]) == ("dead", "v1:ollama")
    assert _count(conn) == 1


def test_a_job_on_the_live_summarizer_with_another_version_is_still_rekeyed(
    conn: psycopg.Connection[Any],
) -> None:
    _video(conn)
    job = _old_job(conn, "v1:free")

    assert _pass(conn, "v2") == StaleAnalyzeResult(1, 0)

    assert _row(conn, job)["dedupe_key"] == "v2:free"


def test_other_states_kinds_and_malformed_keys_behave_as_before(
    conn: psycopg.Connection[Any],
) -> None:
    _video(conn)
    for state in ("running", "done", "dead"):
        _old_job(conn, "v1:ollama", state=state)
    _old_job(conn, "default", kind="ingest")
    _old_job(conn, "v1:ollama", kind="transcribe")
    bad = _old_job(conn, "v1")
    before = [r for r in _table(conn) if r[0] != bad]

    result = _pass(conn)

    assert result == StaleAnalyzeResult(0, 0, 1)
    assert result.dead_ids == (bad,)
    assert _row(conn, bad)["error_class"] == "BUG"
    assert [r for r in _table(conn) if r[0] != bad] == before


def test_a_second_pass_changes_nothing(conn: psycopg.Connection[Any]) -> None:
    _video(conn)
    _old_job(conn, "v1:ollama")
    assert _pass(conn).summarizer_superseded == 1
    after_first = _table(conn)

    assert _pass(conn) == StaleAnalyzeResult(0, 0)

    assert _table(conn) == after_first


def test_the_per_run_bound_takes_highest_priority_then_lowest_id_and_reports_the_rest(
    conn: psycopg.Connection[Any],
) -> None:
    other = "ccccccccccc"
    for vid in (V, W, other):
        _video(conn, vid)
    low = _old_job(conn, "v1:ollama", video_id=V, priority=0)
    high = _old_job(conn, "v1:ollama", video_id=W, priority=10)
    mid = _old_job(conn, "v1:ollama", video_id=other, priority=5)

    first = _pass(conn, summarizer_max_per_run=2)

    assert first.summarizer_superseded_ids == (
        high,
        mid,
    )  # ids ascending; low is left out
    assert first.summarizer_limit_reached is True
    assert _row(conn, low)["state"] == "pending"

    second = _pass(conn, summarizer_max_per_run=2)

    assert second.summarizer_superseded_ids == (low,)
    assert second.summarizer_limit_reached is False


def test_the_bound_does_not_limit_the_malformed_rule_and_does_not_rekey_the_rest(
    conn: psycopg.Connection[Any],
) -> None:
    _video(conn)
    _video(conn, W)
    first = _old_job(conn, "v1:ollama", priority=5)
    second = _old_job(conn, "v1:anthropic", video_id=W, priority=1)
    bad = [_old_job(conn, "x", video_id=V), _old_job(conn, "y", video_id=W)]

    result = _pass(conn, "v2", summarizer_max_per_run=1)

    assert result.dead == 2 and set(result.dead_ids) == set(bad)
    assert result.summarizer_superseded_ids == (first,)
    # Eligible but over the bound: not re-keyed onto v2:anthropic either.
    row = _row(conn, second)
    assert (row["state"], row["dedupe_key"]) == ("pending", "v1:anthropic")


def test_retry_dead_revives_the_job_at_its_old_key_and_the_next_pass_leaves_it(
    conn: psycopg.Connection[Any],
) -> None:
    _video(conn)
    job = _old_job(conn, "v1:ollama", attempts=3)
    _pass(conn)

    assert _queue(conn).retry_dead(job).status == "retried"

    row = _row(conn, job)
    assert (row["state"], row["dedupe_key"], row["attempts"]) == (
        "pending",
        "v1:ollama",
        0,
    )
    assert row["deferred"] is False
    assert _pass(conn) == StaleAnalyzeResult(0, 0)
    assert _row(conn, job)["state"] == "pending"


def test_a_row_another_transaction_holds_is_skipped_then_superseded_next_call(
    conn: psycopg.Connection[Any], head_dsn: str
) -> None:
    _video(conn)
    held = _old_job(conn, "v1:ollama")
    conn.commit()
    conn.execute("SET lock_timeout = '3s'")
    conn.commit()

    with psycopg.connect(head_dsn) as claimer:
        claimer.execute("SELECT id FROM jobs WHERE id = %s FOR UPDATE", (held,))
        try:
            result = _pass(conn)
        except psycopg.errors.LockNotAvailable:
            pytest.fail("the summarizer rule waited on a locked row instead of skipping it")
        assert result == StaleAnalyzeResult(0, 0)
        assert _row(conn, held)["state"] == "pending"
        claimer.rollback()

    assert _pass(conn).summarizer_superseded_ids == (held,)


@pytest.mark.parametrize("name", ["", "a:b"])
def test_an_invalid_summarizer_name_raises_before_writing(
    conn: psycopg.Connection[Any], name: str
) -> None:
    _video(conn)
    _old_job(conn, "v1:ollama")
    before = _table(conn)

    with pytest.raises(ValueError, match="summarizer_name"):
        _pass(conn, summarizer=name)

    assert _table(conn) == before


def test_end_to_end_the_sweep_recreates_the_work_once_at_the_live_key(
    conn: psycopg.Connection[Any],
) -> None:
    _ready(conn, V)
    old = _old_job(conn, "v1:ollama", priority=10)

    def tick() -> int:
        passed = _pass(conn).summarizer_superseded
        run_reanalysis_sweep(conn, _queue(conn), prompt_version="v1", summarizer_name="free")
        return passed

    assert tick() == 1
    jobs = conn.execute("SELECT id, dedupe_key, priority, state FROM jobs ORDER BY id").fetchall()
    assert jobs[0] == (old, "v1:ollama", 10, "dead")
    assert [j[1:] for j in jobs[1:]] == [("v1:free", -5, "pending")]

    assert tick() == 0
    assert conn.execute("SELECT id, state FROM jobs ORDER BY id").fetchall() == [
        (old, "dead"),
        (jobs[1][0], "pending"),
    ]


def test_end_to_end_a_video_already_analysed_gets_no_replacement(
    conn: psycopg.Connection[Any],
) -> None:
    _ready(conn, V)
    _analysis(conn, "v1")
    old = _old_job(conn, "v1:ollama")

    assert _pass(conn).summarizer_superseded_ids == (old,)
    assert (
        run_reanalysis_sweep(conn, _queue(conn), prompt_version="v1", summarizer_name="free") == 0
    )

    assert _count(conn) == 1


def test_stranded_jobs_never_reach_anthropic_outside_the_sweep_cap(
    conn: psycopg.Connection[Any], caplog: pytest.LogCaptureFixture
) -> None:
    for vid in ("aaaaaaaaaa1", "aaaaaaaaaa2", "aaaaaaaaaa3"):
        _ready(conn, vid)
        _old_job(conn, "v1:ollama", video_id=vid)

    result = _pass(conn, summarizer="anthropic")

    assert result.summarizer_superseded == 3
    assert _count(conn) == 3
    with caplog.at_level(logging.INFO, logger="services.planner.sweep"):
        enqueued = run_reanalysis_sweep(
            conn,
            _queue(conn),
            prompt_version="v1",
            summarizer_name="anthropic",
            max_jobs_anthropic=1,
            median=(1e-12, 1),
        )
    assert enqueued == 1
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING] == [
        "planner.reanalysis_sweep.cap_reached"
    ]


def _settings() -> Settings:
    return Settings(
        DATABASE_URL=SecretStr("postgresql://u:p@h/db"),
        PROMPT_VERSION="v1",
        SUMMARIZER="free",
    )


def test_the_task_logs_the_run_line_one_line_per_superseded_job_and_counts_them(
    conn: psycopg.Connection[Any], caplog: pytest.LogCaptureFixture
) -> None:
    _video(conn)
    _video(conn, W)
    first = _old_job(conn, "v1:ollama", priority=10)
    second = _old_job(conn, "v1:anthropic", video_id=W)
    caplog.set_level(logging.DEBUG, logger="services.planner.stale_analyze")

    total = resolve_stale_analyze_jobs(_queue(conn), _settings())

    assert total == 2
    (run,) = [r for r in caplog.records if r.getMessage() == "planner.stale_analyze_resolved"]
    fields = run.__dict__
    assert run.levelno == logging.INFO
    assert fields["summarizer"] == "free"
    assert fields["summarizer_superseded"] == 2
    assert fields["summarizer_superseded_ids"] == [first, second]
    assert fields["summarizer_limit_reached"] is False
    lines = [
        r.__dict__
        for r in caplog.records
        if r.getMessage() == "planner.stale_analyze.summarizer_superseded"
    ]
    assert [(d["job_id"], d["video_id"], d["dedupe_key"], d["priority"]) for d in lines] == [
        (first, V, "v1:ollama", 10),
        (second, W, "v1:anthropic", 0),
    ]
    for d in lines:
        assert d["summarizer"] == "free"
        assert 2 * 86400 - 60 < d["age_sec"] < 2 * 86400 + 3600
        assert "payload" not in d and "transcript" not in d


def test_the_task_reports_the_limit_flag(
    conn: psycopg.Connection[Any], caplog: pytest.LogCaptureFixture
) -> None:
    _video(conn)
    _video(conn, W)
    _old_job(conn, "v1:ollama")
    _old_job(conn, "v1:ollama", video_id=W)
    caplog.set_level(logging.DEBUG, logger="services.planner.stale_analyze")
    queue = _queue(conn)
    original = queue.resolve_stale_analyze

    def bounded(version: str, **kwargs: Any) -> StaleAnalyzeResult:
        return original(version, summarizer_max_per_run=1, **kwargs)

    queue.resolve_stale_analyze = bounded  # type: ignore[method-assign, assignment]

    assert resolve_stale_analyze_jobs(queue, _settings()) == 1

    (run,) = [r for r in caplog.records if r.getMessage() == "planner.stale_analyze_resolved"]
    assert run.__dict__["summarizer_limit_reached"] is True
