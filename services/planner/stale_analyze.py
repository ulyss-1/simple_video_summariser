"""Stale ``analyze`` jobs after a PROMPT_VERSION rollout (issue #100; architecture.md §11.6).

``resolve_stale_analyze_jobs`` is one pass, called by the planner loop (#38).
An analyzer claims only jobs whose ``dedupe_key`` is its own
``<PROMPT_VERSION>:<summarizer>``, so a pending ``analyze`` job left on another
version would otherwise wait forever. Each tick this re-keys such a job to the
current version, keeping its priority, or marks it superseded (see
``PostgresQueue.resolve_stale_analyze`` for the rules). The task runs before
``reanalysis_sweep`` so the sweep sees a re-keyed job as active and adds no
duplicate at the lower re-analysis priority.

A second rule (#435) marks a pending job keyed to another ``SUMMARIZER``, once
it has waited longer than the grace period, ``dead`` as superseded. It is never
re-keyed onto another summarizer: the sweep re-creates the work at the live key
under its caps. The line and one line per superseded job are logged.

A database error propagates unchanged: scheduling is #38's job.
"""

from __future__ import annotations

import logging

from common.config import Settings
from common.errors import ErrorClass, log_dead_letter
from common.queue import MALFORMED_ANALYZE_ERROR, PostgresQueue

_logger = logging.getLogger(__name__)


def resolve_stale_analyze_jobs(queue: PostgresQueue, settings: Settings) -> int:
    """Run one pass; return how many jobs it re-keyed, superseded or dead-lettered."""
    result = queue.resolve_stale_analyze(
        settings.PROMPT_VERSION, summarizer_name=settings.SUMMARIZER
    )
    _logger.info(
        "planner.stale_analyze_resolved",
        extra={
            "prompt_version": settings.PROMPT_VERSION,
            "rekeyed": result.rekeyed,
            "superseded": result.superseded,
            "dead": result.dead,
            "dead_ids": list(result.dead_ids),
            "summarizer": settings.SUMMARIZER,
            "summarizer_superseded": result.summarizer_superseded,
            "summarizer_superseded_ids": list(result.summarizer_superseded_ids),
            "summarizer_limit_reached": result.summarizer_limit_reached,
        },
    )
    for job in result.summarizer_superseded_jobs:
        _logger.info(
            "planner.stale_analyze.summarizer_superseded",
            extra={
                "job_id": job.job_id,
                "video_id": job.video_id,
                "dedupe_key": job.dedupe_key,
                "summarizer": settings.SUMMARIZER,
                "priority": job.priority,
                "age_sec": job.age_sec,
            },
        )
    # The dead-letter happens in one SQL statement, which cannot log: one line per id (#193).
    for job_id in result.dead_ids:
        log_dead_letter(
            job_id=job_id,
            kind="analyze",
            error_class=ErrorClass.BUG,
            last_error=MALFORMED_ANALYZE_ERROR,
        )
    return result.rekeyed + result.superseded + result.dead + result.summarizer_superseded
