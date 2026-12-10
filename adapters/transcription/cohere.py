"""Cohere Transcribe 2 on CPU through CrispASR (issue #442), English videos only.

``CohereTranscriber`` is a ``Transcriber`` that reuses the faster-whisper
adapter's child process for cancel and progress (#324). Importing this module
imports neither ``crispasr`` nor ``numpy``.

The audio is decoded with ``ffmpeg`` and cut into 20-30 s windows at the
quietest point, because the model is built for short utterances; each window
is one call with ``language="en"``. Segments are rebuilt from word times.
"""

from __future__ import annotations

import hashlib
import subprocess
from collections.abc import Callable, Iterator, Sequence
from importlib import metadata
from pathlib import Path
from time import perf_counter
from typing import Any

from adapters.transcription.faster_whisper import FasterWhisperTranscriber
from common.config import get_settings
from common.errors import ToolFailureError, TransientNetworkError
from common.models import AudioRef, Segment, TranscriptResult

ENGINE = "cohere"
COMPUTE_TYPE = "q8_0"
SAMPLE_RATE = 16_000

#: ``STT_ENGINE_EN`` value -> (model name, HF repo, revision, file, sha256).
MODELS: dict[str, tuple[str, str, str, str, str]] = {
    "cohere-nano": (
        "cohere-transcribe-2.0-nano",
        "cstr/cohere-transcribe-2.0-nano-GGUF",
        "e6ea048e799a67d0d41085ccb48d72f34a6aaecb",
        "cohere-transcribe-2-nano-q8_0.gguf",
        "190d17c4cc5eb57cea55d4b8dae41ec1c033c6f7e8a7bd1efcd526d0cc4e9037",
    ),
    "cohere-2b": (
        "cohere-transcribe-2.0",
        "cstr/cohere-transcribe-2.0-GGUF",
        "22225efed010d41d55c7b6e188111088fab07be4",
        "cohere-transcribe-2-q8_0.gguf",
        "4f9e7fa9b5af1f4f993d6984f2218ffa38502a8578dc821f99aecefbea561820",
    ),
}

_WINDOW_MIN_SEC = 20.0
_WINDOW_MAX_SEC = 30.0
_ENERGY_FRAME_SEC = 0.2
_SEGMENT_MAX_SEC = 15.0
_SEGMENT_MIN_SEC = 2.0
_SEGMENT_GAP_SEC = 1.0


class CohereTranscriber(FasterWhisperTranscriber):
    """``Transcriber`` backed by Cohere Transcribe 2 (English only)."""

    _engine = ENGINE

    def __init__(self, engine_name: str, threads: int | None = None, **child: Any) -> None:
        if engine_name not in MODELS:
            raise ValueError(f"unknown Cohere engine {engine_name!r}")
        super().__init__(engine_name, COMPUTE_TYPE, threads, **child)

    def check_available(self) -> None:
        """Raise ``ToolFailureError`` if crispasr is not installed; loads nothing."""
        _import_crispasr()

    def _transcribe_in_process(
        self,
        audio: AudioRef,
        language: str | None,
        on_progress: Callable[[float], None] | None,
    ) -> TranscriptResult:
        session, load_sec = self._ensure_session()
        audio_path = get_settings().AUDIO_DIR / audio.rel_path
        model_name = MODELS[self._model_name][0]

        start = perf_counter()
        pcm = _decode(audio_path)
        words: list[tuple[float, float, str]] = []
        for first, last in windows(pcm):
            offset = first / SAMPLE_RATE
            try:
                raw = session.transcribe(pcm[first:last], language="en")
            except MemoryError:
                raise
            except Exception as exc:
                raise ToolFailureError(
                    f"{model_name} failed to transcribe {audio_path}: {exc}"
                ) from exc
            words.extend(_timed_words(raw, offset))
            if on_progress is not None:
                on_progress(last / SAMPLE_RATE)
        transcribe_sec = perf_counter() - start

        audio_sec = audio.duration_sec
        engine_meta: dict[str, Any] = {
            "engine": "crispasr",
            "engine_version": _crispasr_version(),
            "model": model_name,
            "compute_type": COMPUTE_TYPE,
            "threads": self._threads,
            "audio_sec": audio_sec,
            "load_sec": load_sec,
            "transcribe_sec": transcribe_sec,
            "rtf": (transcribe_sec / audio_sec) if audio_sec else None,
        }
        return TranscriptResult(
            segments=tuple(segments_from_words(words)),
            language="en",
            engine_meta=engine_meta,
        )

    def _ensure_session(self) -> tuple[Any, float]:
        if self._loaded_model is not None:
            return self._loaded_model, 0.0
        crispasr = _import_crispasr()
        start = perf_counter()
        path = _model_file(self._model_name)
        try:
            self._loaded_model = crispasr.Session(str(path), n_threads=self._threads or 4)
        except MemoryError:
            raise
        except Exception as exc:
            raise ToolFailureError(f"failed to load {self._model_name!r}: {exc}") from exc
        return self._loaded_model, perf_counter() - start


