"""Write routes (issues #39, #40; architecture.md 8.3; D13). Rate-limited as a group.

- ``POST /videos`` turns a pasted video URL or bare ID into a ``videos`` row
  and one ``ingest`` job at ``PRIORITY_INTERACTIVE``.
- ``POST /videos/batch`` submits up to ``MAX_BATCH_SUBMIT`` references, one outcome
  per item, each through ``submit_video`` at ``PRIORITY_NORMAL`` (#341).
- ``POST /channels`` starts forward-only monitoring from ``monitor_from = now()``.
- ``POST /channels/{channel_id}/backfill`` lists a registered channel's newest
  uploads and, unless it is a dry run, enqueues the unknown ones at
  ``PRIORITY_BACKFILL`` (#41; logic in ``services.api.backfill``).
- ``POST /channels/{channel_id}/backfill-requests`` only records a backfill of
  up to 5000 uploads; the planner runs it (#115).
- ``POST /channels/{channel_id}/backfill/cancel`` deletes one real backfill's
  still-pending ``ingest`` jobs (#116).
- ``POST /playlists/resolve`` lists a public playlist's first videos and marks the
  known ones; it writes nothing (#342; logic in ``services.api.playlists``).
- ``POST /channels/{channel_id}/catalog/discover``, ``.../catalog/process`` and
  ``.../catalog/{video_id}/metadata/retry`` store a channel's flat upload listing,
  queue selected videos from it, and requeue a failed metadata lookup (#242).

Input is untrusted. It is parsed by ``common.youtube_refs`` before anything
reaches the database, and a rejection returns a fixed message that never
echoes the submitted text. Both routes are idempotent: repeating a submission
never creates a second job or row, and never moves ``monitor_from``.
Route bodies hold no SQL; they call ``common.repo`` and ``PostgresQueue``.
"""

from __future__ import annotations

import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Any, Literal, cast

import psycopg
import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg.pq import TransactionStatus
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator
from starlette.convertors import Convertor, register_url_convertor

from common.backfill import ConnectionProvider
from common.channel_catalog import (
    MAX_SELECTED,
    discover_catalog,
    process_catalog_selection,
)
from common.config import get_settings
from common.errors import (
    PermanentSourceError,
    RateLimitedError,
    ToolFailureError,
    TransientNetworkError,
)
from common.models import CatalogSource, PlaylistSource, VideoMeta
from common.queue import (
    PRIORITY_INTERACTIVE,
    PRIORITY_NORMAL,
    JobQueue,
    PostgresQueue,
    analyze_dedupe_key,
)
from common.repo.backfill_requests import create_request
from common.repo.channel_catalog import get_enrichment_state, retry_enrichment
from common.repo.channels import (
    channel_exists,
    fill_channel_handle,
    fill_channel_title,
    register_channel,
    rename_channel,
)
from common.repo.deleted_videos import VideoNotFound, delete_video, delete_videos
from common.repo.jobs import (
    active_job,
    cancel_video,
    cancelled_restart_job,
    has_active_job,
    latest_job,
)
from common.repo.media import UnsafeMediaPath, resolve_media_path
from common.repo.transcripts import get_best_transcript
from common.repo.videos import get_video_meta, insert_submitted_video, video_exists
from common.youtube_refs import (
    MAX_REF_CHARS,
    NameRef,
    is_channel_id,
    is_video_id,
    parse_channel_input,
    parse_playlist_ref,
    parse_video_ref,
)
from services.api.backfill import (
    MAX_BACKFILL_LIMIT,
    MAX_BACKFILL_REQUEST_LIMIT,
    BackfillResult,
    CancelResult,
    ChannelNotRegistered,
    SubtitleProbe,
    backfill,
    cancel_backfill,
    delete_channel,
    unfollow_channel,
)
from services.api.deps import (
    ChannelResolver,
    DatabaseUnavailable,
    get_catalog,
    get_channel_resolver,
    get_conn,
    get_conn_provider,
    get_playlist_source,
    rate_limit,
)
from services.api.playlists import resolve_playlist
from services.api.schemas import (
    CatalogLimit,
    CatalogPageOut,
    ChannelDetailOut,
    catalog_page_out,
    channel_detail_out,
)

_log = structlog.get_logger(__name__)


class _UntrustedSegment(Convertor[str]):
    """Matches anything, newlines and decoded ``/`` included.

    The default ``str`` converter stops at ``/`` and ``path`` stops at a
    newline, so a malformed ID would get a bare 404 instead of the route's
    own 422. The route validates the value itself. Only routes that name
    ``:untrusted`` use it; any other ``/channels/.../backfill``-suffixed route
    added later would be shadowed by this one.
    """

    regex = "(?s:.+?)"

    def convert(self, value: str) -> str:
        return value

    def to_string(self, value: str) -> str:
        return value


register_url_convertor("untrusted", _UntrustedSegment())

router = APIRouter(dependencies=[Depends(rate_limit)])

_BACKFILL_ID_RE = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)
BAD_VIDEO_REF = "url must be a YouTube video ID or video URL"
if TYPE_CHECKING:
    from adapters.youtube.channel_resolver import ResolvedChannel

BAD_CHANNEL_REF = (
    "url must be a YouTube channel ID, youtube.com/channel/ URL, @handle, /c/ or /user/ URL"
)
CHANNEL_NOT_FOUND = "channel not found"
CHANNEL_LOOKUP_UNAVAILABLE = "channel lookup is unavailable; try again later"
CHANNEL_LOOKUP_BROKEN = "channel lookup failed"
MAX_CHANNEL_NAME_CHARS = 100  # PATCH /channels/{id} cap (#449); read at request time
BAD_CHANNEL_NAME_CHARS = "custom_title must not contain control characters"
CHANNEL_NAME_TOO_LONG = "custom_title must hold at most {limit} characters"
BAD_BACKFILL_CHANNEL = "channel_id must be a canonical YouTube channel ID (UC + 22 characters)"
CHANNEL_NOT_REGISTERED = "channel is not registered; register it with POST /channels first"
BACKFILL_REQUEST_ACTIVE = "a backfill request is already pending or running for this channel"
LISTING_UNAVAILABLE = "YouTube listing unavailable, try again later"
LISTING_FAILED = "YouTube listing failed"
VIDEO_NOT_FOUND = "video not found"
CANCELLATION_IN_PROGRESS = "cancellation in progress"
NO_TRANSCRIPT = "no transcript yet"
ANALYSIS_RUNNING = "an analysis is already running for this video"
JOB_ACTIVE = "the video already has a pending or running job"
WHISPER_NOT_NEEDED = "the best transcript is already manual captions or Whisper"
REANALYSIS_CONTENDED = "the analysis job kept changing, try again"
MAX_BATCH_SUBMIT = 200  # POST /videos/batch cap (#341); read at request time like the next one
MAX_BULK_DELETE = 200  # read at request time, so a test can lower it
BAD_BULK_DELETE_IDS = "video_ids must be unique canonical YouTube video IDs (11 characters)"
BATCH_SUBMIT_TOO_MANY = "urls must hold at most {limit} items"
BULK_DELETE_TOO_MANY = "video_ids must hold at most {limit} IDs"
BAD_REANALYZE_VIDEO = "video id must be 11 characters of A-Z, a-z, 0-9, '_' or '-'"


class SubmitRef(BaseModel):
    model_config = ConfigDict(strict=True)

    url: str


class BackfillRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    limit: int = Field(ge=1, le=MAX_BACKFILL_LIMIT)
    dry_run: bool = True


class BackfillRequestBody(BaseModel):
    """Same strictness as ``BackfillRequest``, with the larger cap (#115)."""

    model_config = ConfigDict(strict=True, extra="forbid")

    limit: int = Field(ge=1, le=MAX_BACKFILL_REQUEST_LIMIT)
    dry_run: bool = True


class BackfillRequestCreated(BaseModel):
    request_id: int
    channel_id: str
    limit: int
    dry_run: bool
    state: Literal["pending"]


