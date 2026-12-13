"""channel custom name

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-12

Issue #449. One nullable column on ``channels``: ``custom_title``, the name the
owner gives a channel on the Channels page. ``channels.title`` keeps meaning "the
YouTube title"; the name every screen shows is ``COALESCE(custom_title, title)``.
Only ``PATCH /channels/{id}`` writes the column.

Rows that existed keep NULL, so nothing visible changes until a name is set.

* ``upgrade()`` adds the column and two CHECKs: it is never empty or whitespace-only,
  and at most 100 characters.
* ``downgrade()`` drops the column (and with it the CHECKs).

Runs only as the standalone ``migrate`` command (``docker compose run --rm migrate``),
and before the new API image serves traffic: the API reads the column.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE channels
            ADD COLUMN custom_title TEXT NULL,
            ADD CONSTRAINT channels_custom_title_blank_check
                CHECK (custom_title IS NULL OR btrim(custom_title) <> ''),
            ADD CONSTRAINT channels_custom_title_length_check
                CHECK (char_length(custom_title) <= 100)
        """
    )


def downgrade() -> None:
    op.execute("ALTER TABLE channels DROP COLUMN custom_title")
