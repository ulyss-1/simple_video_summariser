"""Migration ``0029_search_channel_name`` (issue #455)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from common.config import get_settings
from common.repo.channels import display_name_sql

REPO_ROOT = Path(__file__).resolve().parents[2]
integration = pytest.mark.integration
CH = "UC" + "m" * 22


def _config_for(dsn: str, monkeypatch: pytest.MonkeyPatch) -> Config:
    monkeypatch.setenv("DATABASE_URL", dsn)
    get_settings.cache_clear()
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    return config


def _matches(conn: psycopg.Connection[tuple[object, ...]], word: str) -> list[str]:
    rows = conn.execute(
        "SELECT video_id FROM search_docs WHERE fts @@ plainto_tsquery('english', %s)"
        " ORDER BY video_id",
        (word,),
    ).fetchall()
    return [str(r[0]) for r in rows]


def _trigger_def(conn: psycopg.Connection[tuple[object, ...]], name: str) -> str | None:
    row = conn.execute(
        "SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE tgname = %s", (name,)
    ).fetchone()
    return None if row is None else str(row[0])


def test_0029_is_chained_to_0028() -> None:
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(REPO_ROOT / "migrations"))

    revision = ScriptDirectory.from_config(config).get_revision("0029")

    assert revision is not None
    assert revision.down_revision == "0028"


def test_the_sql_display_name_is_the_one_display_name_sql_builds() -> None:
    path = REPO_ROOT / "migrations" / "versions" / "0029_search_channel_name.py"
    spec = importlib.util.spec_from_file_location("migration_0029", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module.DISPLAY_NAME == display_name_sql("c")


@integration
def test_upgrade_backfills_channel_names_and_downgrade_removes_them(
    postgres_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config_for(postgres_dsn, monkeypatch)
    command.upgrade(config, "0028")
    with psycopg.connect(postgres_dsn) as conn:
        conn.execute("INSERT INTO channels (channel_id, title) VALUES (%s, 'Acme Labs')", (CH,))
        conn.execute(
            "INSERT INTO videos (video_id, channel_id, title)"
            " VALUES ('mig455vid01', %s, 'Plain'), ('mig455vid02', %s, 'Plain')",
            (CH, CH),
        )
        conn.commit()
        assert _matches(conn, "acme") == []

    command.upgrade(config, "0029")

    with psycopg.connect(postgres_dsn) as conn:
        assert _matches(conn, "acme") == ["mig455vid01", "mig455vid02"]
        doc = conn.execute(
            "SELECT fts::text, analysis_text FROM search_docs WHERE video_id = 'mig455vid01'"
        ).fetchone()
        assert doc is not None and "'acm':2B" in doc[0]
        assert doc[1] == ""  # the name is never part of analysis_text
        channels_trigger = _trigger_def(conn, "channels_search_docs_trg")
        assert channels_trigger is not None
        assert "UPDATE OF title, custom_title ON public.channels" in channels_trigger
        assert "IS DISTINCT FROM" in channels_trigger
        videos_trigger = _trigger_def(conn, "videos_search_docs_trg")
        assert videos_trigger is not None and "title, description, channel_id" in videos_trigger

    command.downgrade(config, "0028")

    with psycopg.connect(postgres_dsn) as conn:
        assert _matches(conn, "acme") == []
        assert _matches(conn, "plain") == ["mig455vid01", "mig455vid02"]
        assert _trigger_def(conn, "channels_search_docs_trg") is None
        trigger = _trigger_def(conn, "videos_search_docs_trg")
        assert trigger is not None and "channel_id" not in trigger
        gone = conn.execute(
            "SELECT count(*) FROM pg_proc WHERE proname = 'channels_search_docs_sync'"
        ).fetchone()
        assert gone == (0,)

    command.upgrade(config, "0029")
    with psycopg.connect(postgres_dsn) as conn:
        assert _matches(conn, "acme") == ["mig455vid01", "mig455vid02"]


@integration
def test_missing_or_lexeme_free_names_still_get_a_search_doc(
    postgres_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config_for(postgres_dsn, monkeypatch)
    command.upgrade(config, "0028")
    other = "UC" + "n" * 22
    third = "UC" + "o" * 22
    with psycopg.connect(postgres_dsn) as conn:
        conn.execute(
            "INSERT INTO channels (channel_id, title) VALUES (%s, NULL), (%s, '!!!')",
            (other, third),
        )
        conn.execute(
            "INSERT INTO videos (video_id, channel_id, title) VALUES"
            " ('mig455nochn', NULL, 'Plain'), ('mig455null1', %s, 'Plain'),"
            " ('mig455bang1', %s, 'Plain')",
            (other, third),
        )
        conn.commit()

    command.upgrade(config, "0029")

    with psycopg.connect(postgres_dsn) as conn:
        assert _matches(conn, "plain") == ["mig455bang1", "mig455nochn", "mig455null1"]


@integration
def test_the_triggers_follow_a_rename_a_no_op_and_a_late_channel(
    postgres_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    command.upgrade(_config_for(postgres_dsn, monkeypatch), "0029")
    with psycopg.connect(postgres_dsn) as conn:
        conn.execute("INSERT INTO channels (channel_id, title) VALUES (%s, NULL)", (CH,))
        conn.execute(
            "INSERT INTO videos (video_id, channel_id, title) VALUES ('mig455trg01', NULL, 'Plain')"
        )
        assert _matches(conn, "acme") == []

        conn.execute("UPDATE videos SET channel_id = %s WHERE video_id = 'mig455trg01'", (CH,))
        conn.execute("UPDATE channels SET title = 'Acme Labs' WHERE channel_id = %s", (CH,))
        assert _matches(conn, "acme") == ["mig455trg01"]

        conn.commit()  # now() is the transaction start: compare across transactions
        before = conn.execute("SELECT updated_at FROM search_docs").fetchall()
        conn.commit()
        conn.execute("UPDATE channels SET title = 'Acme Labs' WHERE channel_id = %s", (CH,))
        assert conn.execute("SELECT updated_at FROM search_docs").fetchall() == before