class BackfillLlmEstimate(BaseModel):
    summarizer: str
    model: str
    chars_per_audio_sec: float | None
    chars_samples: int
    cost_per_char: float | None
    cost_samples: int
    est_input_tokens: int | None
    cost_usd: float | None
    basis: str


class BackfillEstimate(BaseModel):
    audio_sec: int
    unknown_duration: int
    rtf: float | None
    rtf_samples: int
    transcription_sec: int | None
    assumes: str
    probed: int
    manual_subtitles: int
    auto_subtitles: int
    needs_transcription: int
    unchecked: int
    probe_failed: int
    deadline_reached: bool
    transcribe_audio_sec: int
    llm: BackfillLlmEstimate


class BackfillVideo(BaseModel):
    video_id: str
    duration_sec: int | None
    subtitles: str
    transcription_sec: int | None
    est_input_tokens: int | None
    llm_cost_usd: float | None


class BackfillResponse(BaseModel):
    channel_id: str
    dry_run: bool
    limit: int
    listed: int
    total_count: int | None
    already_known: int
    new_videos: int
    enqueued: int
    video_ids: list[str]
    videos: list[BackfillVideo]
    estimate: BackfillEstimate
    backfill_id: str | None


class CancelBackfillRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    backfill_id: str

    @field_validator("backfill_id")
    @classmethod
    def _canonical_uuid(cls, value: str) -> str:
        # A lowercase canonical UUID (what ``backfill`` generates), nothing else.
        # ``fullmatch`` so a trailing newline cannot slip through ``$``.
        if _BACKFILL_ID_RE.fullmatch(value) is None:
            raise ValueError("backfill_id must be a lowercase canonical UUID")
        return value


class CancelBackfillResponse(BaseModel):
    channel_id: str
    backfill_id: str
    cancelled: int
    videos_removed: int
    videos_kept: int
    video_ids: list[str]


class VideoSubmission(BaseModel):
    video_id: str
    job_id: int
    state: str
    created: bool
    restarted: bool


class ChannelRegistration(BaseModel):
    channel_id: str
    active: bool
    monitor_from: datetime
    added_at: datetime
    created: bool
    resolved_from: str | None = None


@dataclass(frozen=True, slots=True)
class SubmitResult:
    video_id: str
    job_id: int
    state: str
    created: bool
    restarted: bool = False


def _require_idle(conn: psycopg.Connection[Any]) -> None:
    """The write must be the outermost transaction, or it would only be a savepoint.

    ``get_conn`` closes without committing, so a savepoint inside a
    transaction some earlier statement opened would be silently lost.
    """
    if conn.info.transaction_status != TransactionStatus.IDLE:
        raise RuntimeError("write route expects a connection with no open transaction")


class CancellationInProgress(Exception):
    """A deleted video still has a running job winding down (#303): resubmit later."""


def submit_video(
    conn: psycopg.Connection[Any],
    video_id: str,
    *,
    queue: PostgresQueue,
    priority: int = PRIORITY_INTERACTIVE,
) -> SubmitResult:
    """Record ``video_id`` and give it one ``ingest`` job, unless it already has one.

    In one transaction: a bare ``adhoc`` row (an existing row is kept as it
    is), then the latest ``ingest`` job is returned if there is one, whatever
    its state; a finished or failed job is not resubmitted (retry is #44).
    The one exception is a cancelled video (#304): when the newest job of any
    kind is ``dead`` / ``CANCELLED`` and the video has no active job, no
    analysis and is not ``unavailable``, that job is revived in place with
    ``PostgresQueue.retry_dead`` (same id, kind and key, no new row) and the
    result has ``restarted=True``; a ``superseded`` refusal falls through to
    the answer below. This is why ``queue`` is a ``PostgresQueue``: ``retry_dead``
    is not on the ``JobQueue`` port. Then every
    ``pending`` job of the video below ``PRIORITY_INTERACTIVE`` is raised to
    it (#103), whatever its kind; running ``ingest`` and ``transcribe`` jobs
    are also raised so their successors inherit it (#155). Otherwise one job
    is enqueued at ``PRIORITY_INTERACTIVE``. A concurrent submission that loses the enqueue
    race returns the winner's job.

    A deleted video (#303) is resubmitted under the lock order jobs by id, then the
    ``videos`` row: a ``running`` job still carrying a cancel request makes the call
    raise ``CancellationInProgress`` before anything is written (its ``ingest`` key
    would otherwise absorb the new submission while the old job dies); otherwise the
    job rows left over from the deleted video go with its tombstone, so the "latest
    ingest" lookup below cannot find a ``CANCELLED`` row.
    """
    with conn.transaction():
        conn.execute(
            "SELECT id FROM jobs WHERE video_id = %s ORDER BY id FOR UPDATE", (video_id,)
        ).fetchall()
        # Serializes with delete_video, which holds this row from its job locks to its commit.
        conn.execute("SELECT 1 FROM videos WHERE video_id = %s FOR UPDATE", (video_id,)).fetchall()
        tombstoned = conn.execute(
            "SELECT 1 FROM deleted_videos WHERE video_id = %s", (video_id,)
        ).fetchone()
        if tombstoned is not None:
            winding_down = conn.execute(
                "SELECT 1 FROM jobs WHERE video_id = %s AND state = 'running'"
                " AND cancel_requested_at IS NOT NULL LIMIT 1",
                (video_id,),
            ).fetchone()
            if winding_down is not None:
                raise CancellationInProgress(video_id)
            conn.execute("DELETE FROM jobs WHERE video_id = %s AND state <> 'running'", (video_id,))
        insert_submitted_video(conn, video_id)
        cancelled = cancelled_restart_job(conn, video_id)
        if cancelled is not None:
            revived = queue.retry_dead(cancelled)
            if revived.status == "retried":
                queue.raise_priority(video_id, priority)
                return SubmitResult(video_id, cancelled, "pending", created=False, restarted=True)
        existing = latest_job(conn, video_id, "ingest")
        if existing is None:
            job_id = queue.enqueue("ingest", video_id, priority=priority)
            if job_id is not None:
                return SubmitResult(video_id, job_id, "pending", created=True)
            existing = latest_job(conn, video_id, "ingest")
        if existing is None:
            raise RuntimeError("enqueue conflicted but no ingest job is visible")
        queue.raise_priority(video_id, priority)
        job_id, state = existing
        return SubmitResult(video_id, job_id, state, created=False)


def _require_json_content_type(request: Request) -> None:
    """Refuse a non-JSON body (415) so a cross-site form post cannot trigger a cancel.

    Same rule as ``routes_ops``' check (#44), which is private to that module.
    """
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Content-Type must be application/json"
        )


@router.post(
    "/videos",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(_require_json_content_type)],
    responses={
        200: {"model": VideoSubmission, "description": "Already submitted (not restarted)"},
        409: {
            "description": "The video was deleted and its running job is still being cancelled"
        },
    },
)
def post_videos(
    body: SubmitRef,
    response: Response,
    conn: Annotated[psycopg.Connection[Any], Depends(get_conn)],
) -> VideoSubmission:
    try:
        video_id = parse_video_ref(body.url)
    except ValueError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, BAD_VIDEO_REF
        ) from None
    _require_idle(conn)
    try:
        result = submit_video(conn, video_id, queue=PostgresQueue(conn))
    except CancellationInProgress:
        raise HTTPException(status.HTTP_409_CONFLICT, CANCELLATION_IN_PROGRESS) from None
    if not result.created and not result.restarted:
        response.status_code = status.HTTP_200_OK
    return VideoSubmission(
        video_id=result.video_id,
        job_id=result.job_id,
        state=result.state,
        created=result.created,
        restarted=result.restarted,
    )


class BatchSubmitRequest(BaseModel):
    """``{"urls": [...]}``; the count cap is checked in the route, so a test can lower it."""

    model_config = ConfigDict(strict=True, extra="forbid")

    urls: list[Annotated[str, StringConstraints(max_length=MAX_REF_CHARS)]] = Field(min_length=1)


