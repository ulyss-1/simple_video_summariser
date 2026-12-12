"""Migration ``0028_channel_custom_title`` (issue #449)."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config

from common.config import get_settings

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]
SEEDED = "UCbta0n8i6Rljh0obO7HzG9A"


def _config(dsn: str, monkeypatch: pytest.MonkeyPatch) -> Config:
    monkeypatch.setenv("DATABASE_URL", dsn)
    get_settings.cache_clear()
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    return config


def _columns(dsn: str) -> list[str]:
    with psycopg.connect(dsn) as conn:
        rows = conn.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'channels' ORDER BY ordinal_position"
        ).fetchall()
    return [r[0] for r in rows]


def test_upgrade_from_0027_adds_a_null_column_and_keeps_rows(
    postgres_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(postgres_dsn, monkeypatch)
    command.upgrade(config, "0027")
    before = _columns(postgres_dsn)

    command.upgrade(config, "0028")

    assert _columns(postgres_dsn) == [*before, "custom_title"]
    with psycopg.connect(postgres_dsn) as conn:
        assert conn.execute(
            "SELECT custom_title FROM channels WHERE channel_id = %s", (SEEDED,)
        ).fetchone() == (None,)
        assert conn.execute("SELECT count(*) FROM channels").fetchone() == (5,)
        assert conn.execute(
            "SELECT count(*) FROM channels WHERE custom_title IS NOT NULL"
        ).fetchone() == (0,)


def test_downgrade_to_0027_drops_the_column_and_keeps_rows(
    postgres_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(postgres_dsn, monkeypatch)
    command.upgrade(config, "0027")
    before = _columns(postgres_dsn)
    command.upgrade(config, "0028")

    command.downgrade(config, "0027")

    assert _columns(postgres_dsn) == before
    assert "custom_title" not in _columns(postgres_dsn)
    with psycopg.connect(postgres_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM channels").fetchone() == (5,)


def test_head_then_base_still_passes(postgres_dsn: str, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config(postgres_dsn, monkeypatch)

    command.upgrade(config, "head")
    command.downgrade(config, "base")


@pytest.mark.parametrize("value", ["", "   ", "x" * 101])
def test_the_checks_refuse_a_blank_or_overlong_name(head_dsn: str, value: str) -> None:
    with psycopg.connect(head_dsn, autocommit=True) as conn:
        conn.execute("INSERT INTO channels (channel_id) VALUES ('UCx')")
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("UPDATE channels SET custom_title = %s WHERE channel_id = 'UCx'", (value,))


@pytest.mark.parametrize("value", [None, "x", "é" * 100, " padded "])
def test_the_checks_accept_a_name_at_the_cap_and_null(head_dsn: str, value: str | None) -> None:
    with psycopg.connect(head_dsn, autocommit=True) as conn:
        conn.execute("INSERT INTO channels (channel_id) VALUES ('UCx')")
        conn.execute("UPDATE channels SET custom_title = %s WHERE channel_id = 'UCx'", (value,))
        assert conn.execute(
            "SELECT custom_title FROM channels WHERE channel_id = 'UCx'"
        ).fetchone() == (value,)
