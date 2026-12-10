"""The ``transcribe`` job handler (issue #29, architecture.md §7.2).

Gets normalized audio, registers it in ``media``, runs speech-to-text, saves a
``whisper`` transcript with its chunks and enqueues ``analyze``. Every
collaborator is injected, so the handler imports neither ``faster_whisper`` nor
an adapter and stays importable in the backend image. It holds no SQL: the
database is reached through ``common.repo`` and the ``JobQueue`` port.

Retry safety, step by step:

* A whisper transcript already saved (a crash between commit and enqueue) skips
  audio and speech-to-text; the handler only makes sure chunks exist and
  enqueues ``analyze``.
* The ``media`` row is committed before speech-to-text, so retention (#36) can
  see the audio in use, and no transaction is open while the model runs.
* The transcript and its chunks are one transaction.
* With ``AUDIO_KEEP=0`` the file is deleted first and the row second, on every
  exit path once audio was fetched. A video deleted meanwhile (#303) is treated
  the same way whatever ``AUDIO_KEEP`` is.

The attempt cap is the queue's business (#11), not the handler's.
"""

from __future__ import annotations

import math
import re
import shutil
import time
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg

from adapters.youtube.metadata import watch_url
from common.chunking import chunk_strategy
from common.config import Settings
from common.errors import BugError, Cancelled, Defer, LocalLlmBusy, PermanentSourceError
from common.llm_lock import NullWhisperGate, WhisperGateLike, log_deferral
from common.models import AudioRef, AudioSource, Transcriber, TranscriptResult
from common.progress import HISTORY_SIZE, estimate_effort
from common.queue import Job, JobQueue
from common.repo.media import delete_media, register_media
from common.repo.transcripts import get_chunks, get_transcript, rtf_history, save_chunks
from common.repo.videos import mark_unavailable, video_exists
from common.worker import JobContext
from services.planner.retention import min_free_bytes
from services.transcriber.persist import (
    Chunker,
    enqueue_analyze,
    save_transcript_with_chunks,
)
from services.transcriber.progress import JobProgressWriter, ProgressTicker, ticking

_PROGRESS_STEPS = 10
#: Below this many words per audio minute the English engine's output is not
#: trusted and Whisper runs instead (#442). Speech runs at about 100-180.
MIN_WORDS_PER_MINUTE = 20
#: Common words that English speech cannot avoid and other languages rarely share.
#: Audio in another language but tagged ``en`` comes out of the English engine as
#: phonetic gibberish of normal length, so only the words themselves give it away.
_ENGLISH_WORDS = frozenset(
    {"and", "are", "be", "but", "for", "have", "is", "it", "not", "of", "that", "the", "they"}
    | {"this", "was", "we", "what", "with", "you"}
)
#: Measured for #442: at least 0.2 of an English transcript, about 0.01 of gibberish.
_MIN_ENGLISH_SHARE = 0.08
#: Fewer words than this are too few to judge the language by.
_MIN_WORDS_TO_JUDGE = 30
#: Wall seconds after which a quiet transcription prints another line (issue #96).
HEARTBEAT_SEC = 30.0
#: How long to defer a transcribe job when AUDIO_DIR is below the free-space
#: floor (#152), so the planner's eviction (#105) and other jobs can free room.
LOW_DISK_DEFER = timedelta(minutes=10)


def _validate(job: Job) -> str:
    try:
        watch_url(job.video_id)  # #16's rule: 11 chars of [A-Za-z0-9_-]
    except ValueError as exc:
        raise BugError(str(exc)) from exc
    return job.video_id


def progress_reporter(
    ctx: JobContext, duration_sec: float, *, clock: Callable[[], float] = time.monotonic
) -> Callable[[float], None]:
    """The ``on_progress`` callback: a cancellation check, plus ``ctx.progress`` lines.

    ``check_cancelled`` runs on every call, before anything is reported. A line is
    reported when progress crosses each 10% step, and also when ``HEARTBEAT_SEC`` of
    wall time have passed since the last line and the audio position advanced: at most
    ``_PROGRESS_STEPS + 1 + elapsed / HEARTBEAT_SEC`` lines, one per call at most.
    With an unknown or non-positive ``duration_sec`` only the time rule applies.
    """
    known = math.isfinite(duration_sec) and duration_sec > 0
    last_step = -1
    last_done = 0.0
    last_line_at = clock()

    def on_progress(done_sec: float) -> None:
        nonlocal last_step, last_done, last_line_at
        ctx.check_cancelled()
        if not math.isfinite(done_sec):
            return
        now = clock()
        step = -1
        if known:
            fraction = min(max(done_sec / duration_sec, 0.0), 1.0)
            step = int(fraction * _PROGRESS_STEPS)
        crossed = known and step > last_step
        waited = done_sec > last_done and now - last_line_at >= HEARTBEAT_SEC
        if not (crossed or waited):
            return
        last_step = max(last_step, step)
        last_done = done_sec
        last_line_at = now
        if known:
            percent = int(fraction * 100 + 1e-9)
            ctx.progress(
                "transcribe",
                done_sec,
                duration_sec,
                done_sec=round(done_sec, 1),
                duration_sec=round(duration_sec, 1),
                percent=percent,
            )
        else:
            ctx.progress("transcribe", done_sec, 0.0, done_sec=round(done_sec, 1))

    return on_progress