BatchOutcome = Literal[
    "queued",
    "restarted",
    "already_submitted",
    "duplicate",
    "invalid",
    "cancellation_in_progress",
    "failed",
]


class BatchSubmitItem(BaseModel):
    """One outcome; fields that do not apply to it are left out of the JSON."""

    index: int
    outcome: BatchOutcome
    video_id: str | None = None
    job_id: int | None = None
    state: str | None = None
    first_index: int | None = None
    reason: Literal["not_a_video_ref"] | None = None


class BatchSubmitCounts(BaseModel):
    queued: int = 0
    restarted: int = 0
    already_submitted: int = 0
    duplicate: int = 0
    invalid: int = 0
    cancellation_in_progress: int = 0
    failed: int = 0


class BatchSubmitResponse(BaseModel):
    results: list[BatchSubmitItem]
    counts: BatchSubmitCounts


@router.post(
    "/videos/batch",
    response_model=BatchSubmitResponse,
    response_model_exclude_none=True,
    dependencies=[Depends(_require_json_content_type)],
    responses={
        415: {"description": "The body is not JSON"},
        422: {"description": "Empty, too long or malformed urls"},
    },
)
def post_videos_batch(
    body: BatchSubmitRequest,
    conn: Annotated[psycopg.Connection[Any], Depends(get_conn)],
) -> BatchSubmitResponse:
    """Submit several videos, one outcome per item in request order (#341).

    Each valid reference goes through ``submit_video`` in its own transaction (a
    batch-wide one would hold many videos' locks and could deadlock with a bulk or
    channel delete), at ``PRIORITY_NORMAL``: a list of dozens must not outrank every
    RSS upload (architecture 4, D9b). A string that is not a video reference is the
    item outcome ``invalid`` and is never echoed; a repeated video is submitted once.
    A database error on one item makes it ``failed`` and the rest carry on.
    """
    if len(body.urls) > MAX_BATCH_SUBMIT:
        raise RequestValidationError(
            [
                {
                    "loc": ("body", "urls"),
                    "msg": BATCH_SUBMIT_TOO_MANY.format(limit=MAX_BATCH_SUBMIT),
                    "type": "value_error",
                }
            ]
        )
    _require_idle(conn)
    results: list[BatchSubmitItem] = []
    first_seen: dict[str, int] = {}
    for index, raw in enumerate(body.urls):
        try:
            video_id = parse_video_ref(raw)
        except ValueError:
            results.append(
                BatchSubmitItem(index=index, outcome="invalid", reason="not_a_video_ref")
            )
            continue
        if video_id in first_seen:
            results.append(
                BatchSubmitItem(
                    index=index,
                    outcome="duplicate",
                    video_id=video_id,
                    first_index=first_seen[video_id],
                )
            )
            continue
        first_seen[video_id] = index
        try:
            result = submit_video(conn, video_id, queue=PostgresQueue(conn), priority=PRIORITY_NORMAL)
        except CancellationInProgress:
            results.append(
                BatchSubmitItem(index=index, outcome="cancellation_in_progress", video_id=video_id)
            )
            continue
        except psycopg.Error as exc:
            _log.warning(
                "videos.batch.item_failed",
                index=index,
                video_id=video_id,
                error_class=type(exc).__name__,
            )
            results.append(BatchSubmitItem(index=index, outcome="failed", video_id=video_id))
            continue
        outcome: BatchOutcome = (
            "queued" if result.created else "restarted" if result.restarted else "already_submitted"
        )
        results.append(
            BatchSubmitItem(
                index=index,
                outcome=outcome,
                video_id=video_id,
                job_id=result.job_id,
                state=None if result.created or result.restarted else result.state,
            )
        )
    counts = BatchSubmitCounts()
    for item in results:
        setattr(counts, item.outcome, getattr(counts, item.outcome) + 1)
    return BatchSubmitResponse(results=results, counts=counts)


@dataclass(frozen=True, slots=True)
class Reanalysis:
    """The one active forced ``analyze`` job the request resolved to (#101)."""

    job_id: int
    state: str
    created: bool


class ReanalysisConflict(Exception):
    """An unforced ``analyze`` job is ``running`` at the key: 409 (#101).

    A running job cannot be changed safely, and it may skip as "already analyzed".
    """

    def __init__(self, job_id: int) -> None:
        super().__init__(job_id)
        self.job_id = job_id


class ReanalysisContended(Exception):
    """The active job at the key changed under every attempt: 409, retry (#101)."""


#: Re-reads after losing a race. Each loss means another connection changed the
#: job in between; a handful of consecutive losses is not a realistic race.
_REANALYSIS_ATTEMPTS = 5


def request_reanalysis(
    conn: psycopg.Connection[Any],
    video_id: str,
    *,
    queue: JobQueue,
    dedupe_key: str,
    after_lookup: Callable[[], None] | None = None,
) -> Reanalysis:
    """Make exactly one active, forced, interactive ``analyze`` job at ``dedupe_key`` (#101).

    One key is shared with the sweep and the post-transcribe analyze (#33's
    guard dead-letters any other), so an active job there is reused:

    - none: a new ``{"force": true}`` job at ``PRIORITY_INTERACTIVE`` (created);
    - ``pending`` and forced: as it is;
    - ``pending`` and not forced: upgraded in place by ``force_pending``;
    - ``running`` and forced: as it is;
    - ``running`` and not forced: ``ReanalysisConflict``.

    A lost race (the upgrade matched no row because the job was claimed or
    finished, or the enqueue conflicted with a job that is gone again) re-reads
    and applies the rules once more. ``after_lookup`` is a test seam, called
    between the lookup of a ``pending`` unforced job and its upgrade. The
    caller owns the transaction (the route wraps this in ``conn.transaction()``).
    """
    for _ in range(_REANALYSIS_ATTEMPTS):
        found = active_job(conn, video_id, "analyze", dedupe_key)
        if found is None:
            job_id = queue.enqueue(
                "analyze",
                video_id,
                dedupe_key=dedupe_key,
                payload={"force": True},
                priority=PRIORITY_INTERACTIVE,
            )
            if job_id is not None:
                return Reanalysis(job_id, "pending", created=True)
            continue
        if found.forced:
            return Reanalysis(found.id, found.state, created=False)
        if found.state == "running":
            raise ReanalysisConflict(found.id)
        if after_lookup is not None:
            after_lookup()
        if queue.force_pending(found.id, PRIORITY_INTERACTIVE):
            return Reanalysis(found.id, "pending", created=False)
    raise ReanalysisContended


@router.post(
    "/videos/{video_id:untrusted}/reanalyze",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=VideoSubmission,
    responses={
        200: {"model": VideoSubmission, "description": "An active forced job was reused"},
        404: {"description": "No such video"},
        409: {"description": "No transcript yet, or an analysis is already running"},
        422: {"description": "Malformed video ID"},
    },
)
def post_video_reanalyze(
    video_id: Annotated[str, Depends(_reanalyze_video_id)],
    response: Response,
    conn: Annotated[psycopg.Connection[Any], Depends(get_conn)],
) -> VideoSubmission | JSONResponse:
    """Force a fresh analysis of a stored transcript at the current version (#101).

    Only enqueues: the analyzer (#33) does the work. The request has no body
    and nothing in it changes the payload, priority or key.
    """
    settings = get_settings()
    dedupe_key = analyze_dedupe_key(settings.PROMPT_VERSION, settings.SUMMARIZER)
    _require_idle(conn)
    with conn.transaction():
        if not video_exists(conn, video_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, VIDEO_NOT_FOUND)
        if get_best_transcript(conn, video_id) is None:
            raise HTTPException(status.HTTP_409_CONFLICT, NO_TRANSCRIPT)
        try:
            result = request_reanalysis(
                conn, video_id, queue=PostgresQueue(conn), dedupe_key=dedupe_key
            )
        except ReanalysisConflict as conflict:
            return JSONResponse(
                {"detail": ANALYSIS_RUNNING, "job_id": conflict.job_id},
                status_code=status.HTTP_409_CONFLICT,
            )
        except ReanalysisContended:
            raise HTTPException(status.HTTP_409_CONFLICT, REANALYSIS_CONTENDED) from None
    if not result.created:
        response.status_code = status.HTTP_200_OK
    return VideoSubmission(
        video_id=video_id,
        job_id=result.job_id,
        state=result.state,
        created=result.created,
        restarted=False,
    )


