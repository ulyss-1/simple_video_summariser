"""Job queue port and Postgres implementation (issue #11).

Implements the job lifecycle from architecture.md §5-§6 and the error
taxonomy's retry policy from §8.4 (``common/errors.py``, #15):

- ``enqueue`` is idempotent per active ``(video_id, kind, dedupe_key)``,
  correction C1 (§0).
- ``claim`` uses the ``SKIP LOCKED`` claim query from §5 and commits the
  claim *before* yielding the job, so a handler never runs inside an open
  transaction (a multi-hour ``transcribe`` job must not hold a row lock).
- The outcome of the ``with`` block - clean exit, a classified exception,
  ``Defer`` or a cancellation - decides the next state and, for retries, the
  backoff (exponential with jitter, floored by the error class's policy).
- ``heartbeat`` and ``reap_stale`` implement §5's "Reaping (C2)".

``JobQueue`` and ``Job`` live here rather than in ``common/models.py``
because architecture.md §2 places ``queue.py`` as "JobQueue port + Postgres
adapter" and wins over §3 where the two disagree (issue #11 constraints).

All timestamps are computed by the database's own ``now()``: the only
exception is ``Defer(until=...)``, whose ``until`` is a caller-supplied
instant, not derived from the app clock. This is what keeps clock skew
between containers from misordering jobs. Jitter is drawn from an injectable
``random.Random`` so tests are deterministic.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal, Protocol

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from common.config import Settings, get_settings
from common.errors import (
    CANCELLED_LAST_ERROR,
    Cancelled,
    Defer,
    ErrorClass,
    classify,
    format_error,
    log_dead_letter,
    log_job_cancelled,
    policy,
)
from common.repo.jobs import UNSET
from common.safe_url import redact

_logger = logging.getLogger(__name__)

#: The only kinds enqueue() accepts (architecture.md §4). ``notify`` is a v2
#: kind, declared but not created (architecture.md §6), so it is deliberately
#: excluded here. Public so #44's ``routes_ops.py`` validates against the
#: same set instead of a duplicated literal.
VALID_KINDS = frozenset({"ingest", "transcribe", "analyze"})
_VALID_KINDS = VALID_KINDS

#: Priority bands (architecture.md §4). Claims run ``priority DESC``.
PRIORITY_INTERACTIVE = 10  # POST /videos: a human is waiting
PRIORITY_NORMAL = 0  # RSS-discovered new videos
PRIORITY_REANALYSIS = -5  # re-analysis sweep after a PROMPT_VERSION change (C4)
PRIORITY_BACKFILL = -10  # historical channel backfill (D9b, C4)


def analyze_dedupe_key(prompt_version: str, summarizer_name: str) -> str:
    """The ``analyze`` job dedupe key, ``"<prompt_version>:<summarizer_name>"`` (C1).

    The one place it is built; ingest, transcribe and the re-analysis sweep all use it.
    Empty parts or parts containing ``:`` raise ``ValueError``, so two different
    pairs can never produce the same key.
    """
    for label, part in (("prompt_version", prompt_version), ("summarizer_name", summarizer_name)):
        if not part or ":" in part:
            raise ValueError(f"{label} must be non-empty and contain no ':', got {part!r}")
    return f"{prompt_version}:{summarizer_name}"


#: Max attempts per kind, before the error class's own max is applied
#: (architecture.md §5, Backoff). ``transcribe``'s comes from settings
#: instead, since it is operator-tunable (MAX_ATTEMPTS_TRANSCRIBE).
_KIND_MAX_ATTEMPTS = {"ingest": 4, "analyze": 4}

_BASE_BACKOFF_SEC = 5 * 60  # 5 min
_MAX_BACKOFF_SEC = 6 * 60 * 60  # 6 h
_JITTER_FRACTION = 0.10

_REAP_LAST_ERROR = "worker lost: heartbeat stale"

#: What a cancelled outcome writes (#237), per column. Every other column is left as it is
#: (``attempts`` stays: the attempt is not refunded).
_CANCELLED_SET = {
    "state": "'dead'",
    "error_class": "'CANCELLED'",
    "last_error": "%(cancelled_error)s",
    "finished_at": "now()",
    # Typed: a ``CASE`` whose branches are both a bare NULL would be ``text``.
    "locked_by": "NULL::text",
    "locked_at": "NULL::timestamptz",
    "progress": "NULL::jsonb",
}


def _outcome_sql(normal: dict[str, str]) -> str:
    """A guarded outcome ``UPDATE`` that ends ``CANCELLED`` when a cancel was requested (#237).

    ``normal`` maps each column the usual outcome writes to its expression. Each column of
    either set becomes ``CASE WHEN cancel_requested_at IS NOT NULL THEN <cancelled> ELSE
    <usual> END``, so one statement decides: the ``SET`` list is evaluated against the
    latest committed row version, also when a cancel request committed while this
    waited on the row lock. ``RETURNING`` says which of the two happened.
    """
    items = []
    for column in dict.fromkeys([*normal, *_CANCELLED_SET]):
        usual = normal.get(column, column)
        cancelled = _CANCELLED_SET.get(column, column)
        items.append(
            f"{column} = CASE WHEN cancel_requested_at IS NOT NULL "
            f"THEN {cancelled} ELSE {usual} END"
        )
    return (
        f"UPDATE jobs SET {', '.join(items)} "
        "WHERE id=%(id)s AND locked_by=%(worker)s AND state='running' "
        "RETURNING cancel_requested_at IS NOT NULL AS cancelled"
    )


_DEFER_SQL = _outcome_sql(
    {
        "state": "'pending'",
        "run_after": "%(until)s",
        "attempts": "attempts-1",
        "locked_by": "NULL",
        "locked_at": "NULL",
        "progress": "NULL",
    }
)
#: A ``Defer`` with a reason (#393) also says why in ``last_error``, a fixed text
#: (``deferred: <reason>``), and clears ``error_class`` so the row reads as a wait,
#: not as the failure an earlier attempt left. Typed: a bare parameter in a ``CASE``
#: branch next to a typed column would not resolve.
_DEFER_REASON_SQL = _outcome_sql(
    {
        "state": "'pending'",
        "run_after": "%(until)s",
        "attempts": "attempts-1",
        "locked_by": "NULL",
        "locked_at": "NULL",
        "progress": "NULL",
        "last_error": "%(deferred_error)s::text",
        "error_class": "NULL::text",
    }
)
_HAND_BACK_SQL = _outcome_sql(
    {
        "state": "'pending'",
        "run_after": "now()",
        "attempts": "attempts-1",
        "locked_by": "NULL",
        "locked_at": "NULL",
        "progress": "NULL",
    }
)
_DEAD_SQL = _outcome_sql(
    {
        "state": "'dead'",
        "finished_at": "now()",
        "locked_by": "NULL",
        "locked_at": "NULL",
        "progress": "NULL",
        "last_error": "%(last_error)s",
        "error_class": "%(error_class)s",
    }
)
_RETRY_LATER_SQL = _outcome_sql(
    {
        "state": "'pending'",
        "run_after": "now() + (%(delay_sec)s * interval '1 second')",
        "locked_by": "NULL",
        "locked_at": "NULL",
        "progress": "NULL",
        "last_error": "%(last_error)s",
        "error_class": "%(error_class)s",
    }
)
#: A normal return ends ``done`` even with a cancel request (decision 5): its work is real.
_DONE_SQL = """
    UPDATE jobs SET state='done', finished_at=now(),
           locked_by=NULL, locked_at=NULL, progress=NULL,
           last_error=NULL, error_class=NULL
    WHERE id=%(id)s AND locked_by=%(worker)s AND state='running'
    RETURNING false AS cancelled
"""
# last_error of a malformed-key analyze job dead-lettered by resolve_stale_analyze (#200).
MALFORMED_ANALYZE_ERROR = (
    "BUG: analyze dedupe_key is malformed (not <version>:<summarizer>); "
    "unclaimable and unresolvable, dead-lettered by stale-analyze resolution"
)

_CLAIM_SQL_TEMPLATE = """
    UPDATE jobs SET state='running', locked_at=now(), started_at=now(),
                    heartbeat_at=now(), locked_by=%(worker)s, attempts=attempts+1
    WHERE id = (
        SELECT id FROM jobs
        WHERE state='pending' AND kind = ANY(%(kinds)s) AND run_after <= now(){key_filter}
        ORDER BY priority DESC, run_after
        FOR UPDATE SKIP LOCKED
        LIMIT 1)
    RETURNING *
"""
_CLAIM_SQL = _CLAIM_SQL_TEMPLATE.format(key_filter="")
#: ``claim(dedupe_key=...)`` (#100): an exact, bound-parameter match, never a pattern.
_CLAIM_SQL_KEYED = _CLAIM_SQL_TEMPLATE.format(key_filter=" AND dedupe_key = %(dedupe_key)s")

#: #100. Pending ``analyze`` jobs whose key is ``<version>:<summarizer>`` with a
#: version other than ``%(prompt_version)s``. ``FOR UPDATE SKIP LOCKED`` leaves a
#: row that is being claimed for the next tick; the regex leaves malformed keys
#: alone (``analyze_dedupe_key`` forbids ``:`` and empty parts in either half).
#: Per (video, target key) the highest ``priority`` (then lowest ``id``) is
#: re-keyed, unless the target already has a pending/running/dead job or the
#: video already has an analysis at the version; everything else is superseded.
#: A pending ``analyze`` job whose key fails that shape is unclaimable (the
#: keyed claim needs an exact well-formed key) and would be unresolvable, so the
#: ``malformed`` CTE dead-letters it with ``error_class = 'BUG'`` (#200).
#: With a ``summarizer`` (#435) a fourth rule marks a pending job whose summarizer
#: part differs, and whose ``run_after`` is past the grace, ``dead`` as superseded
#: (never re-keyed), at most ``max_per_run`` of them, highest priority first;
#: the version rule leaves exactly those eligible rows alone.
#: One statement, so one transaction: the UPDATEs touch disjoint rows.
_STALE_ANALYZE_SQL = r"""
    WITH stale AS (
        SELECT id, video_id, priority,
               %(prompt_version)s::text || ':' || split_part(dedupe_key, ':', 2) AS target_key
        FROM jobs
        WHERE kind = 'analyze' AND state = 'pending'
          AND dedupe_key ~ '^[^:]+:[^:]+$'
          AND split_part(dedupe_key, ':', 1) <> %(prompt_version)s
          AND NOT (%(summarizer)s::text IS NOT NULL
                   AND split_part(dedupe_key, ':', 2) <> %(summarizer)s::text
                   AND run_after <= now() - make_interval(secs => %(grace_sec)s::float8))
        FOR UPDATE SKIP LOCKED
    ),
    ranked AS (
        SELECT s.id, s.target_key,
               row_number() OVER (PARTITION BY s.video_id, s.target_key
                                  ORDER BY s.priority DESC, s.id) = 1
               AND NOT EXISTS (
                   SELECT 1 FROM jobs j
                   WHERE j.video_id = s.video_id AND j.kind = 'analyze'
                     AND j.dedupe_key = s.target_key
                     AND j.state IN ('pending', 'running', 'dead'))
               AND NOT EXISTS (
                   SELECT 1 FROM analyses a
                   WHERE a.video_id = s.video_id
                     AND a.prompt_version = %(prompt_version)s) AS rekey
        FROM stale s
    ),
    rekeyed AS (
        UPDATE jobs j SET dedupe_key = r.target_key
        FROM ranked r WHERE j.id = r.id AND r.rekey
        RETURNING j.id
    ),
    superseded AS (
        UPDATE jobs j SET state = 'dead', finished_at = now(), error_class = NULL,
                          last_error = %(message)s
        FROM ranked r WHERE j.id = r.id AND NOT r.rekey
        RETURNING j.id
    )
    ,
    malformed AS (
        SELECT id FROM jobs
        WHERE kind = 'analyze' AND state = 'pending'
          AND dedupe_key !~ '^[^:]+:[^:]+$'
        FOR UPDATE SKIP LOCKED
    ),
    dead_lettered AS (
        UPDATE jobs j SET state = 'dead', finished_at = now(), error_class = 'BUG',
                          last_error = %(malformed_message)s
        FROM malformed m WHERE j.id = m.id
        RETURNING j.id
    )
    ,
    summ_candidates AS (
        SELECT id, row_number() OVER (ORDER BY priority DESC, id) AS rn
        FROM (
            SELECT id, priority FROM jobs
            WHERE %(summarizer)s::text IS NOT NULL
              AND kind = 'analyze' AND state = 'pending'
              AND dedupe_key ~ '^[^:]+:[^:]+$'
              AND split_part(dedupe_key, ':', 2) <> %(summarizer)s::text
              AND run_after <= now() - make_interval(secs => %(grace_sec)s::float8)
            ORDER BY priority DESC, id
            LIMIT %(max_per_run)s + 1
            FOR UPDATE SKIP LOCKED
        ) locked
    ),
    summ_superseded AS (
        UPDATE jobs j SET state = 'dead', finished_at = now(), error_class = NULL,
                          last_error = %(summarizer_message)s
        FROM summ_candidates c WHERE j.id = c.id AND c.rn <= %(max_per_run)s
        RETURNING j.id, j.video_id, j.dedupe_key, j.priority,
                  extract(epoch FROM now() - j.run_after)::float8 AS age_sec
    )
    SELECT (SELECT count(*) FROM rekeyed), (SELECT count(*) FROM superseded),
           (SELECT coalesce(array_agg(id ORDER BY id), '{}') FROM dead_lettered),
           (SELECT coalesce(json_agg(json_build_object(
                'id', id, 'video_id', video_id, 'dedupe_key', dedupe_key,
                'priority', priority, 'age_sec', age_sec) ORDER BY id), '[]'::json)
              FROM summ_superseded),
           (SELECT count(*) > %(max_per_run)s FROM summ_candidates)
"""

#: #44. ``NOT EXISTS`` only looks at active-index states, matching the
#: superseded-by-a-later-attempt case the AC describes (an auto-caption
#: fallback ingest, a later resubmission); a finished (done) later job also
#: counts, since ``id > j.id`` alone is enough once ``state = 'dead'`` has
#: already excluded this very row.
#: ``candidate`` locks and captures the pre-update ``attempts`` (the route's
#: log line needs "the previous attempts", which the plain ``UPDATE ...
#: RETURNING *`` below would otherwise only show as the new value, 0) in the
#: same statement as the write, so there is still no read-then-write gap.
_RETRYABLE_PREDICATE = """
        j.state = 'dead'
          AND EXISTS (SELECT 1 FROM videos v WHERE v.video_id = j.video_id)
          AND NOT EXISTS (
              SELECT 1 FROM jobs newer
              WHERE newer.video_id = j.video_id AND newer.kind = j.kind
                AND newer.dedupe_key = j.dedupe_key AND newer.id > j.id
          )"""

_RETRY_DEAD_SQL = f"""
    WITH candidate AS (
        SELECT id, attempts AS prev_attempts
        FROM jobs j
        WHERE j.id = %(id)s AND {_RETRYABLE_PREDICATE}
        FOR UPDATE
    )
    UPDATE jobs j SET state='pending', attempts=0, run_after=now(),
                      finished_at=NULL, locked_by=NULL, locked_at=NULL,
                      heartbeat_at=NULL, cancel_requested_at=NULL
    FROM candidate c
    WHERE j.id = c.id
    RETURNING j.*, c.prev_attempts
"""

#: #113. The filters are bound parameters only: ``%(kind)s`` is NULL for "any
#: kind", ``%(filter_class)s`` is false for "any class" (so a NULL
#: ``%(error_class)s`` can mean the reaped jobs, ``error_class IS NULL``).
_BULK_FILTER = """
        AND (%(kind)s::text IS NULL OR j.kind = %(kind)s::text)
        AND (NOT %(filter_class)s::boolean
             OR j.error_class IS NOT DISTINCT FROM %(error_class)s::text)"""

#: ``limit + 1`` candidates are locked (``SKIP LOCKED``: a row another
#: transaction holds is not eligible for this call) so ``has_more`` needs no
#: ``count(*)``; only the newest ``limit`` of them are updated. ``attempts``
#: before the update comes from the same statement, as in ``_RETRY_DEAD_SQL``.
_RETRY_DEAD_MATCHING_SQL = f"""
    WITH candidate AS (
        SELECT id, attempts AS prev_attempts
        FROM jobs j
        WHERE {_RETRYABLE_PREDICATE}{_BULK_FILTER}
        ORDER BY j.id DESC
        LIMIT %(fetch)s
        FOR UPDATE SKIP LOCKED
    ), chosen AS (
        SELECT id, prev_attempts FROM candidate ORDER BY id DESC LIMIT %(limit)s
    )
    UPDATE jobs j SET state='pending', attempts=0, run_after=now(),
                      finished_at=NULL, locked_by=NULL, locked_at=NULL,
                      heartbeat_at=NULL, cancel_requested_at=NULL
    FROM chosen c
    WHERE j.id = c.id AND j.state = 'dead'
    RETURNING j.id, j.video_id, j.kind, j.error_class, c.prev_attempts,
              (SELECT count(*) FROM candidate) AS n_candidates
"""

_RETRY_DEAD_MATCHING_DRY_RUN_SQL = f"""
    SELECT j.id, j.video_id, j.kind, j.error_class, j.attempts AS prev_attempts
    FROM jobs j
    WHERE {_RETRYABLE_PREDICATE}{_BULK_FILTER}
    ORDER BY j.id DESC
    LIMIT %(fetch)s
"""

#: The most jobs one ``retry_dead_matching`` call may re-queue (#113).
MAX_BULK_RETRY = 50


@dataclass(frozen=True, slots=True)
class BulkRetriedJob:
    """One job ``retry_dead_matching`` re-queued; ``error_class`` and
    ``prev_attempts`` are the values it had before (the class is unchanged)."""

    job_id: int
    video_id: str
    kind: str
    error_class: str | None
    prev_attempts: int


@dataclass(frozen=True, slots=True)
class BulkRetryResult:
    """Result of ``retry_dead_matching``; ``jobs`` is ``id`` descending."""

    jobs: tuple[BulkRetriedJob, ...]
    has_more: bool

    @property
    def job_ids(self) -> list[int]:
        return [job.job_id for job in self.jobs]


@dataclass(frozen=True, slots=True)
class CancelledJob:
    """One ``ingest`` job ``PostgresQueue.cancel_backfill`` deleted (#116)."""

    job_id: int
    video_id: str


@dataclass(frozen=True, slots=True)
class StaleAnalyzeResult:
    """What ``PostgresQueue.resolve_stale_analyze`` did (#100)."""

    rekeyed: int
    superseded: int
    #: Malformed-key jobs dead-lettered as ``BUG`` (#200); ids are not compared.
    dead: int = 0
    dead_ids: tuple[int, ...] = field(default=(), compare=False)
    #: Pending jobs on another SUMMARIZER marked ``dead`` as superseded (#435).
    summarizer_superseded: int = 0
    summarizer_superseded_ids: tuple[int, ...] = field(default=(), compare=False)
    #: Per-job facts for the planner's log lines; not compared.
    summarizer_superseded_jobs: tuple[SupersededSummarizerJob, ...] = field(
        default=(), compare=False
    )
    #: True when more eligible jobs were left for the next call (the per-run bound).
    summarizer_limit_reached: bool = field(default=False, compare=False)


@dataclass(frozen=True, slots=True)
class SupersededSummarizerJob:
    """One job ``resolve_stale_analyze`` marked superseded by a SUMMARIZER switch (#435)."""

    job_id: int
    video_id: str
    dedupe_key: str
    priority: int
    age_sec: float


@dataclass(frozen=True, slots=True)
class Job:
    """One row of ``jobs``, as returned by ``claim`` (architecture.md §6)."""

    id: int
    video_id: str
    kind: str
    dedupe_key: str
    state: str
    priority: int
    payload: dict[str, Any]
    attempts: int
    last_error: str | None
    error_class: str | None
    run_after: datetime
    locked_by: str | None
    locked_at: datetime | None
    heartbeat_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    #: Latest claim (#60); ``NULL`` for rows from before the column existed.
    #: No transition clears it.
    started_at: datetime | None = None
    #: When the planner announced this dead-letter to the operator (#67).
    alerted_at: datetime | None = None
    #: Live figures of a running transcribe job (#245); cleared on every exit from ``running``.
    progress: dict[str, Any] | None = None
    #: When a user asked to cancel this job (#237); ``None`` when nobody did.
    cancel_requested_at: datetime | None = None


class HeartbeatResult(StrEnum):
    """What ``JobQueue.heartbeat`` found (#237)."""

    #: The job is still held by this worker, and nobody asked to cancel it.
    HELD = "held"
    #: Still held, and a user asked to cancel it: the worker sets ``ctx.cancelled``.
    CANCEL_REQUESTED = "cancel_requested"
    #: Not held any more (reaped, finished, reclaimed).
    LOST = "lost"


def _job_from_row(row: dict[str, Any]) -> Job:
    return Job(**row)


@dataclass(frozen=True, slots=True)
class RetryOutcome:
    """Result of ``PostgresQueue.retry_dead`` (#44); the route maps ``status``
    to a response.

    - ``"retried"``: ``job`` is the now-``pending`` job (same id);
      ``prev_attempts`` is its attempt count just before the retry, for the
      route's log line.
    - ``"not_found"``: no job has that id.
    - ``"not_dead"``: the job exists but is ``state`` (not ``dead``), or it is ``dead``
      but its video was deleted (#303), which no retry can bring back.
    - ``"superseded"``: a newer job exists for the same
      ``(video_id, kind, dedupe_key)``; ``newer_job_id`` is its id
      (always set, whether the initial check or a lost race against a
      concurrent ``enqueue`` caught it).
    """

    status: Literal["retried", "not_found", "not_dead", "superseded"]
    job: Job | None = None
    state: str | None = None
    newer_job_id: int | None = None
    prev_attempts: int | None = None


class JobQueue(Protocol):
    """The queue port (architecture.md §3; §2 wins on where it lives)."""

    def enqueue(
        self,
        kind: str,
        video_id: str,
        *,
        dedupe_key: str = "default",
        payload: dict[str, Any] | None = None,
        priority: int = 0,
        run_after: datetime | None = None,
    ) -> int | None: ...

    def handoff(
        self,
        parent_job_id: int,
        kind: str,
        video_id: str,
        *,
        dedupe_key: str = "default",
        payload: dict[str, Any] | None = None,
        priority: int = 0,
        run_after: datetime | None = None,
    ) -> int | None:
        """Enqueue the successor of a running job; raises ``Cancelled`` (#237) and
        enqueues nothing when the parent has a cancel request."""
        ...

    def claim(
        self, kinds: Sequence[str], *, worker: str, dedupe_key: str | None = None
    ) -> AbstractContextManager[Job | None]: ...

    def heartbeat(self, job_id: int, worker: str) -> HeartbeatResult: ...

    def cancel_requested(self, job_id: int, worker: str) -> HeartbeatResult: ...

    def reap_stale(self, older_than_sec: int | None = None) -> int: ...

    def fail_job(self, job: Job, worker: str, exc: BaseException) -> None: ...

    def force_pending(self, job_id: int, priority: int) -> bool: ...

    def raise_priority(self, video_id: str, priority: int) -> list[int]: ...


class _Outcome(StrEnum):
    LOST = "lost"
    APPLIED = "applied"
    CANCELLED = "cancelled"


class PostgresQueue:
    """``JobQueue`` backed by the ``jobs`` table (architecture.md §5-§6).

    Receives a connection; never opens its own (architecture.md §2's
    "Database connection" acceptance criterion - see ``common/db.py``).
    """

    def __init__(
        self,
        conn: psycopg.Connection[Any],
        *,
        settings: Settings | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self._conn = conn
        self._settings = settings if settings is not None else get_settings()
        self._rng = rng if rng is not None else random.Random()

    def close(self) -> None:
        """Close the underlying connection.

        Not part of the ``JobQueue`` Protocol (issue #106): only a caller that
        holds a ``PostgresQueue`` - the worker discarding a broken heartbeat
        connection - uses it.
        """
        self._conn.close()

    # -- enqueue -----------------------------------------------------------

    def enqueue(
        self,
        kind: str,
        video_id: str,
        *,
        dedupe_key: str = "default",
        payload: dict[str, Any] | None = None,
        priority: int = 0,
        run_after: datetime | None = None,
    ) -> int | None:
        if kind not in _VALID_KINDS:
            raise ValueError(
                f"unknown job kind {kind!r}; expected one of {sorted(_VALID_KINDS)}"
            )
        with self._conn.transaction(), self._conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO jobs (video_id, kind, dedupe_key, payload, priority, run_after)
                VALUES (%(video_id)s, %(kind)s, %(dedupe_key)s, %(payload)s,
                        %(priority)s, COALESCE(%(run_after)s, now()))
                ON CONFLICT (video_id, kind, dedupe_key)
                    WHERE state IN ('pending', 'running')
                DO NOTHING
                RETURNING id
                """,
                {
                    "video_id": video_id,
                    "kind": kind,
                    "dedupe_key": dedupe_key,
                    "payload": Jsonb(payload if payload is not None else {}),
                    "priority": priority,
                    "run_after": run_after,
                },
            )
            row = cur.fetchone()
        return int(row[0]) if row is not None else None

    def handoff(
        self,
        parent_job_id: int,
        kind: str,
        video_id: str,
        *,
        dedupe_key: str = "default",
        payload: dict[str, Any] | None = None,
        priority: int = 0,
        run_after: datetime | None = None,
    ) -> int | None:
        if kind not in _VALID_KINDS:
            raise ValueError(
                f"unknown job kind {kind!r}; expected one of {sorted(_VALID_KINDS)}"
            )
        with self._conn.transaction(), self._conn.cursor() as cur:
            # Lock order: the parent job row, then the video (as delete_video, #237).
            # The parent lock serializes this with a cancel request, which locks the
            # video's jobs before it writes; the refusal below reads the committed value.
            cur.execute(
                "SELECT priority, cancel_requested_at FROM jobs"
                " WHERE id = %s AND video_id = %s FOR UPDATE",
                (parent_job_id, video_id),
            )
            parent = cur.fetchone()
            cur.execute("SELECT 1 FROM videos WHERE video_id = %s FOR UPDATE", (video_id,))
            video_found = cur.fetchone() is not None
            # The request is read before the video's existence: a delete (#303) keeps
            # the running parent with its request and removes the video, and that
            # parent must end CANCELLED, not fail with a ValueError.
            if parent is not None and parent[1] is not None:
                raise Cancelled()
            if not video_found:
                raise ValueError(f"no video {video_id!r} for handoff")
            if parent is None:
                raise ValueError(
                    f"parent job {parent_job_id} does not belong to video {video_id!r}"
                )
            cur.execute(
                """
                INSERT INTO jobs (video_id, kind, dedupe_key, payload, priority, run_after)
                VALUES (%(video_id)s, %(kind)s, %(dedupe_key)s, %(payload)s,
                        %(priority)s, COALESCE(%(run_after)s, now()))
                ON CONFLICT (video_id, kind, dedupe_key)
                    WHERE state IN ('pending', 'running')
                DO NOTHING
                RETURNING id
                """,
                {
                    "video_id": video_id,
                    "kind": kind,
                    "dedupe_key": dedupe_key,
                    "payload": Jsonb(payload if payload is not None else {}),
                    "priority": max(int(parent[0]), priority),
                    "run_after": run_after,
                },
            )
            row = cur.fetchone()
        return int(row[0]) if row is not None else None

    # -- claim ---------------------------------------------------------------

    @contextmanager
    def claim(
        self, kinds: Sequence[str], *, worker: str, dedupe_key: str | None = None
    ) -> Iterator[Job | None]:
        """Claim the best pending job of ``kinds``, or yield ``None``.

        With ``dedupe_key`` only a job whose key equals it exactly is eligible
        (#100): an analyzer passes ``analyze_dedupe_key(PROMPT_VERSION, name)``
        so it never claims a job it would have to hand back. The filter applies
        to every kind in ``kinds``, so pass a key only for a single-kind claim.
        """
        job = self._do_claim(kinds, worker, dedupe_key)
        if job is None:
            yield None
            return
        try:
            yield job
        except Defer as defer:
            if defer.reason is None:
                outcome = self._resolve(job, worker, _DEFER_SQL, {"until": defer.until})
            else:
                outcome = self._resolve(
                    job,
                    worker,
                    _DEFER_REASON_SQL,
                    {"until": defer.until, "deferred_error": f"deferred: {defer.reason}"},
                )
            self._log_cancelled(job, outcome)
        except (Cancelled, KeyboardInterrupt, SystemExit) as stop:
            outcome = self._resolve(job, worker, _HAND_BACK_SQL, {})
            self._log_cancelled(job, outcome)
            # A user cancel (#237) is terminal and the worker carries on, so the
            # exception ends here; a shutdown hands the job back and propagates.
            if outcome is not _Outcome.CANCELLED or not isinstance(stop, Cancelled):
                raise
        except Exception as exc:  # noqa: BLE001
            # Intentionally blind: this is the queue's safety net. Every
            # failure a handler can raise must be classified and recorded
            # (architecture.md 8.4) rather than crashing the worker loop -
            # Cancelled/KeyboardInterrupt/SystemExit and Defer, which do
            # propagate, are already peeled off above.
            self._fail(job, worker, exc)
        else:
            self._resolve(job, worker, _DONE_SQL, {})

    def _do_claim(
        self, kinds: Sequence[str], worker: str, dedupe_key: str | None = None
    ) -> Job | None:
        params: dict[str, Any] = {"kinds": list(kinds), "worker": worker}
        sql = _CLAIM_SQL
        if dedupe_key is not None:
            params["dedupe_key"] = dedupe_key
            sql = _CLAIM_SQL_KEYED
        with self._conn.transaction(), self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            row = cur.fetchone()
        return _job_from_row(row) if row is not None else None

    def fail_job(self, job: Job, worker: str, exc: BaseException) -> None:
        """Record ``exc`` as a failed attempt of a job this worker holds (#66).

        The same outcome ``claim`` gives a handler that raised ``exc``: retry
        with backoff, or dead-letter at max attempts. For a caller outside
        the handler's own ``with queue.claim(...)`` block, namely the worker's
        runtime-limit watchdog, which acts while the handler is still wedged.
        Guarded by ``locked_by`` like every other outcome, so a job already
        reaped and reclaimed is left alone.
        """
        self._fail(job, worker, exc)

    def _fail(self, job: Job, worker: str, exc: BaseException) -> None:
        error_class = classify(exc)
        pol = policy(error_class)
        last_error = format_error(exc)

        dead = not pol.retry
        if not dead:
            kind_max = self._kind_max_attempts(job.kind)
            class_max = pol.max_attempts if pol.max_attempts is not None else kind_max
            effective_max = min(kind_max, class_max)
            dead = job.attempts >= effective_max

        if dead:
            outcome = self._resolve(
                job,
                worker,
                _DEAD_SQL,
                {"last_error": last_error, "error_class": error_class.value},
            )
            # Only a row actually moved to 'dead' is a dead-letter; a zero-row
            # outcome is the reaped-and-reclaimed race (#193), and a cancelled
            # one is not a failure (#237).
            if outcome is _Outcome.APPLIED:
                log_dead_letter(
                    job_id=job.id,
                    kind=job.kind,
                    error_class=error_class,
                    last_error=last_error,
                    video_id=job.video_id,
                )
            self._log_cancelled(job, outcome)
            return

        retry_after_sec = getattr(exc, "retry_after_sec", None)
        delay_sec = self._compute_backoff_sec(
            job.attempts, pol.min_backoff, retry_after_sec
        )
        outcome = self._resolve(
            job,
            worker,
            _RETRY_LATER_SQL,
            {
                "delay_sec": delay_sec,
                "last_error": last_error,
                "error_class": error_class.value,
            },
        )
        self._log_cancelled(job, outcome)

    def _compute_backoff_sec(
        self,
        attempts: int,
        min_backoff: timedelta | None,
        retry_after_sec: int | None,
    ) -> float:
        # int.__pow__ types as Any for a non-literal exponent (a negative one
        # would produce a float), so pin the annotation explicitly.
        base: int = min(_BASE_BACKOFF_SEC * (2 ** (attempts - 1)), _MAX_BACKOFF_SEC)
        jitter = self._rng.uniform(-_JITTER_FRACTION, _JITTER_FRACTION)
        delay = base * (1 + jitter)
        if min_backoff is not None:
            delay = max(delay, min_backoff.total_seconds())
        if retry_after_sec is not None:
            delay = max(delay, float(retry_after_sec))
        return delay

    def _kind_max_attempts(self, kind: str) -> int:
        if kind == "transcribe":
            return self._settings.MAX_ATTEMPTS_TRANSCRIBE
        return _KIND_MAX_ATTEMPTS.get(kind, 4)

    def _resolve(
        self, job: Job, worker: str, sql: str, params: dict[str, Any]
    ) -> _Outcome:
        """Run an outcome UPDATE (which ``RETURNING``s whether it cancelled the job)."""
        with self._conn.transaction(), self._conn.cursor() as cur:
            cur.execute(
                sql,
                {
                    **params,
                    "id": job.id,
                    "worker": worker,
                    "cancelled_error": CANCELLED_LAST_ERROR,
                },
            )
            row = cur.fetchone()
        if row is None:
            _logger.warning(
                "job outcome update matched no rows; it was likely "
                "reaped and reclaimed by another worker",
                extra={"job_id": job.id, "worker": worker, "kind": job.kind},
            )
            return _Outcome.LOST
        return _Outcome.CANCELLED if row[0] else _Outcome.APPLIED

    @staticmethod
    def _log_cancelled(job: Job, outcome: _Outcome) -> None:
        if outcome is _Outcome.CANCELLED:
            log_job_cancelled(job_id=job.id, video_id=job.video_id, kind=job.kind)

    # -- retry_dead ------------------------------------------------------------

    def retry_dead(self, job_id: int) -> RetryOutcome:
        """Put a ``dead`` job back to ``pending`` with ``attempts = 0`` (#44).

        Same id, same ``priority``/``payload``/``dedupe_key``/``created_at``;
        ``error_class`` and ``last_error`` are kept so the Ops view still
        shows why it died. Refuses (``RetryOutcome.status``) a job that is
        not ``dead``, one superseded by a newer job for the same
        ``(video_id, kind, dedupe_key)`` (higher id, any state - only the
        newest job for a key may be revived), or one that no longer exists.
        The state check and the write are one conditional ``UPDATE ...
        WHERE ... NOT EXISTS (...) RETURNING``, never a read then a write.
        The exception must propagate out of ``self._conn.transaction()``'s
        own ``with`` block to roll back and leave the connection ``IDLE``
        (as in ``enqueue``'s own ``UniqueViolation`` case) before this method
        catches it: a concurrent ``enqueue`` that still wins the race raises
        ``UniqueViolation``, reported the same way as a pre-existing newer
        job (including its id), never a 500. If no newer job can be found at
        all, ``RuntimeError`` is raised rather than a ``superseded`` outcome
        with no id.
        """
        try:
            with self._conn.transaction(), self._conn.cursor(row_factory=dict_row) as cur:
                cur.execute(_RETRY_DEAD_SQL, {"id": job_id})
                row = cur.fetchone()
        except psycopg.errors.UniqueViolation:
            # Lost the race to a concurrent enqueue. The transaction rolled
            # back, so the job is still ``dead``; fall through to the same
            # lookup the pre-existing-newer-job path uses to name the winner.
            row = None

        if row is not None:
            prev_attempts = row.pop("prev_attempts")
            return RetryOutcome(
                "retried", job=_job_from_row(row), prev_attempts=prev_attempts
            )

        existing = self._conn.execute(
            "SELECT video_id, kind, dedupe_key, state FROM jobs WHERE id = %s", (job_id,)
        ).fetchone()
        if existing is None:
            return RetryOutcome("not_found")
        video_id, kind, dedupe_key, state = existing
        if state != "dead":
            return RetryOutcome("not_dead", state=state)

        if not self._conn.execute(
            "SELECT 1 FROM videos WHERE video_id = %s", (video_id,)
        ).fetchone():
            # The video was deleted (#303): a dead row of it (the record of a cancelled
            # running job) is not revivable. The route answers like a job that is not dead.
            return RetryOutcome("not_dead", state=state)

        newer = self._conn.execute(
            """
            SELECT id FROM jobs
            WHERE video_id = %(video_id)s AND kind = %(kind)s
              AND dedupe_key = %(dedupe_key)s AND id > %(id)s
            ORDER BY id DESC LIMIT 1
            """,
            {"video_id": video_id, "kind": kind, "dedupe_key": dedupe_key, "id": job_id},
        ).fetchone()
        if newer is None:
            # "superseded" without a newer job to name would be a lie (and a
            # ``job_id: null`` in the 409). The only unique index on jobs is
            # the active-key one, so this means the winner vanished (e.g. a
            # cascade delete) between the failure and this lookup: fail loudly
            # rather than invent an answer.
            raise RuntimeError(
                f"retry_dead({job_id}): superseded but no newer job found"
            )
        return RetryOutcome("superseded", newer_job_id=int(newer[0]))

    # -- heartbeat -----------------------------------------------------------

    def retry_dead_matching(
        self,
        *,
        kind: str | None = None,
        error_class: str | None | Any = UNSET,
        limit: int,
        dry_run: bool = False,
    ) -> BulkRetryResult:
        """Put up to ``limit`` ``dead`` jobs matching the filters back to ``pending`` (#113).

        Eligible: ``state = 'dead'``, matching every given filter (AND), and
        not superseded (no higher id for the same ``(video_id, kind,
        dedupe_key)``; the same predicate as ``retry_dead``). The newest
        ``limit`` (``id`` descending) are retried with ``retry_dead``'s exact
        transition. ``kind=None`` is any kind; ``error_class`` left ``UNSET``
        is any class, ``None`` is ``error_class IS NULL``. Unknown kinds and
        classes and a ``limit`` outside ``1..MAX_BULK_RETRY`` raise
        ``ValueError`` before any SQL runs.

        One statement selects (``limit + 1`` rows, so ``has_more`` needs no
        count) and updates; a concurrent ``enqueue`` winning a key raises
        ``UniqueViolation`` and nothing is retried. ``dry_run`` runs the same
        selection read-only. Not on the ``JobQueue`` Protocol.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_BULK_RETRY:
            raise ValueError(f"limit must be an integer from 1 to {MAX_BULK_RETRY}")
        if kind is not None and kind not in _VALID_KINDS:
            raise ValueError(f"unknown job kind {kind!r}; expected one of {sorted(_VALID_KINDS)}")
        filter_class = error_class is not UNSET
        if filter_class and error_class is not None and error_class not in {c.value for c in ErrorClass}:
            raise ValueError(f"unknown error class {error_class!r}")
        params = {
            "kind": kind,
            "filter_class": filter_class,
            "error_class": error_class if filter_class else None,
            "fetch": limit + 1,
            "limit": limit,
        }
        sql = _RETRY_DEAD_MATCHING_DRY_RUN_SQL if dry_run else _RETRY_DEAD_MATCHING_SQL
        with self._conn.transaction(), self._conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
        if dry_run:
            has_more = len(rows) > limit
            rows = rows[:limit]
        else:
            has_more = bool(rows) and rows[0]["n_candidates"] > limit
        rows.sort(key=lambda row: row["id"], reverse=True)
        return BulkRetryResult(
            jobs=tuple(
                BulkRetriedJob(
                    job_id=row["id"],
                    video_id=row["video_id"],
                    kind=row["kind"],
                    error_class=row["error_class"],
                    prev_attempts=row["prev_attempts"],
                )
                for row in rows
            ),
            has_more=has_more,
        )

    def heartbeat(self, job_id: int, worker: str) -> HeartbeatResult:
        """Refresh ``heartbeat_at``; say whether the job is held and cancel-requested (#237)."""
        with self._conn.transaction(), self._conn.cursor() as cur:
            cur.execute(
                """
                UPDATE jobs SET heartbeat_at = now()
                WHERE id = %(id)s AND state = 'running' AND locked_by = %(worker)s
                RETURNING cancel_requested_at IS NOT NULL
                """,
                {"id": job_id, "worker": worker},
            )
            row = cur.fetchone()
        if row is None:
            return HeartbeatResult.LOST
        return HeartbeatResult.CANCEL_REQUESTED if row[0] else HeartbeatResult.HELD

    def cancel_requested(self, job_id: int, worker: str) -> HeartbeatResult:
        """Read-only twin of ``heartbeat`` (#395): same answer, writes nothing."""
        with self._conn.transaction(), self._conn.cursor() as cur:
            cur.execute(
                """
                SELECT cancel_requested_at IS NOT NULL FROM jobs
                WHERE id = %(id)s AND state = 'running' AND locked_by = %(worker)s
                """,
                {"id": job_id, "worker": worker},
            )
            row = cur.fetchone()
        if row is None:
            return HeartbeatResult.LOST
        return HeartbeatResult.CANCEL_REQUESTED if row[0] else HeartbeatResult.HELD

    def force_pending(self, job_id: int, priority: int) -> bool:
        """Make a ``pending`` job a forced one at no less than ``priority`` (#101).

        Merges ``{"force": true}`` into its payload (other keys stay) and sets
        ``priority = GREATEST(priority, <priority>)``, so a job above it is
        never lowered. A job claimed or finished in the meantime matches no
        row: ``False``, nothing written.
        """
        return bool(
            self._update_pending(
                """payload = payload || '{"force": true}'::jsonb,
                    priority = GREATEST(priority, %(priority)s)""",
                "id = %(id)s",
                {"id": job_id, "priority": priority},
            )
        )

    def raise_priority(self, video_id: str, priority: int) -> list[int]:
        """Raise queued work and running successor producers for one video (#103, #155)."""
        with self._conn.transaction(), self._conn.cursor() as cur:
            # Jobs first, then the video: the order of delete_video, handoff and
            # the cancel request (#237), so none of them can deadlock another.
            cur.execute(
                "SELECT id FROM jobs WHERE video_id = %s ORDER BY id FOR UPDATE", (video_id,)
            )
            cur.fetchall()
            cur.execute("SELECT 1 FROM videos WHERE video_id = %s FOR UPDATE", (video_id,))
            cur.fetchone()
            cur.execute(
                """
                UPDATE jobs SET priority = %(priority)s
                WHERE video_id = %(video_id)s AND priority < %(priority)s
                  AND (state = 'pending'
                       OR (state = 'running' AND kind IN ('ingest', 'transcribe')))
                RETURNING id
                """,
                {"video_id": video_id, "priority": priority},
            )
            return [int(row[0]) for row in cur.fetchall()]

    def cancel_backfill(self, channel_id: str, backfill_id: str) -> list[CancelledJob]:
        """Delete one backfill's still-``pending`` ``ingest`` jobs of a channel (#116).

        A job qualifies only when all of these hold: ``kind = 'ingest'``,
        ``state = 'pending'``, ``priority = PRIORITY_BACKFILL`` (a job a human
        re-submitted and #103 raised stays), ``payload->>'backfill_id'`` equals
        ``backfill_id`` and its video belongs to ``channel_id``. The rows are
        deleted, not dead-lettered (a dead job would reach the dead list and
        alerts). Returns them ordered by ``video_id``.

        One ``DELETE`` decides and writes together: ``state = 'pending'`` sits
        in its own ``WHERE``, so a job a worker claimed while this waited on
        the row lock is re-checked and skipped. Both arguments are bound
        parameters; an empty one is refused rather than matched. The caller
        owns the surrounding transaction (this nests as a savepoint inside
        it). PostgresQueue only, not on the ``JobQueue`` Protocol.
        """
        if not channel_id or not backfill_id:
            raise ValueError("cancel_backfill needs a channel_id and a backfill_id")
        with self._conn.transaction(), self._conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM jobs j USING videos v
                WHERE v.video_id = j.video_id
                  AND v.channel_id = %(channel_id)s
                  AND j.kind = 'ingest'
                  AND j.state = 'pending'
                  AND j.priority = %(priority)s
                  AND j.payload->>'backfill_id' = %(backfill_id)s
                RETURNING j.id, j.video_id
                """,
                {
                    "channel_id": channel_id,
                    "backfill_id": backfill_id,
                    "priority": PRIORITY_BACKFILL,
                },
            )
            rows = cur.fetchall()
        return sorted((CancelledJob(int(r[0]), str(r[1])) for r in rows), key=lambda c: c.video_id)

    def _update_pending(self, set_sql: str, where_sql: str, params: dict[str, Any]) -> list[int]:
        """``UPDATE ... RETURNING id`` over ``pending`` jobs, in one transaction.

        ``state = 'pending'`` sits in the statement's own ``WHERE``, so under
        READ COMMITTED a job claimed while this waited on its row lock is
        re-checked and skipped, never read first and written later.
        """
        with self._conn.transaction(), self._conn.cursor() as cur:
            cur.execute(
                f"UPDATE jobs SET {set_sql} WHERE state = 'pending' AND {where_sql} RETURNING id",
                params,
            )
            return [int(row[0]) for row in cur.fetchall()]

    # -- reap_stale ------------------------------------------------------------

    def reap_stale(self, older_than_sec: int | None = None) -> int:
        """Return stale ``running`` jobs to ``pending``, or dead-letter them.

        Clears ``error_class`` to NULL on every job it touches, whether the
        outcome is ``pending`` or ``dead``. A NULL ``error_class`` together
        with ``last_error = 'worker lost: heartbeat stale'`` means "lost
        heartbeat, cause unknown" - distinct from any non-NULL class a
        handler-raised exception left via ``_fail`` (issue #114).
        """
        threshold = (
            self._settings.REAP_AFTER_SEC if older_than_sec is None else older_than_sec
        )
        if threshold <= 0:
            # A zero threshold would reap every running job.
            raise ValueError(f"older_than_sec must be positive, got {threshold}")
        # One statement, so one transaction. Candidates are locked with
        # SKIP LOCKED: a row an in-flight heartbeat or outcome write holds is
        # left for the next pass, and a row whose heartbeat committed before
        # we got its lock is re-checked against the WHERE by Postgres. The
        # outer WHERE repeats the staleness test for the same reason.
        with (
            self._conn.transaction(),
            self._conn.cursor(row_factory=dict_row) as cur,
        ):
            cur.execute(
                """
                WITH stale AS (
                    SELECT id, video_id, kind, attempts, locked_by FROM jobs
                    WHERE state = 'running'
                      AND (heartbeat_at IS NULL
                           OR heartbeat_at < now() - (%(threshold)s * interval '1 second'))
                    ORDER BY id
                    FOR UPDATE SKIP LOCKED)
                UPDATE jobs j SET
                    state = CASE WHEN j.cancel_requested_at IS NOT NULL
                                      OR j.attempts >= CASE j.kind
                                          WHEN 'transcribe' THEN %(max_transcribe)s
                                          ELSE %(max_default)s END
                                 THEN 'dead' ELSE 'pending' END,
                    finished_at = CASE WHEN j.cancel_requested_at IS NOT NULL
                                      OR j.attempts >= CASE j.kind
                                          WHEN 'transcribe' THEN %(max_transcribe)s
                                          ELSE %(max_default)s END
                                 THEN now() ELSE j.finished_at END,
                    run_after = CASE WHEN j.cancel_requested_at IS NOT NULL
                                      OR j.attempts >= CASE j.kind
                                          WHEN 'transcribe' THEN %(max_transcribe)s
                                          ELSE %(max_default)s END
                                 THEN j.run_after
                                 ELSE now() + make_interval(secs => LEAST(
                                          %(base_backoff)s * power(2, GREATEST(j.attempts, 1) - 1),
                                          %(max_backoff)s)
                                      * (1 + (random() * 2 - 1) * %(jitter)s))
                            END,
                    locked_by = NULL, locked_at = NULL, progress = NULL,
                    last_error = CASE WHEN j.cancel_requested_at IS NOT NULL
                                      THEN %(cancelled_error)s ELSE %(last_error)s END,
                    error_class = CASE WHEN j.cancel_requested_at IS NOT NULL
                                       THEN 'CANCELLED' END
                FROM stale
                WHERE j.id = stale.id AND j.state = 'running'
                  AND (j.heartbeat_at IS NULL
                       OR j.heartbeat_at < now() - (%(threshold)s * interval '1 second'))
                RETURNING j.id, stale.video_id, stale.kind, stale.attempts,
                          stale.locked_by AS lost_worker, j.state AS outcome,
                          j.run_after AS run_after, j.error_class AS error_class
                """,
                {
                    "threshold": threshold,
                    "max_transcribe": self._kind_max_attempts("transcribe"),
                    "max_default": self._kind_max_attempts("ingest"),
                    "base_backoff": _BASE_BACKOFF_SEC,
                    "max_backoff": _MAX_BACKOFF_SEC,
                    "jitter": _JITTER_FRACTION,
                    "last_error": _REAP_LAST_ERROR,
                    "cancelled_error": CANCELLED_LAST_ERROR,
                },
            )
            reaped = cur.fetchall()
        for row in reaped:
            if row["error_class"] == ErrorClass.CANCELLED.value:
                # A user's cancel request, not a lost worker: terminal, not a dead-letter (#237).
                log_job_cancelled(job_id=row["id"], video_id=row["video_id"], kind=row["kind"])
                continue
            extra: dict[str, Any] = {
                "job_id": row["id"],
                "video_id": row["video_id"],
                "kind": row["kind"],
                "locked_by": row["lost_worker"],
                "attempts": row["attempts"],
                "outcome": row["outcome"],
            }
            if row["outcome"] == "pending":
                extra["run_after"] = row["run_after"]
            _logger.warning("queue.job_reaped", extra=extra)
            if row["outcome"] == "dead":
                log_dead_letter(
                    job_id=row["id"],
                    kind=row["kind"],
                    error_class=None,
                    last_error=_REAP_LAST_ERROR,
                    video_id=row["video_id"],
                )
        return len(reaped)

    # -- resolve_stale_analyze -------------------------------------------------

    def resolve_stale_analyze(
        self,
        prompt_version: str,
        *,
        summarizer_name: str | None = None,
        summarizer_grace_sec: float = 86400,
        summarizer_max_per_run: int = 200,
    ) -> StaleAnalyzeResult:
        """Re-key or supersede pending ``analyze`` jobs left on another PROMPT_VERSION (#100).

        Only ``pending`` ``analyze`` jobs whose key is ``<version>:<summarizer>``
        with a version *different from* ``prompt_version`` are touched (not
        "older": versions have no order, and a rollback works the same way).
        Per video and target key, one job is re-keyed in place to
        ``<prompt_version>:<its own summarizer>``, keeping its id, priority,
        payload, attempts and run_after, unless the target already has a
        pending, running or dead job (dead work is never revived) or the video
        already has an analysis at ``prompt_version`` (whatever the model). The
        other matching jobs are marked ``dead`` with ``last_error`` "superseded:
        ..." and keep their old key for the ops view. A row being claimed right
        now is skipped (``SKIP LOCKED``) and handled on the next call. A
        pending ``analyze`` job whose key is malformed (fails
        ``^[^:]+:[^:]+$``) is dead-lettered with ``error_class`` ``BUG`` and
        counted in ``dead`` (#200). One statement. PostgresQueue only, not on the ``JobQueue`` Protocol.

        With ``summarizer_name`` set (#435) a second rule applies: a ``pending``
        ``analyze`` job with a well-formed key whose summarizer part differs
        from ``summarizer_name``, and whose ``run_after`` is at least
        ``summarizer_grace_sec`` old (database clock), is marked ``dead`` with
        ``error_class`` NULL and ``last_error`` "superseded: SUMMARIZER is now
        ...", whatever its version part. Its key, attempts, priority, payload
        and times are kept and nothing is deleted. It is never re-keyed onto
        another summarizer: the re-analysis sweep re-creates the work at the
        live key under its caps. At most ``summarizer_max_per_run`` rows per
        call, highest priority first then lowest id (``summarizer_limit_reached``
        on the result says more remain); the version and malformed-key rules
        are not limited by it. ``summarizer_name=None`` leaves the rule off.
        """
        if not prompt_version or ":" in prompt_version:
            raise ValueError(
                f"prompt_version must be non-empty and contain no ':', got {prompt_version!r}"
            )
        if summarizer_name is not None and (not summarizer_name or ":" in summarizer_name):
            raise ValueError(
                f"summarizer_name must be non-empty and contain no ':', got {summarizer_name!r}"
            )
        if summarizer_grace_sec < 0:
            raise ValueError(f"summarizer_grace_sec must be >= 0, got {summarizer_grace_sec!r}")
        if summarizer_max_per_run < 1:
            raise ValueError(
                f"summarizer_max_per_run must be >= 1, got {summarizer_max_per_run!r}"
            )
        with self._conn.transaction(), self._conn.cursor() as cur:
            cur.execute(
                _STALE_ANALYZE_SQL,
                {
                    "prompt_version": prompt_version,
                    "message": f"superseded: PROMPT_VERSION is now {prompt_version}",
                    "malformed_message": redact(MALFORMED_ANALYZE_ERROR),
                    "summarizer": summarizer_name,
                    "grace_sec": summarizer_grace_sec,
                    "max_per_run": summarizer_max_per_run,
                    "summarizer_message": f"superseded: SUMMARIZER is now {summarizer_name}",
                },
            )
            row = cur.fetchone()
        assert row is not None
        dead_ids = tuple(int(i) for i in row[2])
        jobs = tuple(
            SupersededSummarizerJob(
                job_id=int(item["id"]),
                video_id=str(item["video_id"]),
                dedupe_key=str(item["dedupe_key"]),
                priority=int(item["priority"]),
                age_sec=float(item["age_sec"]),
            )
            for item in row[3]
        )
        return StaleAnalyzeResult(
            rekeyed=int(row[0]),
            superseded=int(row[1]),
            dead=len(dead_ids),
            dead_ids=dead_ids,
            summarizer_superseded=len(jobs),
            summarizer_superseded_ids=tuple(j.job_id for j in jobs),
            summarizer_superseded_jobs=jobs,
            summarizer_limit_reached=bool(row[4]),
        )
