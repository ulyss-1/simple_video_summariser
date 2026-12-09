"""The Cohere adapter (issue #442) with a fake ``crispasr``: no model, ffmpeg or numpy."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from adapters.transcription import cohere
from adapters.transcription.faster_whisper_child import run_request
from common.config import get_settings
from common.errors import ToolFailureError
from common.models import AudioRef

SR = cohere.SAMPLE_RATE
AUDIO = AudioRef("ab/abcdefghijk.opus", 4, 70.0)


@dataclass
class Word:
    text: str
    start: float | None
    end: float | None


@dataclass
class Raw:
    text: str
    start: float
    end: float
    words: list[Word] = field(default_factory=list)


@pytest.fixture(autouse=True)
def clean_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@h/db")
    monkeypatch.setenv("AUDIO_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def install(
    monkeypatch: pytest.MonkeyPatch, *, seconds: float = 70.0, error: Exception | None = None
) -> list[dict[str, Any]]:
    """Fake crispasr, model file and decoded audio; returns the transcribe calls."""
    calls: list[dict[str, Any]] = []

    class Session:
        def __init__(self, path: str, n_threads: int) -> None:
            self.n_threads = n_threads

        def transcribe(self, pcm: range, *, language: str) -> list[Raw]:
            if error is not None:
                raise error
            calls.append({"samples": len(pcm), "language": language})
            return [Raw("Hello there.", 0.0, 3.0, [Word("Hello", 0.5, 1.0), Word("there.", 1.0, 3.0)])]

    module = ModuleType("crispasr")
    module.Session = Session  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "crispasr", module)
    monkeypatch.setattr(cohere, "_model_file", lambda name: Path("model.gguf"))
    monkeypatch.setattr(cohere, "_decode", lambda path: range(int(seconds * SR)))
    monkeypatch.setattr(cohere, "_frame_energy", lambda pcm, frame: [1.0] * (len(pcm) // frame))
    return calls


@pytest.mark.parametrize("seconds", [0.0, 5.0, 30.0, 30.1, 70.0, 125.0])
def test_windows_cover_the_audio_in_pieces_of_at_most_30_seconds(
    monkeypatch: pytest.MonkeyPatch, seconds: float
) -> None:
    install(monkeypatch)
    pcm = range(int(seconds * SR))

    pieces = list(cohere.windows(pcm))

    assert [first for first, _ in pieces[1:]] == [last for _, last in pieces[:-1]]
    assert all(0 < last - first <= 30 * SR for first, last in pieces)
    assert sum(last - first for first, last in pieces) == len(pcm)


def test_a_window_is_cut_at_the_quietest_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        cohere, "_frame_energy", lambda pcm, frame: [0.0 if i == 10 else 1.0 for i in range(len(pcm) // frame)]
    )

    first, _ = list(cohere.windows(range(40 * SR)))

    # Frame 10 of the 20-30 s stretch is 22.0-22.2 s.
    assert first == (0, int(22.1 * SR))


def test_words_become_segments_split_at_sentences_gaps_and_length() -> None:
    words = [(0.0, 1.0, "One"), (1.0, 2.5, "two."), (2.5, 3.0, "Three"), (5.0, 6.0, "four")]
    words += [(6.0 + i, 7.0 + i, "w") for i in range(20)]

    segments = list(cohere.segments_from_words(words))

    assert [s.text for s in segments[:2]] == ["One two.", "Three"]
    assert (segments[0].start, segments[0].end) == (0.0, 2.5)
    assert segments[2].text.startswith("four")
    assert all(s.end - s.start <= 15.0 for s in segments)


def test_transcribe_offsets_each_window_asks_for_english_and_reports_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = install(monkeypatch)
    done: list[float] = []

    result = cohere.CohereTranscriber("cohere-nano", 3).transcribe(
        AUDIO, language="en-US", on_progress=done.append
    )

    assert {call["language"] for call in calls} == {"en"}
    assert result.language == "en"
    assert len(result.segments) == len(calls) == len(done) > 1
    assert done[-1] == 70.0
    assert result.segments[1].start > 20.0
    assert result.engine_meta["model"] == "cohere-transcribe-2.0-nano"
    assert result.engine_meta["compute_type"] == "q8_0"


def test_a_runtime_error_is_a_tool_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, error=RuntimeError("bad"))

    with pytest.raises(ToolFailureError, match="bad"):
        cohere.CohereTranscriber("cohere-2b", 3).transcribe(AUDIO)


def test_a_missing_runtime_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "crispasr", None)

    with pytest.raises(ToolFailureError, match="requirements.whisper.txt"):
        cohere.CohereTranscriber("cohere-nano", 3).check_available()


def test_an_unknown_engine_name_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown"):
        cohere.CohereTranscriber("whisper", 3)


def test_the_child_builds_the_cohere_transcriber_for_its_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install(monkeypatch)
    sent: list[dict[str, Any]] = []

    run_request(
        {
            "engine": "cohere",
            "model": "cohere-nano",
            "compute_type": "q8_0",
            "threads": 3,
            "audio": {"rel_path": AUDIO.rel_path, "bytes": 4, "duration_sec": 70.0},
            "language": "en",
        },
        sent.append,
    )

    assert sent[-1]["type"] == "done"
    assert sent[-1]["engine_meta"]["engine"] == "crispasr"
    assert [m["type"] for m in sent[:-1]] == ["progress"] * (len(sent) - 1)