def _with_caption_reason(job: Job, engine_meta: dict[str, Any]) -> dict[str, Any]:
    """Record why Whisper ran at all (#416) when ingest put the reason in the payload."""
    if job.payload.get("force_whisper") is True:  # an on-demand re-transcription (#415)
        engine_meta = {**engine_meta, "requested": "retranscribe"}
    reason = job.payload.get("captions_unavailable")
    if isinstance(reason, str) and reason:
        return {**engine_meta, "captions_unavailable": reason}
    return engine_meta


def _payload_duration(job: Job) -> float | None:
    """``payload["duration_sec"]`` (from the video's metadata) when it is a real number."""
    value = job.payload.get("duration_sec")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _language(job: Job, ctx: JobContext) -> str | None:
    """``payload["language"]`` when it is a non-empty string, else ``None`` (auto-detect)."""
    if "language" not in job.payload:
        return None
    value = job.payload["language"]
    if isinstance(value, str) and value.strip():
        return value
    ctx.logger.warning(
        "ignoring invalid language in the job payload; the language will be detected",
        language=repr(value)[:80],
    )
    return None


def _is_english(language: str | None) -> bool:
    """Only a language positively known to be English; unknown is not."""
    if language is None:
        return False
    return language.strip().lower().replace("_", "-").split("-", 1)[0] == "en"


def _implausible(result: TranscriptResult, duration_sec: float) -> str | None:
    """Why ``result`` is not plausible English for ``duration_sec`` of audio, if it is not."""
    text = " ".join(segment.text for segment in result.segments)
    words = len(text.split())
    if words == 0:
        return "empty"
    if duration_sec > 60 and words < MIN_WORDS_PER_MINUTE * duration_sec / 60:
        return "too_little_text"
    spoken = re.findall(r"[^\W\d_]+(?:'[^\W\d_]+)?", text.lower())
    english = sum(word in _ENGLISH_WORDS for word in spoken)
    if len(spoken) >= _MIN_WORDS_TO_JUDGE and english < _MIN_ENGLISH_SHARE * len(spoken):
        return "not_english"
    return None


@dataclass(frozen=True, slots=True)
class EnglishEngine:
    """The optional engine for English videos (#442); Whisper stays the fallback."""

    transcriber: Transcriber
    model: str
    compute_type: str


def _unlink_under(audio_dir: Path, rel_path: str, ctx: JobContext) -> None:
    """Delete ``audio_dir / rel_path``; a missing file is fine, a path outside is refused."""
    root = audio_dir.resolve()
    target = (audio_dir / rel_path).resolve()
    if not target.is_relative_to(root) or target == root:
        ctx.logger.error("refusing to delete audio outside AUDIO_DIR", rel_path=rel_path)
        return
    target.unlink(missing_ok=True)


