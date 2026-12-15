"""Migration ``0030_channel_handle`` (issue #468)."""

from __future__ import annotations

from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from common.config import get_settings

REPO_ROOT = Path(__file__).resolve().parents[2]
integration = pytest.mark.integration
CH = "UC" + "h" * 22
Conn = psycopg.Connection[tuple[object, ...]]


def _config_for(dsn: str, monkeypatch: pytest.MonkeyPatch) -> Config:
    monkeypatch.setenv("DATABASE_URL", dsn)
    get_settings.cache_clear()
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    return config


def _matches(conn: Conn, word: str) -> list[str]:
    rows = conn.execute(
        "SELECT video_id FROM search_docs WHERE fts @@ plainto_tsquery('english', %s)"
        " ORDER BY video_id",
        (word,),
    ).fetchall()
    return [str(r[0]) for r in rows]


def _trigger_def(conn: Conn, name: str) -> str | None:
    row = conn.execute(
        "SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE tgname = %s", (name,)
    ).fetchone()
    return None if row is None else str(row[0])


def _fts(conn: Conn, video_id: str) -> str:
    found = conn.execute(
        "SELECT fts::text FROM search_docs WHERE video_id = %s", (video_id,)
    ).fetchone()
    assert found is not None
    return str(found[0])


def test_0030_is_chained_to_0029() -> None:
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(REPO_ROOT / "migrations"))

    revision = ScriptDirectory.from_config(config).get_revision("0030")

    assert revision is not None
    assert revision.down_revision == "0029"


