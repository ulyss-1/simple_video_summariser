"""A source-level pin for #449: only the rename function writes ``channels.custom_title``."""

from __future__ import annotations

import re
from pathlib import Path


def test_no_update_of_channels_outside_the_rename_function_mentions_custom_title() -> None:
    """A source-level pin: a future title-refresh writes ``title`` and never ``custom_title``."""
    root = Path(__file__).resolve().parents[3]
    offenders: list[str] = []
    renames = 0
    for package in ("common", "services", "adapters"):
        for path in sorted((root / package).rglob("*.py")):
            text = path.read_text()
            for match in re.finditer(r"UPDATE channels\b", text):
                end = text.find('"', match.end())
                statement = text[match.start() : end]
                if "custom_title" not in statement:
                    continue
                if path.name == "channels.py" and "custom_title = %(name)s" in statement:
                    renames += 1
                else:
                    offenders.append(f"{path.relative_to(root)}: {statement[:60]!r}")
    assert offenders == []
    assert renames == 1