@router.post(
    "/videos/{video_id:untrusted}/retranscribe",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=VideoSubmission,
    responses={
        404: {"description": "No such video"},
        409: {
            "description": (
                "No transcript yet, the best transcript is already manual captions or Whisper "
                "(manual outranks Whisper, so it is refused), or the video has an active job"
            )
        },
        422: {"description": "Malformed video ID"},
    },
)
def post_video_retranscribe(
    video_id: Annotated[str, Depends(_reanalyze_video_id)],
    conn: Annotated[psycopg.Connection[Any], Depends(get_conn)],
) -> VideoSubmission:
    """Transcribe a video that has auto-generated captions with Whisper, on demand (#415).

    Only enqueues one ``transcribe`` job carrying ``{"force_whisper": true}``: the worker
    runs Whisper whatever ``PREFER_WHISPER`` and the captions say, saves a ``whisper``
    transcript next to the caption one (nothing is deleted) and enqueues ``analyze``.
    ``transcript_rank()`` makes Whisper beat ``youtube_auto`` but not ``youtube_manual``,
    so a video whose best transcript is manual (or already Whisper) is refused with 409.
    """
    _require_idle(conn)
    with conn.transaction():
        if not video_exists(conn, video_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, VIDEO_NOT_FOUND)
        best = get_best_transcript(conn, video_id)
        if best is None:
            raise HTTPException(status.HTTP_409_CONFLICT, NO_TRANSCRIPT)
        if best.source != "youtube_auto":
            raise HTTPException(status.HTTP_409_CONFLICT, WHISPER_NOT_NEEDED)
        if has_active_job(conn, video_id):
            raise HTTPException(status.HTTP_409_CONFLICT, JOB_ACTIVE)
        payload: dict[str, Any] = {"force_whisper": True}
        if best.language:
            payload["language"] = best.language
        meta = get_video_meta(conn, video_id)
        if meta is not None and meta.duration_sec:
            payload["duration_sec"] = meta.duration_sec
        job_id = PostgresQueue(conn).enqueue(
            "transcribe", video_id, payload=payload, priority=PRIORITY_INTERACTIVE
        )
        if job_id is None:  # an active transcribe appeared between the check and the insert
            raise HTTPException(status.HTTP_409_CONFLICT, JOB_ACTIVE)
    return VideoSubmission(
        video_id=video_id, job_id=job_id, state="pending", created=True, restarted=False
    )


@router.post(
    "/channels",
    status_code=status.HTTP_201_CREATED,
    response_model_exclude_none=True,
    dependencies=[Depends(_require_json_content_type)],
    responses={
        200: {"model": ChannelRegistration, "description": "Already registered"}
    },
)
def post_channels(
    body: SubmitRef,
    response: Response,
    provider: Annotated[ConnectionProvider, Depends(get_conn_provider)],
    resolve: Annotated[ChannelResolver, Depends(get_channel_resolver)],
) -> ChannelRegistration:
    # The yt-dlp resolve can take ~20 s and touches no database, so it runs
    # with nothing checked out; the pool is borrowed only for the write (#219).
    try:
        ref = parse_channel_input(body.url)
    except ValueError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, BAD_CHANNEL_REF
        ) from None
    resolved_title: str | None = None
    resolved_handle: str | None = None
    if isinstance(ref, NameRef):
        resolved = _resolve_channel_name(resolve, ref)
        channel_id = resolved.channel_id
        resolved_title = resolved.title
        resolved_handle = resolved.handle
    else:
        channel_id = ref
    with provider() as conn:
        _require_idle(conn)
        with conn.transaction():
            registered = register_channel(conn, channel_id)
            if isinstance(ref, NameRef):
                fill_channel_title(conn, channel_id, resolved_title)
                fill_channel_handle(conn, channel_id, resolved_handle)  # #468
    if not registered.created:
        response.status_code = status.HTTP_200_OK
    channel = registered.channel
    return ChannelRegistration(
        channel_id=channel.channel_id,
        active=channel.active,
        monitor_from=channel.monitor_from,
        added_at=channel.added_at,
        created=registered.created,
        resolved_from=ref.kind if isinstance(ref, NameRef) else None,
    )


def _resolve_channel_name(resolve: ChannelResolver, ref: NameRef) -> ResolvedChannel:
    """Map a resolver failure to a fixed response; no input or yt-dlp text leaves here."""
    try:
        return resolve(ref.kind, ref.name)
    except PermanentSourceError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, CHANNEL_NOT_FOUND) from None
    except (TransientNetworkError, RateLimitedError):
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, CHANNEL_LOOKUP_UNAVAILABLE
        ) from None
    except ToolFailureError:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, CHANNEL_LOOKUP_BROKEN
        ) from None


@router.delete(
    "/videos/{video_id:untrusted}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        404: {"description": "No such video"},
        422: {"description": "Malformed video ID"},
    },
)
def delete_stored_video(
    video_id: Annotated[str, Depends(_reanalyze_video_id)],
    conn: Annotated[psycopg.Connection[Any], Depends(get_conn)],
) -> Response:
    _require_idle(conn)
    try:
        deleted = delete_video(conn, video_id)
    except VideoNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, VIDEO_NOT_FOUND) from None
    except psycopg.OperationalError as exc:
        raise DatabaseUnavailable from exc
    audio_dir = get_settings().AUDIO_DIR
    for rel_path in deleted.media_paths:
        try:
            resolve_media_path(audio_dir, rel_path).unlink(missing_ok=True)
        except (OSError, UnsafeMediaPath) as exc:
            _log.warning(
                "video.delete.unlink_failed",
                video_id=video_id,
                error_class=type(exc).__name__,
            )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class BulkDeleteRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    video_ids: list[str] = Field(min_length=1)

    @field_validator("video_ids")
    @classmethod
    def _unique_valid_ids(cls, values: list[str]) -> list[str]:
        if len(set(values)) != len(values) or not all(is_video_id(v) for v in values):
            raise ValueError(BAD_BULK_DELETE_IDS)
        return values


class BulkDeleteItem(BaseModel):
    video_id: str
    outcome: Literal["deleted", "not_found"]


class BulkDeleteCounts(BaseModel):
    deleted: int
    not_found: int


class BulkDeleteResponse(BaseModel):
    results: list[BulkDeleteItem]
    counts: BulkDeleteCounts


@router.post(
    "/videos/delete",
    response_model=BulkDeleteResponse,
    dependencies=[Depends(_require_json_content_type)],
    responses={
        415: {"description": "The body is not JSON"},
        422: {"description": "Empty, too long, duplicated or malformed video_ids"},
    },
)
def post_videos_delete(
    body: BulkDeleteRequest,
    conn: Annotated[psycopg.Connection[Any], Depends(get_conn)],
) -> BulkDeleteResponse:
    """Delete several videos in one transaction, all or nothing (#238).

    Each video gets exactly what ``DELETE /videos/{id}`` does (#303). Outcomes come
    back in request order: ``deleted``, or ``not_found`` for an unknown or already
    deleted video (no tombstone is written for an unknown one).
    """
    if len(body.video_ids) > MAX_BULK_DELETE:
        raise RequestValidationError(
            [
                {
                    "loc": ("body", "video_ids"),
                    "msg": BULK_DELETE_TOO_MANY.format(limit=MAX_BULK_DELETE),
                    "type": "value_error",
                }
            ]
        )
    _require_idle(conn)
    try:
        result = delete_videos(conn, body.video_ids)
    except psycopg.OperationalError as exc:
        raise DatabaseUnavailable from exc
    audio_dir = get_settings().AUDIO_DIR
    for video_id, rel_path in result.media:
        try:
            resolve_media_path(audio_dir, rel_path).unlink(missing_ok=True)
        except (OSError, UnsafeMediaPath) as exc:
            _log.warning(
                "video.delete.unlink_failed",
                video_id=video_id,
                error_class=type(exc).__name__,
            )
    deleted = set(result.deleted)
    return BulkDeleteResponse(
        results=[
            BulkDeleteItem(video_id=v, outcome="deleted" if v in deleted else "not_found")
            for v in body.video_ids
        ],
        counts=BulkDeleteCounts(deleted=len(result.deleted), not_found=len(result.not_found)),
    )