def make_transcribe_handler(
    *,
    connect: Callable[[], psycopg.Connection[Any]],
    queue: JobQueue,
    audio_source: AudioSource,
    transcriber: Transcriber,
    chunker: Chunker,
    settings: Settings,
    clock: Callable[[], float] = time.monotonic,
    disk_usage: Callable[[Path], Any] = shutil.disk_usage,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    whisper_gate: WhisperGateLike | None = None,
    english_engine: EnglishEngine | None = None,
) -> Callable[[Job, JobContext], None]:
    """Build the handler. ``connect`` opens one connection per job, closed when it ends.

    ``whisper_gate`` (#393) is the shared half of the local-LLM exclusion: the transcriber
    entrypoint passes a Postgres-backed one, the CLI runs without a lock.
    """
    strategy = chunk_strategy(settings.CHUNK_SEC, settings.OVERLAP_SEC)
    gate: WhisperGateLike = whisper_gate if whisper_gate is not None else NullWhisperGate()

    def defer_if_audio_dir_below_floor(ctx: JobContext) -> None:
        """Defer (no attempt spent) when AUDIO_DIR free space is below the floor.

        #105 evicts audio only every POLL_INTERVAL_SEC; between passes a burst of
        transcribe jobs can fill the volume, and the fetch would then fail with
        ResourceError and burn an attempt (#152). The floor is #105's own:
        ``min_free_bytes(total, AUDIO_MIN_FREE_GB, AUDIO_MIN_FREE_PCT)``. When the
        guard is off (both floors zero) or the measurement fails, fetch as before.
        """
        if settings.AUDIO_MIN_FREE_GB == 0 and settings.AUDIO_MIN_FREE_PCT == 0:
            return
        try:
            usage = disk_usage(settings.AUDIO_DIR)
        except OSError as exc:
            ctx.logger.warning(
                "could not read AUDIO_DIR free space; fetching anyway", error=str(exc)
            )
            return
        floor = min_free_bytes(
            usage.total,
            min_free_gb=settings.AUDIO_MIN_FREE_GB,
            min_free_pct=settings.AUDIO_MIN_FREE_PCT,
        )
        if usage.free >= floor:
            return
        until = now() + LOW_DISK_DEFER
        ctx.logger.warning(
            "AUDIO_DIR free space below the floor; deferring without fetching audio",
            free_bytes=usage.free,
            floor_bytes=floor,
            until=until.isoformat(),
        )
        raise Defer(until)

    def ensure_chunks_and_hand_off(
        conn: psycopg.Connection[Any], job: Job, ctx: JobContext
    ) -> bool:
        """Retry path: a whisper transcript exists. Returns whether it was handled."""
        existing = get_transcript(conn, job.video_id, "whisper")
        chunks_exist = existing is not None and bool(get_chunks(conn, existing.id, strategy))
        conn.commit()
        if existing is None:
            return False
        if not chunks_exist and existing.segments:
            chunks = chunker(
                existing.segments,
                chunk_sec=settings.CHUNK_SEC,
                overlap_sec=settings.OVERLAP_SEC,
            )
            with conn.transaction():
                save_chunks(conn, existing.id, strategy, chunks)
            chunks_exist = bool(chunks)
        hand_off(job, ctx, has_chunks=chunks_exist)
        return True

    def hand_off(job: Job, ctx: JobContext, *, has_chunks: bool) -> None:
        if not has_chunks:
            ctx.logger.warning(
                "transcript has no speech: nothing to analyze, no analyze job enqueued"
            )
            return
        if enqueue_analyze(queue, settings, job.id, job.video_id, priority=job.priority) is None:
            ctx.logger.info("analyze job already pending or running")

    def process(
        conn: psycopg.Connection[Any],
        job: Job,
        ctx: JobContext,
        audio: AudioRef,
        ticker: ProgressTicker,
    ) -> None:
        register_media(conn, job.video_id, audio.rel_path, audio.bytes, settings.AUDIO_TTL_DAYS)
        conn.commit()  # before speech-to-text: retention must see this audio
        ctx.check_cancelled()

        report = progress_reporter(ctx, audio.duration_sec, clock=clock)

        def on_progress(done_sec: float) -> None:
            report(done_sec)  # first: it is also the cancellation check
            if math.isfinite(done_sec):
                ticker.note(done_sec)

        ticker.begin()
        language = _language(job, ctx)
        fallback: dict[str, Any] = {}
        result = None
        english = engine_for(job, language)
        if english is not None:
            result, fallback = try_english(english, audio, on_progress, ctx)
        if result is None:
            if fallback:
                # Whisper starts over: a new reporter (the old one keeps its high-water
                # mark and would stay silent), and Whisper's own speed for the estimate.
                history = rtf_history(
                    conn, settings.WHISPER_MODEL, settings.WHISPER_COMPUTE, HISTORY_SIZE
                )
                conn.commit()
                report = progress_reporter(ctx, audio.duration_sec, clock=clock)
                ticker.set_target(audio.duration_sec, estimate_effort(audio.duration_sec, history))
                ticker.begin()
                ticker.note(0.0)
                ticker.tick()
            result = transcriber.transcribe(
                audio,
                language=language,
                on_progress=on_progress,
                cancelled=lambda: ctx.cancelled,
            )

        save_transcript_with_chunks(
            conn,
            settings,
            job.video_id,
            source="whisper",
            language=result.language,
            speaker_source="none",
            segments=result.segments,
            engine_meta=_with_caption_reason(job, {**result.engine_meta, **fallback}),
            chunker=chunker,
        )
        hand_off(job, ctx, has_chunks=bool(result.segments))

    def engine_for(job: Job, language: str | None) -> EnglishEngine | None:
        # An on-demand re-transcription (#415) always means Whisper.
        if job.payload.get("force_whisper") is True or not _is_english(language):
            return None
        return english_engine

    def try_english(
        english: EnglishEngine,
        audio: AudioRef,
        on_progress: Callable[[float], None],
        ctx: JobContext,
    ) -> tuple[TranscriptResult | None, dict[str, Any]]:
        """The English engine's result, or ``None`` and why Whisper has to run."""
        try:
            result = english.transcriber.transcribe(
                audio, language="en", on_progress=on_progress, cancelled=lambda: ctx.cancelled
            )
        except Cancelled:
            raise
        except Exception as exc:  # noqa: BLE001 - any failure of the optional engine falls back
            reason = type(exc).__name__
            ctx.logger.warning(
                "English speech-to-text failed; falling back to Whisper",
                model=english.model,
                error=str(exc)[:500],
            )
        else:
            problem = _implausible(result, audio.duration_sec)
            if problem is None:
                return result, {}
            reason = problem
            ctx.logger.warning(
                "English speech-to-text output is implausible; falling back to Whisper",
                model=english.model,
                reason=reason,
            )
        ctx.check_cancelled()
        return None, {"fallback_from": english.model, "fallback_reason": reason}

    def discard_audio(conn: psycopg.Connection[Any], job: Job, ctx: JobContext, audio: AudioRef) -> None:
        # File first, row second: a crash in between leaves a row pointing at a
        # missing file (visible to #36), never an orphan file nobody can see.
        _unlink_under(settings.AUDIO_DIR, audio.rel_path, ctx)
        conn.rollback()
        delete_media(conn, job.video_id)
        conn.commit()

    def video_gone(conn: psycopg.Connection[Any], job: Job) -> bool:
        """Whether the video's row is gone (deleted, #303), read in a fresh transaction."""
        conn.rollback()
        found = video_exists(conn, job.video_id)
        conn.commit()
        return not found

    def handler(job: Job, ctx: JobContext) -> None:
        video_id = _validate(job)
        with connect() as conn:
            found = video_exists(conn, video_id)
            conn.commit()
            if not found:
                raise BugError(f"no videos row for {video_id!r}; ingest must run first")
            if ensure_chunks_and_hand_off(conn, job, ctx):
                return

            defer_if_audio_dir_below_floor(ctx)

            # Before the audio fetch, so a deferral wastes no download (#393). Held for the
            # rest of the handler and released on every way out, shutdown included.
            with ExitStack() as held:
                try:
                    held.enter_context(gate.hold(conn))
                except LocalLlmBusy as busy:
                    log_deferral(ctx.logger, busy)
                    raise
                transcribe_holding_lock(conn, job, ctx)

    def transcribe_holding_lock(conn: psycopg.Connection[Any], job: Job, ctx: JobContext) -> None:
        english = engine_for(job, _language(job, ctx))
        history = rtf_history(
            conn,
            english.model if english else settings.WHISPER_MODEL,
            english.compute_type if english else settings.WHISPER_COMPUTE,
            HISTORY_SIZE,
        )
        conn.commit()
        expected = _payload_duration(job)
        ticker_writer = JobProgressWriter(connect, job)
        ticker = ProgressTicker(
            ticker_writer,
            duration_sec=expected,
            estimate=estimate_effort(expected, history),
            clock=clock,
        )
        ticker.tick()  # the estimate is stored before any work starts
        try:
            with ticking(ticker):
                transcribe_audio(conn, job, ctx, ticker, history)
        finally:
            ticker_writer.close()

    def transcribe_audio(
        conn: psycopg.Connection[Any],
        job: Job,
        ctx: JobContext,
        ticker: ProgressTicker,
        history: list[float],
    ) -> None:
        # The last stop before the audio download; inside it the adapter polls the signal (#302).
        ctx.check_cancelled()
        try:
            audio = audio_source.fetch_normalized(
                job.video_id, settings.AUDIO_DIR, cancelled=lambda: ctx.cancelled
            )
        except PermanentSourceError as exc:
            mark_unavailable(conn, job.video_id, exc.reason.value)
            conn.commit()
            raise

        # The measured length replaces the metadata's, and the estimate follows it.
        ticker.set_target(audio.duration_sec, estimate_effort(audio.duration_sec, history))
        ticker.tick()
        try:
            process(conn, job, ctx, audio, ticker)
        except BaseException:
            # A deleted video's audio goes whatever AUDIO_KEEP says (#303): nobody can
            # ever see its row again, and the API only removed the files it knew of.
            try:
                if not settings.AUDIO_KEEP or video_gone(conn, job):
                    discard_audio(conn, job, ctx, audio)
            except Exception:
                ctx.logger.warning("could not discard audio after a failure", exc_info=True)
            raise
        if not settings.AUDIO_KEEP:
            discard_audio(conn, job, ctx, audio)

    return handler