@integration
def test_the_column_is_plain_and_the_check_guards_its_shape(
    postgres_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    command.upgrade(_config_for(postgres_dsn, monkeypatch), "0030")
    with psycopg.connect(postgres_dsn) as conn:
        column = conn.execute(
            "SELECT data_type, is_nullable, column_default FROM information_schema.columns"
            " WHERE table_name = 'channels' AND column_name = 'handle'"
        ).fetchone()
        assert column == ("text", "YES", None)
        indexes = conn.execute(
            "SELECT indexdef FROM pg_indexes WHERE tablename = 'channels'"
            " AND indexdef ILIKE '%handle%'"
        ).fetchall()
        assert indexes == []
        uniques = conn.execute(
            "SELECT conname FROM pg_constraint WHERE conrelid = 'channels'::regclass"
            " AND contype IN ('u', 'p') AND pg_get_constraintdef(oid) ILIKE '%handle%'"
        ).fetchall()
        assert uniques == []
        for good in (None, "@ab", "@BusinessWithBrian"):
            conn.execute("INSERT INTO channels (channel_id, handle) VALUES (%s, %s)", (CH, good))
            conn.execute("DELETE FROM channels WHERE channel_id = %s", (CH,))
        conn.commit()
        for bad in ("", "@", "veritasium", " @a", "@" + "x" * 61):
            with pytest.raises(psycopg.errors.CheckViolation):
                conn.execute("INSERT INTO channels (channel_id, handle) VALUES (%s, %s)", (CH, bad))
            conn.rollback()


@integration
def test_upgrade_rebuilds_every_search_doc_and_keeps_the_names(
    postgres_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config_for(postgres_dsn, monkeypatch)
    command.upgrade(config, "0029")
    with psycopg.connect(postgres_dsn) as conn:
        conn.execute("INSERT INTO channels (channel_id, title) VALUES (%s, 'Acme Labs')", (CH,))
        conn.execute(
            "INSERT INTO videos (video_id, channel_id, title) VALUES"
            " ('mig468vid01', %s, 'Plain'), ('mig468vid02', %s, 'Plain'),"
            " ('mig468nochn', NULL, 'Plain')",
            (CH, CH),
        )
        conn.execute("UPDATE search_docs SET fts = ''::tsvector WHERE video_id = 'mig468vid02'")
        conn.commit()
        assert _matches(conn, "acme") == ["mig468vid01"]
        before = conn.execute("SELECT count(*) FROM search_docs").fetchone()

    command.upgrade(config, "0030")

    with psycopg.connect(postgres_dsn) as conn:
        assert conn.execute("SELECT count(*) FROM search_docs").fetchone() == before
        assert _matches(conn, "acme") == ["mig468vid01", "mig468vid02"]
        assert _matches(conn, "plain") == ["mig468nochn", "mig468vid01", "mig468vid02"]
        assert conn.execute("SELECT count(*) FROM channels WHERE handle IS NOT NULL").fetchone() == (
            0,
        )


@integration
def test_a_handle_is_indexed_at_weight_b_and_never_in_the_analysis_text(
    postgres_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    command.upgrade(_config_for(postgres_dsn, monkeypatch), "0030")
    with psycopg.connect(postgres_dsn) as conn:
        conn.execute("INSERT INTO channels (channel_id, title) VALUES (%s, NULL)", (CH,))
        conn.execute(
            "INSERT INTO videos (video_id, channel_id, title) VALUES"
            " ('mig468vid01', %s, NULL), ('mig468nochn', NULL, NULL)",
            (CH,),
        )
        assert _fts(conn, "mig468vid01") == ""

        conn.execute("UPDATE channels SET handle = '@Acme.Labs' WHERE channel_id = %s", (CH,))
        assert _fts(conn, "mig468vid01") == "'acme.labs':1B"
        assert _matches(conn, "acme.labs") == ["mig468vid01"]
        text = conn.execute(
            "SELECT analysis_text FROM search_docs WHERE video_id = 'mig468vid01'"
        ).fetchone()
        assert text == ("",)

        conn.execute("UPDATE channels SET handle = '@the' WHERE channel_id = %s", (CH,))
        assert _fts(conn, "mig468vid01") == ""

        conn.execute("UPDATE channels SET handle = '@Acme.Labs' WHERE channel_id = %s", (CH,))
        conn.execute("UPDATE channels SET handle = NULL WHERE channel_id = %s", (CH,))
        assert _matches(conn, "acme.labs") == []
        assert _fts(conn, "mig468nochn") == ""


@integration
def test_the_trigger_fires_on_a_real_handle_change_only(
    postgres_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    command.upgrade(_config_for(postgres_dsn, monkeypatch), "0030")
    with psycopg.connect(postgres_dsn) as conn:
        trigger = _trigger_def(conn, "channels_search_docs_trg")
        assert trigger is not None
        assert "UPDATE OF title, custom_title, handle ON public.channels" in trigger
        assert "old.handle IS DISTINCT FROM new.handle" in trigger
        conn.execute("INSERT INTO channels (channel_id, title) VALUES (%s, 'Old Name')", (CH,))
        conn.execute(
            "INSERT INTO videos (video_id, channel_id, title) VALUES ('mig468trg01', %s, 'P')",
            (CH,),
        )
        conn.execute("UPDATE channels SET handle = '@First' WHERE channel_id = %s", (CH,))
        conn.commit()

        before = conn.execute("SELECT updated_at FROM search_docs").fetchall()
        conn.commit()  # now() is the transaction start: compare across transactions
        conn.execute("UPDATE channels SET handle = '@First' WHERE channel_id = %s", (CH,))
        conn.commit()
        assert conn.execute("SELECT updated_at FROM search_docs").fetchall() == before

        conn.execute(
            "UPDATE channels SET title = 'New Name', handle = '@Second' WHERE channel_id = %s",
            (CH,),
        )
        fts = _fts(conn, "mig468trg01")
        assert "'second'" in fts and "'new'" in fts and "'first'" not in fts
        assert "'old'" not in fts

        conn.execute(
            "INSERT INTO videos (video_id, channel_id, title) VALUES ('mig468late1', NULL, 'P')"
        )
        assert _matches(conn, "second") == ["mig468trg01"]
        conn.execute("UPDATE videos SET channel_id = %s WHERE video_id = 'mig468late1'", (CH,))
        assert _matches(conn, "second") == ["mig468late1", "mig468trg01"]


@integration
def test_downgrade_restores_0029_and_the_cycle_is_repeatable(
    postgres_dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config_for(postgres_dsn, monkeypatch)
    command.upgrade(config, "0029")
    with psycopg.connect(postgres_dsn) as conn:
        trigger_0029 = _trigger_def(conn, "channels_search_docs_trg")
        function_0029 = conn.execute(
            "SELECT prosrc FROM pg_proc WHERE proname = 'refresh_search_doc'"
        ).fetchone()
        conn.execute("INSERT INTO channels (channel_id, title) VALUES (%s, 'Acme Labs')", (CH,))
        conn.execute(
            "INSERT INTO videos (video_id, channel_id, title) VALUES ('mig468vid01', %s, 'Plain')",
            (CH,),
        )
        conn.commit()

    command.upgrade(config, "0030")
    with psycopg.connect(postgres_dsn) as conn:
        conn.execute("UPDATE channels SET handle = '@Zebra' WHERE channel_id = %s", (CH,))
        conn.commit()
        assert _matches(conn, "zebra") == ["mig468vid01"]

    command.downgrade(config, "0029")
    with psycopg.connect(postgres_dsn) as conn:
        assert _trigger_def(conn, "channels_search_docs_trg") == trigger_0029
        assert (
            conn.execute(
                "SELECT prosrc FROM pg_proc WHERE proname = 'refresh_search_doc'"
            ).fetchone()
            == function_0029
        )
        assert conn.execute(
            "SELECT count(*) FROM information_schema.columns"
            " WHERE table_name = 'channels' AND column_name = 'handle'"
        ).fetchone() == (0,)
        assert _matches(conn, "zebra") == []
        assert _matches(conn, "acme") == ["mig468vid01"]

    command.upgrade(config, "0030")
    with psycopg.connect(postgres_dsn) as conn:
        assert _matches(conn, "acme") == ["mig468vid01"]
        conn.execute("UPDATE channels SET handle = '@Zebra' WHERE channel_id = %s", (CH,))
        assert _matches(conn, "zebra") == ["mig468vid01"]