class CancelVideoRequest(BaseModel):
    """The body of ``POST /videos/{id}/cancel`` is ``{}``; anything else is a 422."""

    model_config = ConfigDict(strict=True, extra="forbid")


class VideoCancelJob(BaseModel):
    job_id: int
    kind: str
    outcome: Literal["cancelled", "cancel_requested"]


class VideoCancelResponse(BaseModel):
    video_id: str
    jobs: list[VideoCancelJob]


@router.post(
    "/videos/{video_id:untrusted}/cancel",
    response_model=VideoCancelResponse,
    dependencies=[Depends(_require_json_content_type)],
    responses={
        202: {
            "model": VideoCancelResponse,
            "description": "At least one running job was asked to stop",
        },
        404: {"description": "No such video"},
        415: {"description": "The body is not JSON"},
        422: {"description": "Malformed video ID"},
    },
)
def post_video_cancel(
    video_id: Annotated[str, Depends(_reanalyze_video_id)],
    body: CancelVideoRequest,
    response: Response,
    conn: Annotated[psycopg.Connection[Any], Depends(get_conn)],
) -> VideoCancelResponse:
    """Stop all processing of one video (#237).

    Pending jobs end at once as ``CANCELLED``. A running job is asked to stop and
    ends at its next checkpoint (``cancel_requested``, status 202). Repeating the
    request is safe. Nothing is deleted (``DELETE /videos/{id}`` works with a running
    job too, #303; a cancel after it is 404). Resume a cancelled video with
    ``POST /videos`` (#304) or a cancelled job with ``POST /ops/jobs/{id}/retry``.
    """
    _require_idle(conn)
    try:
        entries = cancel_video(conn, video_id)
    except VideoNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, VIDEO_NOT_FOUND) from None
    except psycopg.OperationalError as exc:
        raise DatabaseUnavailable from exc
    jobs = [VideoCancelJob(job_id=e.job_id, kind=e.kind, outcome=e.outcome) for e in entries]
    if any(job.outcome == "cancel_requested" for job in jobs):
        response.status_code = status.HTTP_202_ACCEPTED
    return VideoCancelResponse(video_id=video_id, jobs=jobs)


def _reanalyze_video_id(request: Request, video_id: str) -> str:
    """Validate the path before ``get_conn`` resolves.

    The id must also appear verbatim as a raw path segment: a valid id never
    contains ``%``, so a percent-encoded one that decodes into validity is
    rejected. The message is fixed; the submitted value is never echoed.
    """
    raw_path = request.scope.get("raw_path")
    raw_ok = not isinstance(raw_path, bytes) or video_id.encode() in raw_path.split(b"/")
    if not raw_ok or not is_video_id(video_id):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, BAD_REANALYZE_VIDEO)
    return video_id


def _backfill_channel_id(channel_id: str) -> str:
    """Validate the path before ``get_conn`` or ``get_catalog`` resolve."""
    if not is_channel_id(channel_id):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, BAD_BACKFILL_CHANNEL)
    return channel_id


def _delete_channel_id(request: Request, channel_id: str) -> str:
    """Like ``_backfill_channel_id``, for a route whose path ends with the ID (#339).

    The ``untrusted`` convertor's ``$`` also matches before a trailing newline, and a
    delete is destructive, so the ID must also appear verbatim as a raw path segment:
    a percent-encoded one (``%0A`` or an encoded valid ID) is a 422, nothing echoed.
    """
    raw_path = request.scope.get("raw_path")
    raw_ok = not isinstance(raw_path, bytes) or channel_id.encode() in raw_path.split(b"/")
    if not raw_ok:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, BAD_BACKFILL_CHANNEL)
    return _backfill_channel_id(channel_id)


def get_subtitle_probe() -> SubtitleProbe:
    """The dry run's subtitle probe (#117), built per request.

    The adapters are imported here, not at module level, so importing the app
    loads no ``adapters.*`` or yt-dlp module. Tests override this dependency.
    Lives here rather than in ``deps`` next to ``get_catalog`` because that
    module was owned by another change when this was written.
    """
    from adapters.youtube.metadata import YouTubeMetadata
    from adapters.youtube.subtitles import YouTubeSubtitles

    cookie_file = get_settings().YTDLP_COOKIE_FILE
    available = YouTubeSubtitles().available
    auto_allowed = get_settings().AUTO_CAPTION_FALLBACK

    def has_captions(meta: VideoMeta) -> str | None:
        found = available(meta)
        if found.manual is not None:
            return "manual"
        return "auto" if found.auto is not None and auto_allowed else None

    return SubtitleProbe(
        metadata_factory=lambda timeout: YouTubeMetadata(timeout=timeout, cookie_file=cookie_file),
        has_captions=has_captions,
    )


@router.post(
    "/channels/{channel_id:untrusted}/backfill",
    status_code=status.HTTP_202_ACCEPTED,
    responses={200: {"model": BackfillResponse, "description": "Dry run, or nothing new"}},
)
def post_channel_backfill(
    channel_id: Annotated[str, Depends(_backfill_channel_id)],
    body: BackfillRequest,
    response: Response,
    provider: Annotated[ConnectionProvider, Depends(get_conn_provider)],
    catalog: Annotated[CatalogSource, Depends(get_catalog)],
    probe: Annotated[SubtitleProbe, Depends(get_subtitle_probe)],
) -> BackfillResponse:
    """Backfill a registered channel's newest ``limit`` uploads (#41, D9b).

    This is the one API route that runs a subprocess: the catalog is a
    yt-dlp flat listing, bounded by ``deps.BACKFILL_LIST_TIMEOUT_SEC`` and
    ``MAX_BACKFILL_LIMIT``. It departs from "the API performs no processing"
    because architecture.md 8.3 wants a synchronous dry-run answer, and a
    flat listing is network-bound, not CPU work (owner decision; moving it
    to a worker is #115). A dry run (the default) writes nothing; a real run
    answers 202 when it enqueued at least one job, else 200.

    A dry run also checks each new video's subtitles, newest first, within a
    100 s budget (#117); the rest are reported as ``unchecked``. It writes
    nothing.

    The pooled connection is borrowed per short DB phase and returned across
    the listing and the probes (#204), so a slow dry run cannot exhaust the
    pool.
    """
    settings = get_settings()
    started = time.perf_counter()
    try:
        result = backfill(
            provider,
            PostgresQueue,
            catalog,
            channel_id,
            limit=body.limit,
            dry_run=body.dry_run,
            probe=probe,
            prefer_whisper=settings.PREFER_WHISPER,
            summarizer=settings.SUMMARIZER,
            model=(
                settings.ANTHROPIC_MODEL
                if settings.SUMMARIZER == "anthropic"
                else settings.OLLAMA_MODEL
            ),
        )
    except ChannelNotRegistered:
        raise HTTPException(status.HTTP_404_NOT_FOUND, CHANNEL_NOT_REGISTERED) from None
    except (TransientNetworkError, RateLimitedError, ToolFailureError) as exc:
        _log.warning(
            "backfill listing failed",
            channel_id=channel_id,
            error_class=type(exc).__name__,
        )
        if isinstance(exc, ToolFailureError):
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, LISTING_FAILED) from None
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, LISTING_UNAVAILABLE
        ) from None
    _log.info(
        "backfill",
        channel_id=channel_id,
        limit=result.limit,
        dry_run=result.dry_run,
        listed=result.listed,
        new_videos=result.new_videos,
        enqueued=result.enqueued,
        backfill_id=result.backfill_id,
        probed=result.estimate.probed,
        manual_subtitles=result.estimate.manual_subtitles,
        auto_subtitles=result.estimate.auto_subtitles,
        unchecked=result.estimate.unchecked,
        probe_failed=result.estimate.probe_failed,
        deadline_reached=result.estimate.deadline_reached,
        duration_ms=round((time.perf_counter() - started) * 1000, 1),
    )
    if result.enqueued == 0:
        response.status_code = status.HTTP_200_OK
    return _backfill_response(result)


