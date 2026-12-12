"""CHANNEL_INFO_INTERVAL_SEC (issue #446)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from common.config import Settings

DB = "postgresql://u:p@h/db"
ROOT = Path(__file__).resolve().parents[2]


def test_the_default_is_five_minutes() -> None:
    assert Settings(DATABASE_URL=DB).CHANNEL_INFO_INTERVAL_SEC == 300  # type: ignore[arg-type]


def test_it_can_be_set_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHANNEL_INFO_INTERVAL_SEC", "20")

    assert Settings(DATABASE_URL=DB).CHANNEL_INFO_INTERVAL_SEC == 20  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [0, -1, "abc", "", 1.5])
def test_zero_negative_and_non_integer_values_are_rejected(bad: Any) -> None:
    with pytest.raises(ValidationError) as info:
        Settings(DATABASE_URL=DB, CHANNEL_INFO_INTERVAL_SEC=bad)  # type: ignore[arg-type]

    assert "CHANNEL_INFO_INTERVAL_SEC" in str(info.value)


def test_it_is_documented_in_the_architecture_config_table() -> None:
    text = (ROOT / "_docs" / "architecture.md").read_text("utf-8")

    assert "| `CHANNEL_INFO_INTERVAL_SEC` | `300` | planner" in text


def test_compose_passes_it_to_the_planner() -> None:
    text = (ROOT / "compose.yml").read_text("utf-8")
    planner = text.split("\n  planner:\n", 1)[1].split("\n  analyzer:", 1)[0]

    assert "CHANNEL_INFO_INTERVAL_SEC: ${CHANNEL_INFO_INTERVAL_SEC:-300}" in planner
