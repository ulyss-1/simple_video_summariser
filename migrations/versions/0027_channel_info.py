"""channel logo, YouTube video count and last info attempt

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-11

Issue #446. Six nullable columns on ``channels`` for the Channels page:

* ``logo_image`` / ``logo_content_type`` / ``logo_fetched_at``: a small copy of the
  channel's logo, served by the API from our own origin (at most 100 KB; JPEG,
  PNG or WebP).
* ``youtube_video_count`` / ``youtube_checked_at``: how many videos YouTube listed
  at the last check.
* ``info_attempted_at``: the last attempt to fill the above, success or failure.

Rows that existed before keep all six NULL; the planner's ``channel_info`` task
fills them.

* ``upgrade()`` adds the columns and their CHECKs.
* ``downgrade()`` drops the columns (and with them the CHECKs).

Runs only as the standalone ``migrate`` command.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE channels
            ADD COLUMN logo_image          BYTEA NULL,
            ADD COLUMN logo_content_type   TEXT NULL,
            ADD COLUMN logo_fetched_at     TIMESTAMPTZ NULL,
            ADD COLUMN youtube_video_count INTEGER NULL,
            ADD COLUMN youtube_checked_at  TIMESTAMPTZ NULL,
            ADD COLUMN info_attempted_at   TIMESTAMPTZ NULL,
            ADD CONSTRAINT channels_logo_pair_check
                CHECK ((logo_image IS NULL) = (logo_content_type IS NULL)),
            ADD CONSTRAINT channels_logo_fetched_check
                CHECK (logo_fetched_at IS NOT NULL OR logo_image IS NULL),
            ADD CONSTRAINT channels_logo_size_check
                CHECK (octet_length(logo_image) <= 102400),
            ADD CONSTRAINT channels_logo_type_check
                CHECK (logo_content_type IN ('image/jpeg', 'image/png', 'image/webp')),
            ADD CONSTRAINT channels_youtube_count_check
                CHECK (youtube_video_count >= 0),
            ADD CONSTRAINT channels_youtube_count_pair_check
                CHECK ((youtube_video_count IS NULL) = (youtube_checked_at IS NULL))
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER TABLE channels
            DROP COLUMN logo_image,
            DROP COLUMN logo_content_type,
            DROP COLUMN logo_fetched_at,
            DROP COLUMN youtube_video_count,
            DROP COLUMN youtube_checked_at,
            DROP COLUMN info_attempted_at
        """
    )