_LLM_FIELDS = tuple(BackfillLlmEstimate.model_fields)


def _backfill_response(result: BackfillResult) -> BackfillResponse:
    estimate = result.estimate
    llm = estimate.llm
    return BackfillResponse(
        channel_id=result.channel_id,
        dry_run=result.dry_run,
        limit=result.limit,
        listed=result.listed,
        total_count=result.total_count,
        already_known=result.already_known,
        new_videos=result.new_videos,
        enqueued=result.enqueued,
        video_ids=list(result.video_ids),
        videos=[
            BackfillVideo(
                video_id=v.video_id,
                duration_sec=v.duration_sec,
                subtitles=v.subtitles,
                transcription_sec=v.transcription_sec,
                est_input_tokens=v.est_input_tokens,
                llm_cost_usd=v.llm_cost_usd,
            )
            for v in result.videos
        ],
        estimate=BackfillEstimate(
            audio_sec=estimate.audio_sec,
            unknown_duration=estimate.unknown_duration,
            rtf=estimate.rtf,
            rtf_samples=estimate.rtf_samples,
            transcription_sec=estimate.transcription_sec,
            assumes=estimate.assumes,
            probed=estimate.probed,
            manual_subtitles=estimate.manual_subtitles,
            auto_subtitles=estimate.auto_subtitles,
            needs_transcription=estimate.needs_transcription,
            unchecked=estimate.unchecked,
            probe_failed=estimate.probe_failed,
            deadline_reached=estimate.deadline_reached,
            transcribe_audio_sec=estimate.transcribe_audio_sec,
            llm=BackfillLlmEstimate(**{f: getattr(llm, f) for f in _LLM_FIELDS}),
        ),
        backfill_id=result.backfill_id,
    )


@router.post(
    "/channels/{channel_id:untrusted}/backfill-requests",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=BackfillRequestCreated,
    responses={409: {"description": "The channel already has a pending or running request"}},
)
def post_channel_backfill_request(
    channel_id: Annotated[str, Depends(_backfill_channel_id)],
    body: BackfillRequestBody,
    conn: Annotated[psycopg.Connection[Any], Depends(get_conn)],
) -> BackfillRequestCreated | JSONResponse:
    """Record a backfill of up to 5000 uploads for the planner to run (#115).

    Lists nothing and runs no subprocess: the planner's ``channel_backfill``
    task does the yt-dlp listing and the enqueueing later, in bounded slices.
    The unique index on active requests decides concurrent submissions: one
    gets 202, the others 409 with the existing ``request_id``. Poll
    ``GET /channels/{id}/backfill-requests/{request_id}`` for progress.
    """
    _require_idle(conn)
    with conn.transaction():
        if not channel_exists(conn, channel_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, CHANNEL_NOT_REGISTERED)
        outcome = create_request(conn, channel_id, limit_n=body.limit, dry_run=body.dry_run)
    if not outcome.created:
        return JSONResponse(
            {"detail": BACKFILL_REQUEST_ACTIVE, "request_id": outcome.request_id},
            status_code=status.HTTP_409_CONFLICT,
        )
    _log.info(
        "backfill.request_recorded",
        request_id=outcome.request_id,
        channel_id=channel_id,
        limit=body.limit,
        dry_run=body.dry_run,
    )
    return BackfillRequestCreated(
        request_id=outcome.request_id,
        channel_id=channel_id,
        limit=body.limit,
        dry_run=body.dry_run,
        state="pending",
    )


@router.post(
    "/channels/{channel_id:untrusted}/backfill/cancel",
    dependencies=[Depends(_require_json_content_type)],
)
def post_channel_backfill_cancel(
    channel_id: Annotated[str, Depends(_backfill_channel_id)],
    body: CancelBackfillRequest,
    conn: Annotated[psycopg.Connection[Any], Depends(get_conn)],
) -> CancelBackfillResponse:
    """Cancel one backfill's pending work (#116, #166).

    Ends the matching active backfill request so the planner cannot enqueue
    another slice. Deletes only jobs that are ``pending``, ``ingest``, at
    ``PRIORITY_BACKFILL``, tagged with ``backfill_id`` and belonging to this
    channel. A matching ``ingest`` already running finishes normally; it is
    not included in ``cancelled`` or ``video_ids``, and its job row is unchanged.
    Already-created ``transcribe`` and ``analyze`` jobs are not cancelled. Jobs
    from RSS, ``POST /videos`` or another backfill are untouched. An unknown
    ``backfill_id`` cancels nothing (200, ``cancelled: 0``).

    Each cancelled job's ``videos`` row is removed too, unless something else
    depends on it (a transcript, another job); those are ``videos_kept``. A kept
    video is no longer picked up by backfill, so re-submit it with
    ``POST /videos``.
    """
    _require_idle(conn)
    try:
        result = cancel_backfill(conn, channel_id, body.backfill_id)
    except ChannelNotRegistered:
        raise HTTPException(status.HTTP_404_NOT_FOUND, CHANNEL_NOT_REGISTERED) from None
    _log.warning(
        "backfill.cancelled",
        channel_id=result.channel_id,
        backfill_id=result.backfill_id,
        cancelled=result.cancelled,
        videos_removed=result.videos_removed,
        videos_kept=result.videos_kept,
    )
    return _cancel_response(result)


def _cancel_response(result: CancelResult) -> CancelBackfillResponse:
    return CancelBackfillResponse(
        channel_id=result.channel_id,
        backfill_id=result.backfill_id,
        cancelled=result.cancelled,
        videos_removed=result.videos_removed,
        videos_kept=result.videos_kept,
        video_ids=list(result.video_ids),
    )


class UnfollowRequest(BaseModel):
    """The body of ``POST /channels/{id}/unfollow`` is ``{}``; anything else is a 422."""

    model_config = ConfigDict(strict=True, extra="forbid")


class UnfollowBackfill(BaseModel):
    backfill_id: str
    cancelled_jobs: int


class UnfollowResponse(BaseModel):
    channel_id: str
    active: Literal[False]
    changed: bool
    backfill: UnfollowBackfill | None


@router.post(
    "/channels/{channel_id:untrusted}/unfollow",
    response_model=UnfollowResponse,
    dependencies=[Depends(_require_json_content_type)],
    responses={
        404: {"description": "Unknown channel"},
        415: {"description": "The body is not JSON"},
        422: {"description": "Malformed channel ID"},
    },
)
def post_channel_unfollow(
    channel_id: Annotated[str, Depends(_backfill_channel_id)],
    body: UnfollowRequest,
    conn: Annotated[psycopg.Connection[Any], Depends(get_conn)],
) -> UnfollowResponse:
    """Stop following a channel and keep everything it produced (#235).

    Sets ``active = false`` and ends the channel's pending or running backfill
    request like ``POST /channels/{id}/backfill/cancel``; RSS polling and gap
    reconciliation then skip the channel. Videos, transcripts, analyses and
    other jobs are untouched. Repeating it is safe (``changed: false``);
    ``POST /channels`` follows the channel again, forward-only.
    """
    _require_idle(conn)
    try:
        result = unfollow_channel(conn, channel_id)
    except ChannelNotRegistered:
        raise HTTPException(status.HTTP_404_NOT_FOUND, CHANNEL_NOT_REGISTERED) from None
    cancel = result.cancel
    _log.info(
        "channel.unfollowed",
        channel_id=channel_id,
        changed=result.changed,
        backfill_cancelled_jobs=None if cancel is None else cancel.cancelled,
    )
    return UnfollowResponse(
        channel_id=channel_id,
        active=False,
        changed=result.changed,
        backfill=(
            None
            if cancel is None
            else UnfollowBackfill(backfill_id=cancel.backfill_id, cancelled_jobs=cancel.cancelled)
        ),
    )


