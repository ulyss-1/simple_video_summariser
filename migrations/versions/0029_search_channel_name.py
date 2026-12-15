"""search_docs: also match the channel's display name

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-15

Issue #455. The channel's display name joins the materialised search vector
(``search_docs.fts``), so ``GET /search`` returns a video whose channel name
matches the query.

* ``refresh_search_doc`` adds ``setweight(to_tsvector('english', <display name>), 'B')``
  (the 0022 function otherwise). Only four weight labels exist and all are taken,
  so the name shares B with the TL;DR; ``RANK_WEIGHTS`` is unchanged. The name is
  never part of ``analysis_text``. The display name is ``COALESCE(custom_title, title)``
  of the video's channel, the rule ``common.repo.channels.display_name_sql`` owns
  (#449). A SQL function cannot call Python, so the rule is written once here, and
  a test fails if it drifts from ``display_name_sql``. A NULL name or a video with
  no channel adds nothing.
* ``channels_search_docs_trg``: ``AFTER UPDATE OF title, custom_title`` with a
  ``WHEN`` clause on either value really changing, so the planner's daily title
  refresh (#446) writes nothing when the title is unchanged. It runs
  ``channels_search_docs_sync()`` in the same transaction as the ``UPDATE``: the
  function locks the channel's videos ``FOR KEY SHARE`` in ``video_id`` order (the
  channel row is already locked by the ``UPDATE``, so the lock order of
  architecture.md section 4 holds) and refreshes the ones it locked. A video
  deleted concurrently is skipped, so the upsert never meets a missing parent.
  Deleting a channel deletes its videos first and their ``search_docs`` rows
  cascade, so nothing needs cleaning up.
* ``videos_search_docs_trg`` now also fires on ``UPDATE OF channel_id`` (a stub
  video that gets its channel later is re-indexed).
* ``upgrade()`` rebuilds every ``search_docs`` row; ``downgrade()`` restores the
  0022 function and the 0021 trigger, drops the channels trigger and its function,
  and rebuilds again.

Deploy order does not matter. Applying 0029 before the new API image serves
traffic is safe: the old API has no channel flag, so it reports a channel-name hit
under ``"analysis"`` (the label B is shared) with no excerpt, and nothing errors.
The new API against a database still on 0028 returns the same results as before:
no channel lexemes are in ``fts``, so ``"channel"`` never appears in ``matched_in``,
and the query reads only ``channels`` columns that exist since 0028.

Raw SQL through ``op.execute`` (convention set by #7). Runs only as the
standalone ``migrate`` command (``docker compose run --rm migrate``).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0029"
down_revision: str | None = "0028"
branch_labels: Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: ``display_name_sql('c')`` of ``common.repo.channels`` (#449), copied because SQL
#: cannot call Python; ``tests/migrations/test_search_channel_name.py`` fails on drift.
DISPLAY_NAME = "COALESCE(c.custom_title, c.title)"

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
    FROM videos v {channel_join}
    WHERE v.video_id = vid
    ON CONFLICT (video_id) DO UPDATE
        SET fts = EXCLUDED.fts, analysis_text = EXCLUDED.analysis_text,
            updated_at = EXCLUDED.updated_at;
END
$$
"""
_CHANNEL_TERM = (
    f"|| setweight(to_tsvector('english', coalesce({DISPLAY_NAME}, '')), 'B')"
)
_CHANNEL_JOIN = "LEFT JOIN channels c ON c.channel_id = v.channel_id"


def _videos_trigger(columns: str) -> None:
    op.execute("DROP TRIGGER videos_search_docs_trg ON videos")
    op.execute(
        f"""
        CREATE TRIGGER videos_search_docs_trg
            AFTER INSERT OR UPDATE OF {columns} ON videos
            FOR EACH ROW EXECUTE FUNCTION search_docs_sync()
        """
    )


def upgrade() -> None:
    op.execute(_FUNCTION.format(channel_term=_CHANNEL_TERM, channel_join=_CHANNEL_JOIN))
    op.execute(
        """
        CREATE FUNCTION channels_search_docs_sync() RETURNS trigger LANGUAGE plpgsql AS
        $$
        DECLARE
            vid TEXT;
        BEGIN
            FOR vid IN
                SELECT video_id FROM videos
                WHERE channel_id = NEW.channel_id
                ORDER BY video_id
                FOR KEY SHARE
            LOOP
                PERFORM refresh_search_doc(vid);
            END LOOP;
            RETURN NULL;
        END
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER channels_search_docs_trg
            AFTER UPDATE OF title, custom_title ON channels
            FOR EACH ROW
            WHEN (OLD.title IS DISTINCT FROM NEW.title
                  OR OLD.custom_title IS DISTINCT FROM NEW.custom_title)
            EXECUTE FUNCTION channels_search_docs_sync()
        """
    )
    _videos_trigger("title, description, channel_id")
    op.execute("SELECT refresh_search_doc(video_id) FROM videos")


def downgrade() -> None:
    op.execute("DROP TRIGGER channels_search_docs_trg ON channels")
    op.execute("DROP FUNCTION channels_search_docs_sync()")
    _videos_trigger("title, description")
    op.execute(_FUNCTION.format(channel_term="", channel_join=""))
    op.execute("SELECT refresh_search_doc(video_id) FROM videos")
