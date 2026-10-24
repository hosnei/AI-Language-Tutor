"""corrections: texts the learner typed or said for a full correction (their notes)

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-24

Additive only: one new table.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "corrections",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("learner_id", sa.String(36), nullable=False),
        sa.Column("idempotency_key", sa.String(64), nullable=True),
        sa.Column("input_mode", sa.String(8), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
        sa.Column("speech", sa.JSON(), nullable=True),
        sa.Column("audio_seconds", sa.Float(), nullable=True),
        sa.Column("prompt_version", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("learner_id", "idempotency_key", name="uq_correction_idem"),
    )
    op.create_index("ix_corrections_learner_id", "corrections", ["learner_id"])
    op.create_index("ix_corrections_created_at", "corrections", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_corrections_created_at", table_name="corrections")
    op.drop_index("ix_corrections_learner_id", table_name="corrections")
    op.drop_table("corrections")