def _is_trimmed(char: str) -> bool:
    """Whitespace removed from both ends of a name: a tab, or any non-control whitespace."""
    return char == "\t" or (char.isspace() and unicodedata.category(char) != "Cc")


def _trim_channel_name(value: str | None) -> str | None:
    """Trim a submitted name; blank means ``None`` (reset).

    Only spaces, other non-control whitespace and tab are trimmed at the ends;
    any other control character (category Cc, NUL included) anywhere in the rest
    is a ``ValueError`` with a fixed message that never quotes the value.
    """
    if value is None:
        return None
    start, end = 0, len(value)
    while start < end and _is_trimmed(value[start]):
        start += 1
    while end > start and _is_trimmed(value[end - 1]):
        end -= 1
    trimmed = value[start:end]
    if any(unicodedata.category(c) == "Cc" for c in trimmed):
        raise ValueError(BAD_CHANNEL_NAME_CHARS)
    return trimmed or None


class RenameChannelRequest(BaseModel):
    """``{"custom_title": <string or null>}``; the length cap is checked in the route."""

    model_config = ConfigDict(strict=True, extra="forbid")

    custom_title: str | None

    @field_validator("custom_title")
    @classmethod
    def _trim(cls, value: str | None) -> str | None:
        return _trim_channel_name(value)


@router.patch(
    "/channels/{channel_id:untrusted}",
    response_model=ChannelDetailOut,
    dependencies=[Depends(_require_json_content_type)],
    responses={
        404: {"description": "Unknown channel"},
        415: {"description": "The body is not JSON"},
        422: {"description": "Malformed channel ID or name"},
    },
)
def patch_channel(
    channel_id: Annotated[str, Depends(_delete_channel_id)],
    body: RenameChannelRequest,
    conn: Annotated[psycopg.Connection[Any], Depends(get_conn)],
) -> ChannelDetailOut:
    """Give a channel a name of its own, or reset it with null or a blank (#449).

    The name replaces the YouTube title wherever a channel name is shown;
    ``channels.title`` is never touched. One ``UPDATE ... RETURNING``, never an
    upsert, so a channel deleted at the same moment answers 404 and stays deleted.
    The answer is the same object as ``GET /channels/{id}``.
    """
    name = body.custom_title
    if name is not None and len(name) > MAX_CHANNEL_NAME_CHARS:
        raise RequestValidationError(
            [
                {
                    "loc": ("body", "custom_title"),
                    "msg": CHANNEL_NAME_TOO_LONG.format(limit=MAX_CHANNEL_NAME_CHARS),
                    "type": "value_error",
                }
            ]
        )
    _require_idle(conn)
    try:
        with conn.transaction():
            channel = rename_channel(conn, channel_id, name)
    except psycopg.OperationalError as exc:
        raise DatabaseUnavailable from exc
    if channel is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, CHANNEL_NOT_REGISTERED)
    _log.info("channel.renamed", channel_id=channel_id, reset=name is None)
    return channel_detail_out(channel)


class DeleteChannelBackfill(BaseModel):
    backfill_id: str
    cancelled_jobs: int


class DeleteChannelResponse(BaseModel):
    channel_id: str
    deleted_videos: int
    cancelled_backfill: DeleteChannelBackfill | None


@router.delete(
    "/channels/{channel_id:untrusted}",
    response_model=DeleteChannelResponse,
    responses={
        404: {"description": "Unknown channel"},
        422: {"description": "Malformed channel ID"},
    },
)
def delete_stored_channel(
    channel_id: Annotated[str, Depends(_delete_channel_id)],
    conn: Annotated[psycopg.Connection[Any], Depends(get_conn)],
) -> DeleteChannelResponse:
    """Delete a channel and every video of it, whatever their origin (#339).

    Each video gets exactly what ``POST /videos/delete`` does (#238, #303: a
    tombstone, derived data gone, pending jobs gone, running jobs asked to stop).
    The channel's pending or running backfill request is ended first (#116), its
    request rows and catalog snapshot go, and so does the channel itself. All or
    nothing. Following the channel again later is forward-only and the deleted videos
    stay deleted; only an explicit ``POST /videos`` restores one.
    """
    _require_idle(conn)
    try:
        result = delete_channel(conn, channel_id)
    except ChannelNotRegistered:
        raise HTTPException(status.HTTP_404_NOT_FOUND, CHANNEL_NOT_REGISTERED) from None
    except psycopg.OperationalError as exc:
        raise DatabaseUnavailable from exc
    audio_dir = get_settings().AUDIO_DIR
    for video_id, rel_path in result.media:
        try:
            resolve_media_path(audio_dir, rel_path).unlink(missing_ok=True)
        except (OSError, UnsafeMediaPath) as exc:
            _log.warning(
                "video.delete.unlink_failed",
                video_id=video_id,
                error_class=type(exc).__name__,
            )
    cancel = result.cancel
    _log.info(
        "channel.deleted",
        channel_id=channel_id,
        deleted_videos=result.deleted_videos,
        backfill_cancelled_jobs=None if cancel is None else cancel.cancelled,
    )
    return DeleteChannelResponse(
        channel_id=channel_id,
        deleted_videos=result.deleted_videos,
        cancelled_backfill=(
            None
            if cancel is None
            else DeleteChannelBackfill(
                backfill_id=cancel.backfill_id, cancelled_jobs=cancel.cancelled
            )
        ),
    )


# --- channel catalog (#242) ---------------------------------------------------

CATALOG_ROW_NOT_FOUND = "video is not in this channel's catalog"
CATALOG_RETRY_NOT_FAILED = "only a failed metadata lookup can be retried"
BAD_CATALOG_SELECTION = (
    "video_ids must be 1-5000 unique canonical YouTube video IDs (11 characters)"
)
_OUTCOMES = ("queued", "already_known", "rejected")


class CatalogDiscoverRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    limit: CatalogLimit = 50


class MetadataRetryOut(BaseModel):
    channel_id: str
    video_id: str
    enrichment_state: Literal["pending"]


class CatalogProcessRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    video_ids: list[str] = Field(min_length=1, max_length=MAX_SELECTED)

    @field_validator("video_ids")
    @classmethod
    def _unique_valid_ids(cls, values: list[str]) -> list[str]:
        if len(set(values)) != len(values) or not all(is_video_id(v) for v in values):
            raise ValueError(BAD_CATALOG_SELECTION)
        return values


class CatalogProcessItemOut(BaseModel):
    video_id: str
    outcome: Literal["queued", "already_known", "rejected"]
    job_id: int | None
    reason: Literal["not_in_catalog"] | None


class CatalogProcessResponse(BaseModel):
    channel_id: str
    results: list[CatalogProcessItemOut]


