"""channels.handle: match a channel's @handle in search

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-15

Issue #468 (follow-up to #455). ``GET /search`` also returns a video whose
channel's ``@handle`` matches the query.

* ``channels.handle TEXT NULL``: no default, no index (search reads
  ``search_docs.fts``) and **no UNIQUE** (a handle can move between channels, and a
  violation would fail the whole ``channel_info`` ``UPDATE`` and lose the logo, count
  and title with it). ``channels_handle_shape_check`` keeps the shape sane: NULL, or 2
  to 61 characters, starting with ``@`` and trimmed. The strict shape is
  ``common.youtube_refs.normalise_handle``, applied before every write.
* ``refresh_search_doc`` is the 0029 function plus
  ``setweight(to_tsvector('english', coalesce(c.handle, '')), 'B')``. B is shared
  with the display name and the TL;DR (only four labels exist, ``RANK_WEIGHTS`` is
  unchanged). The handle is never part of ``analysis_text``. ``handle`` is a plain
  column, so unlike the display name there is no second copy of a rule to drift.
* ``channels_search_docs_trg`` is dropped and recreated ``AFTER UPDATE OF title,
  custom_title, handle`` with ``OLD.handle IS DISTINCT FROM NEW.handle`` added to
  the ``WHEN`` clause. ``channels_search_docs_sync()`` is unchanged: it locks the
  channel's videos ``FOR KEY SHARE`` in ``video_id`` order (the channel row is held
  by the ``UPDATE``), so the lock order of 0029 holds and no new lock is taken.
* ``upgrade()`` rebuilds every ``search_docs`` row so the new function is in force.
  Nothing is copied: the column starts NULL, and each followed channel gets its
  handle at its next ``channel_info`` turn (within about a day).
* ``downgrade()`` restores the 0029 trigger and function first, drops the column
  last (so no function or trigger ever names a missing column), and rebuilds every row.

Deploy order matters (unlike 0029). The new planner and API need ``handle``: on a
database still at 0029 the planner's ``UPDATE`` fails with "column does not exist"
(every channel logs ``channel_info.write_failed``) and ``GET /search`` answers 500.
So apply 0030 before the new images serve traffic. ``docker compose up`` does this
(the ``migrate`` one-shot gates ``api``, ``planner``, ``analyzer`` and ``transcriber``).
The other direction is safe: the old API and planner on a 0030 database never name
the column, and the old API reports a handle-only hit under ``"analysis"`` with no
excerpt. Downgrade to 0029 is supported only with the old images running.

Raw SQL through ``op.execute`` (convention set by #7). Runs only as the
standalone ``migrate`` command (``docker compose run --rm migrate``).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0030"
down_revision: str | None = "0029"
branch_labels: Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: ``display_name_sql('c')`` of ``common.repo.channels`` (#449), copied because SQL
#: cannot call Python; ``tests/migrations/test_search_channel_name.py`` fails on drift.
DISPLAY_NAME = "COALESCE(c.custom_title, c.title)"

# Identical to 0029's function (so the downgrade restores it byte for byte) except
# that ``{channel_term}`` also carries the handle.
_FUNCTION = """
CREATE OR REPLACE FUNCTION refresh_search_doc(vid TEXT) RETURNS void LANGUAGE plpgsql AS
$$
DECLARE
    a_id BIGINT;
BEGIN
    SELECT id INTO a_id FROM analyses
    WHERE video_id = vid ORDER BY created_at DESC, id DESC LIMIT 1;

    INSERT INTO search_docs (video_id, fts, analysis_text, updated_at)
    SELECT v.video_id,
           setweight(to_tsvector('english', coalesce(v.title, '')), 'A')
           {channel_term}
           || setweight(to_tsvector('english', coalesce(
                  (SELECT tldr FROM analyses WHERE id = a_id), '')), 'B')
           || setweight(to_tsvector('english', coalesce(
                  (SELECT string_agg(
                              coalesce(title, '') || ' ' || coalesce(summary, ''),
                              ' ' ORDER BY seq, id)
                   FROM topics WHERE analysis_id = a_id), '')), 'C')
           || setweight(to_tsvector('english', coalesce(
                  (SELECT string_agg(text, ' ' ORDER BY id)
                   FROM claims WHERE analysis_id = a_id), '')), 'C')
           || setweight(to_tsvector('english', coalesce(v.description, '')), 'C')
           || coalesce(
                  (SELECT t.fts FROM transcripts t WHERE t.video_id = vid
                   ORDER BY transcript_rank(t.source), t.id LIMIT 1),
                  to_tsvector('english', '')),
           concat_ws(E'\\n',
                  (SELECT tldr FROM analyses WHERE id = a_id),
                  (SELECT string_agg(
                              coalesce(title, '') || ' ' || coalesce(summary, ''),
                              E'\\n' ORDER BY seq, id)
                   FROM topics WHERE analysis_id = a_id),
                  (SELECT string_agg(text, E'\\n' ORDER BY id)
                   FROM claims WHERE analysis_id = a_id),
                  v.description),
           now()
    FROM videos v LEFT JOIN channels c ON c.channel_id = v.channel_id
    WHERE v.video_id = vid
    ON CONFLICT (video_id) DO UPDATE
        SET fts = EXCLUDED.fts, analysis_text = EXCLUDED.analysis_text,
            updated_at = EXCLUDED.updated_at;
END
$$
"""
_NAME_TERM = f"|| setweight(to_tsvector('english', coalesce({DISPLAY_NAME}, '')), 'B')"
_HANDLE_TERM = "|| setweight(to_tsvector('english', coalesce(c.handle, '')), 'B')"

_TRIGGER = """
CREATE TRIGGER channels_search_docs_trg
    AFTER UPDATE OF {columns} ON channels
    FOR EACH ROW
    WHEN ({when})
    EXECUTE FUNCTION channels_search_docs_sync()
"""
_TITLE_WHEN = (
    "OLD.title IS DISTINCT FROM NEW.title OR OLD.custom_title IS DISTINCT FROM NEW.custom_title"
)


def _function(*terms: str) -> str:
    return _FUNCTION.format(channel_term="\n           ".join(terms))


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE channels
            ADD COLUMN handle TEXT NULL,
            ADD CONSTRAINT channels_handle_shape_check
                CHECK (handle IS NULL OR (char_length(handle) BETWEEN 2 AND 61
                                          AND left(handle, 1) = '@'
                                          AND handle = btrim(handle)))
        """
    )
    op.execute(_function(_NAME_TERM, _HANDLE_TERM))
    op.execute("DROP TRIGGER channels_search_docs_trg ON channels")
    op.execute(
        _TRIGGER.format(
            columns="title, custom_title, handle",
            when=f"{_TITLE_WHEN}\n          OR OLD.handle IS DISTINCT FROM NEW.handle",
        )
    )
    op.execute("SELECT refresh_search_doc(video_id) FROM videos")


def downgrade() -> None:
    op.execute("DROP TRIGGER channels_search_docs_trg ON channels")
    op.execute(_TRIGGER.format(columns="title, custom_title", when=_TITLE_WHEN))
    op.execute(_function(_NAME_TERM))
    op.execute("ALTER TABLE channels DROP COLUMN handle")
    op.execute("SELECT refresh_search_doc(video_id) FROM videos")
