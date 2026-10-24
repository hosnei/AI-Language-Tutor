"""custom scenarios: situations described by the learner, and a scenario snapshot per session

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-24

Additive only: a new table and a nullable column, so the previous image still runs.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A database made by the old `create_all` may already have the column.
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("sessions")}
    if "scenario" not in columns:
        with op.batch_alter_table("sessions") as batch:
            batch.add_column(sa.Column("scenario", sa.JSON(), nullable=True))

    op.create_table(
        "custom_scenarios",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("learner_id", sa.String(36), nullable=False),
        sa.Column("level", sa.String(2), nullable=False),
        sa.Column("explain_lang", sa.String(2), nullable=False),
        sa.Column("base_scenario_id", sa.String(64), nullable=True),
        sa.Column("request", sa.Text(), nullable=False),
        sa.Column("instructions", sa.JSON(), nullable=False),
        sa.Column("revisions", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("spec", sa.JSON(), nullable=True),
        sa.Column("practice_count", sa.Integer(), nullable=False),
        sa.Column("last_practiced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_session_id", sa.String(36), nullable=True),
        sa.Column("start_key", sa.String(64), nullable=True),
        sa.Column("prompt_version", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_custom_scenarios_learner_id", "custom_scenarios", ["learner_id"])


def downgrade() -> None:
    op.drop_index("ix_custom_scenarios_learner_id", table_name="custom_scenarios")
    op.drop_table("custom_scenarios")
    with op.batch_alter_table("sessions") as batch:
        batch.drop_column("scenario")