@router.post(
    "/channels/{channel_id:untrusted}/catalog/discover",
    dependencies=[Depends(_require_json_content_type)],
    response_model=CatalogPageOut,
    responses={
        404: {"description": "Channel not registered"},
        502: {"description": "The YouTube listing failed"},
        503: {"description": "YouTube is unavailable or rate limiting"},
    },
)
def post_channel_catalog_discover(
    channel_id: Annotated[str, Depends(_backfill_channel_id)],
    body: CatalogDiscoverRequest,
    conn: Annotated[psycopg.Connection[Any], Depends(get_conn)],
    catalog: Annotated[CatalogSource, Depends(get_catalog)],
) -> CatalogPageOut:
    """List a registered channel's newest ``limit`` uploads and store the snapshot (#242).

    Runs one yt-dlp flat listing (bounded by ``deps.BACKFILL_LIST_TIMEOUT_SEC``,
    below the proxy timeout) and returns titles at once. Publication dates and
    descriptions arrive later: the planner's ``catalog_enrichment`` task fills
    them and ``GET /channels/{id}/catalog`` shows them. Nothing is added to the
    library; only ``POST /channels/{id}/catalog/process`` does that.
    """
    _require_idle(conn)
    try:
        page = discover_catalog(conn, catalog, channel_id, limit=body.limit)
    except ChannelNotRegistered:
        raise HTTPException(status.HTTP_404_NOT_FOUND, CHANNEL_NOT_REGISTERED) from None
    except (TransientNetworkError, RateLimitedError, ToolFailureError) as exc:
        _log.warning(
            "catalog.discover.failed", channel_id=channel_id, error_class=type(exc).__name__
        )
        if isinstance(exc, ToolFailureError):
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, LISTING_FAILED) from None
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, LISTING_UNAVAILABLE
        ) from None
    _log.info("catalog.discover", channel_id=channel_id, limit=body.limit, listed=len(page.items))
    return catalog_page_out(page)


@router.post(
    "/channels/{channel_id:untrusted}/catalog/process",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(_require_json_content_type)],
    response_model=CatalogProcessResponse,
    responses={404: {"description": "Channel not registered"}},
)
def post_channel_catalog_process(
    channel_id: Annotated[str, Depends(_backfill_channel_id)],
    body: CatalogProcessRequest,
    conn: Annotated[psycopg.Connection[Any], Depends(get_conn)],
) -> CatalogProcessResponse:
    """Queue the selected catalog videos like a backfill would (#242).

    The server re-checks every ID against this channel's stored catalog and the
    library, never the browser's view. The 202 is a receipt: every requested ID
    has one result (``queued`` with its ``job_id``, ``already_known``, or
    ``rejected`` as ``not_in_catalog``), in request order. Repeating a request
    is harmless: already-queued videos come back ``already_known``.
    """
    _require_idle(conn)
    try:
        results = process_catalog_selection(conn, PostgresQueue(conn), channel_id, body.video_ids)
    except ChannelNotRegistered:
        raise HTTPException(status.HTTP_404_NOT_FOUND, CHANNEL_NOT_REGISTERED) from None
    counts = {outcome: sum(r.outcome == outcome for r in results) for outcome in _OUTCOMES}
    _log.info("catalog.process", channel_id=channel_id, requested=len(results), **counts)
    return CatalogProcessResponse(
        channel_id=channel_id,
        results=[
            CatalogProcessItemOut(
                video_id=r.video_id, outcome=r.outcome, job_id=r.job_id, reason=r.reason
            )
            for r in results
        ],
    )


@router.post(
    "/channels/{channel_id:untrusted}/catalog/{video_id:untrusted}/metadata/retry",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=MetadataRetryOut,
    responses={
        404: {"description": "Not in this channel's catalog"},
        409: {"description": "The metadata lookup has not failed"},
    },
)
def post_catalog_metadata_retry(
    channel_id: Annotated[str, Depends(_backfill_channel_id)],
    video_id: Annotated[str, Depends(_reanalyze_video_id)],
    conn: Annotated[psycopg.Connection[Any], Depends(get_conn)],
) -> MetadataRetryOut:
    """Put one failed metadata lookup back in the planner's queue (#242).

    Does no lookup itself. A pending, running or done row answers 409 and is
    left as it is.
    """
    _require_idle(conn)
    with conn.transaction():
        if retry_enrichment(conn, channel_id, video_id):
            return MetadataRetryOut(
                channel_id=channel_id, video_id=video_id, enrichment_state="pending"
            )
        state = get_enrichment_state(conn, channel_id, video_id)
    if state is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, CATALOG_ROW_NOT_FOUND)
    raise HTTPException(status.HTTP_409_CONFLICT, CATALOG_RETRY_NOT_FAILED)


# --- playlist resolve (#342) --------------------------------------------------

BAD_PLAYLIST_REF = (
    "url must be a public YouTube playlist ID or playlist URL "
    "(not a mix, liked videos or watch later)"
)
PLAYLIST_NOT_FOUND = "playlist not found or not public"
PlaylistProcessingStatus = Literal[
    "done", "processing", "unavailable", "failed", "idle", "deleted"
]


class PlaylistResolveRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    url: str


class PlaylistEntryOut(BaseModel):
    """One listed video. ``url`` is built from the validated ``video_id``.

    ``known`` is true for a library row or a deletion tombstone; ``processing_status``
    is the library status, ``deleted`` for a tombstone and null when not known.
    """

    position: int
    video_id: str
    title: str | None
    url: str
    known: bool
    processing_status: PlaylistProcessingStatus | None


class PlaylistResolveResponse(BaseModel):
    playlist_id: str
    title: str | None
    total_count: int | None
    truncated: bool
    entries: list[PlaylistEntryOut]


@router.post(
    "/playlists/resolve",
    dependencies=[Depends(_require_json_content_type)],
    response_model=PlaylistResolveResponse,
    responses={
        404: {"description": "The playlist does not exist or is not public"},
        415: {"description": "The body is not JSON"},
        422: {"description": "Not a supported public playlist reference"},
        502: {"description": "The YouTube listing failed"},
        503: {"description": "YouTube is unavailable or rate limiting"},
    },
)
def post_playlists_resolve(
    body: PlaylistResolveRequest,
    provider: Annotated[ConnectionProvider, Depends(get_conn_provider)],
    source: Annotated[PlaylistSource, Depends(get_playlist_source)],
) -> PlaylistResolveResponse:
    """List a public playlist's first videos and mark the known ones (#342).

    One yt-dlp flat listing (bounded by ``deps.BACKFILL_LIST_TIMEOUT_SEC``, below the
    proxy timeout; at most ``playlists.MAX_PLAYLIST_ENTRIES`` entries) like catalog
    discovery, so it departs from "the API performs no processing" in the same way.
    It writes nothing and stores nothing: the person picks videos and submits them
    through ``POST /videos/batch``. Mixes, liked videos and watch later are refused
    before any process starts. No pooled connection is held while yt-dlp runs.
    """
    try:
        playlist_id = parse_playlist_ref(body.url)
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, BAD_PLAYLIST_REF) from None
    try:
        resolved = resolve_playlist(provider, source, playlist_id)
    except PermanentSourceError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, PLAYLIST_NOT_FOUND) from None
    except (TransientNetworkError, RateLimitedError, ToolFailureError) as exc:
        _log.warning(
            "playlist.resolve.failed", playlist_id=playlist_id, error_class=type(exc).__name__
        )
        if isinstance(exc, ToolFailureError):
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, LISTING_FAILED) from None
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, LISTING_UNAVAILABLE
        ) from None
    _log.info(
        "playlist.resolve",
        playlist_id=playlist_id,
        listed=len(resolved.entries),
        total_count=resolved.total_count,
        truncated=resolved.truncated,
    )
    return PlaylistResolveResponse(
        playlist_id=resolved.playlist_id,
        title=resolved.title,
        total_count=resolved.total_count,
        truncated=resolved.truncated,
        entries=[
            PlaylistEntryOut(
                position=entry.position,
                video_id=entry.video_id,
                title=entry.title,
                url=f"https://www.youtube.com/watch?v={entry.video_id}",
                known=entry.known,
                processing_status=cast(PlaylistProcessingStatus | None, entry.processing_status),
            )
            for entry in resolved.entries
        ],
    )