def windows(pcm: Any) -> Iterator[tuple[int, int]]:
    """Cut ``pcm`` into ``(first, last)`` sample ranges of at most 30 s.

    Each cut is the middle of the lowest-energy frame between 20 and 30 s, so
    it rarely falls inside a word.
    """
    frame = int(_ENERGY_FRAME_SEC * SAMPLE_RATE)
    first, total = 0, len(pcm)
    while total - first > int(_WINDOW_MAX_SEC * SAMPLE_RATE):
        low = first + int(_WINDOW_MIN_SEC * SAMPLE_RATE)
        high = first + int(_WINDOW_MAX_SEC * SAMPLE_RATE)
        count = (high - low) // frame
        energy = _frame_energy(pcm[low : low + count * frame], frame)
        cut = low + min(range(count), key=energy.__getitem__) * frame + frame // 2
        yield first, cut
        first = cut
    if total > first:
        yield first, total


def _frame_energy(pcm: Any, frame: int) -> Sequence[float]:
    """Mean square of each ``frame`` samples of ``pcm`` (a numpy array)."""
    energy: Sequence[float] = (pcm.reshape(-1, frame) ** 2).mean(axis=1).tolist()
    return energy


def _timed_words(raw_segments: Sequence[Any], offset: float) -> Iterator[tuple[float, float, str]]:
    """``(start, end, text)`` per word; a segment without word times is one "word"."""
    for segment in raw_segments:
        timed = [w for w in segment.words if w.start is not None and w.end is not None]
        if timed and len(timed) == len(segment.words):
            for word in timed:
                if text := word.text.strip():
                    yield offset + word.start, offset + word.end, text
        elif text := segment.text.strip():
            yield offset + segment.start, offset + segment.end, text


def segments_from_words(words: Sequence[tuple[float, float, str]]) -> Iterator[Segment]:
    """Group words into sentence-like segments of at most about 15 s."""
    current: list[tuple[float, float, str]] = []

    def flush() -> Segment:
        return Segment(
            start=current[0][0],
            end=current[-1][1],
            text=" ".join(word[2] for word in current),
        )

    for start, end, text in words:
        if current and (
            start - current[-1][1] > _SEGMENT_GAP_SEC or end - current[0][0] > _SEGMENT_MAX_SEC
        ):
            yield flush()
            current = []
        current.append((start, end, text))
        if text.endswith((".", "?", "!")) and end - current[0][0] >= _SEGMENT_MIN_SEC:
            yield flush()
            current = []
    if current:
        yield flush()


def _decode(path: Path) -> Any:
    """``path`` as 16 kHz mono float32 samples."""
    import numpy as np  # type: ignore[import-not-found]

    command = ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(path)]
    command += ["-f", "f32le", "-ac", "1", "-ar", str(SAMPLE_RATE), "pipe:1"]
    try:
        done = subprocess.run(command, capture_output=True, check=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ToolFailureError(f"ffmpeg could not decode {path}: {exc}") from exc
    return np.frombuffer(done.stdout, dtype=np.float32)


def _model_file(engine_name: str) -> Path:
    """The pinned GGUF in the HF cache, downloaded on first use and checked."""
    _, repo, revision, filename, sha256 = MODELS[engine_name]
    try:
        from huggingface_hub import hf_hub_download  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ToolFailureError("huggingface_hub is not installed") from exc
    try:
        path = Path(hf_hub_download(repo, filename, revision=revision))
    except OSError as exc:
        raise TransientNetworkError(f"failed to download {repo}/{filename}: {exc}") from exc
    with path.open("rb") as handle:
        digest = hashlib.file_digest(handle, "sha256").hexdigest()
    if digest != sha256:
        raise ToolFailureError(f"{filename} does not match its pinned sha256")
    return path


def _import_crispasr() -> Any:
    try:
        import crispasr  # type: ignore[import-not-found]
    except (ImportError, OSError) as exc:
        raise ToolFailureError("crispasr is not installed; install requirements.whisper.txt") from exc
    return crispasr


def _crispasr_version() -> str:
    try:
        return metadata.version("crispasr")
    except metadata.PackageNotFoundError:
        return "unknown"
