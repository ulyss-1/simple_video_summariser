"""Migration ``0027_channel_info`` (issue #446)."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config

from common.config import get_settings

pytestmark = pytest.mark.integration

REPO_ROOT = Path(__file__).resolve().parents[2]
NEW = (
    "logo_image", "logo_content_type", "logo_fetched_at", "youtube_video_count",
    "youtube_checked_at", "info_attempted_at",
)  # fmt: skip
SEEDED = "UCbta0n8i6Rljh0obO7HzG9A"
NOW = "2026-12-01T00:00:00Z"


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


def test_upgrade_from_0026_keeps_seeded_rows_valid_with_all_six_columns_null(
    postgres_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(postgres_dsn, monkeypatch)
    command.upgrade(config, "0026")
    before = _columns(postgres_dsn)

    command.upgrade(config, "0027")

    assert _columns(postgres_dsn) == before + list(NEW)
    with psycopg.connect(postgres_dsn) as conn:
        row = conn.execute(
            f"SELECT {', '.join(NEW)} FROM channels WHERE channel_id = %s", (SEEDED,)
        ).fetchone()
        assert row == (None,) * 6
        assert conn.execute("SELECT count(*) FROM channels").fetchone() == (5,)


def test_downgrade_to_0026_drops_only_the_six_columns_and_keeps_rows(
    postgres_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(postgres_dsn, monkeypatch)
    command.upgrade(config, "0026")
    before = _columns(postgres_dsn)
    with psycopg.connect(postgres_dsn) as conn:
        titles = conn.execute("SELECT channel_id, title FROM channels ORDER BY 1").fetchall()
    command.upgrade(config, "0027")

    command.downgrade(config, "0026")

    assert _columns(postgres_dsn) == before
    with psycopg.connect(postgres_dsn) as conn:
        assert conn.execute("SELECT channel_id, title FROM channels ORDER BY 1").fetchall() == titles


def test_head_then_base_still_passes(postgres_dsn: str, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config(postgres_dsn, monkeypatch)

    command.upgrade(config, "head")
    command.downgrade(config, "base")


@pytest.mark.parametrize(
    "assignment",
    [
        "logo_image = '\\xffd8ff', logo_fetched_at = now()",  # image without a type
        "logo_content_type = 'image/png', logo_fetched_at = now()",  # type without an image
        "logo_image = '\\x00', logo_content_type = 'image/png'",  # image without fetched_at
        "logo_image = '\\x00', logo_content_type = 'image/svg+xml', logo_fetched_at = now()",
        "logo_image = '\\x00', logo_content_type = 'text/html', logo_fetched_at = now()",
        "youtube_video_count = 3",  # count without a check time
        "youtube_checked_at = now()",  # check time without a count
        "youtube_video_count = -1, youtube_checked_at = now()",
    ],
)
def test_the_checks_refuse_a_bad_row(head_dsn: str, assignment: str) -> None:
    with psycopg.connect(head_dsn, autocommit=True) as conn:
        conn.execute("INSERT INTO channels (channel_id) VALUES ('UCx')")
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(f"UPDATE channels SET {assignment} WHERE channel_id = 'UCx'")


def test_the_checks_accept_a_complete_row_and_the_size_cap_is_exact(head_dsn: str) -> None:
    with psycopg.connect(head_dsn, autocommit=True) as conn:
        conn.execute("INSERT INTO channels (channel_id) VALUES ('UCx')")
        sql = (
            "UPDATE channels SET logo_image = %s, logo_content_type = 'image/webp',"
            " logo_fetched_at = %s, youtube_video_count = 0, youtube_checked_at = %s"
            " WHERE channel_id = 'UCx'"
        )
        conn.execute(sql, (b"x" * 102400, NOW, NOW))
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(sql, (b"x" * 102401, NOW, NOW))
