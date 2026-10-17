"""baseline: the schema as it was when migrations were introduced

Revision ID: 0001
Revises:
Create Date: 2026-10-17

Databases created before migrations (by `create_all`) already hold some or all of
these tables, with exactly this schema, because tables were only ever added. So each
table is created only if it is missing: old and new databases converge on the same
baseline. Later migrations are ordinary, and stay additive (expand, then contract in
a later release) so the previous image still runs on the new schema.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _now() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(timezone=True), nullable=False)


def _updated() -> sa.Column:
    return sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)


def _create(existing: set[str], name: str, *columns, indexes: dict[str, tuple] = {}) -> None:  # noqa: B006
    if name in existing:
        return
    op.create_table(name, *columns)
    for index, (cols, unique) in indexes.items():
        op.create_index(index, name, list(cols), unique=unique)


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())

    _create(
        existing,
        "sessions",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("learner_id", sa.String(36), nullable=False),
        sa.Column("scenario_id", sa.String(64), nullable=False),
        sa.Column("level", sa.String(2), nullable=False),
        sa.Column("explain_lang", sa.String(2), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("summary", sa.JSON(), nullable=True),
        _now(),
        _updated(),
        sa.PrimaryKeyConstraint("id"),
        indexes={"ix_sessions_learner_id": (("learner_id",), False)},
    )
    _create(
        existing,
        "turns",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("idx", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(64), nullable=True),
        sa.Column("input_mode", sa.String(8), nullable=True),
        sa.Column("learner_text", sa.Text(), nullable=True),
        sa.Column("tutor_text", sa.Text(), nullable=False),
        sa.Column("feedback", sa.JSON(), nullable=True),
        sa.Column("audio_seconds", sa.Float(), nullable=True),
        sa.Column("timings_ms", sa.JSON(), nullable=True),
        _now(),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id", "idempotency_key", name="uq_turn_idem"),
        sa.UniqueConstraint("session_id", "idx", name="uq_turn_idx"),
        indexes={"ix_turns_session_id": (("session_id",), False)},
    )
    _create(
        existing,
        "users",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("display_name", sa.String(80), nullable=False),
        _now(),
        sa.PrimaryKeyConstraint("id"),
        indexes={"ix_users_email": (("email",), True)},
    )
    _create(
        existing,
        "auth_sessions",
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("user_id", sa.String(36), nullable=False),
        _now(),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("token_hash"),
        indexes={"ix_auth_sessions_user_id": (("user_id",), False)},
    )
    _create(
        existing,
        "learner_profiles",
        sa.Column("learner_id", sa.String(36), nullable=False),
        sa.Column("target_level", sa.String(2), nullable=False),
        sa.Column("target_exam", sa.String(8), nullable=False),
        sa.Column("exam_date", sa.Date(), nullable=True),
        sa.Column("ausbildung_field", sa.String(120), nullable=False),
        sa.Column("interests", sa.String(300), nullable=False),
        sa.Column("explain_lang", sa.String(2), nullable=False),
        sa.Column("weekly_goal_min", sa.Integer(), nullable=False),
        sa.Column("placement_level", sa.String(2), nullable=True),
        sa.Column("placement_done_at", sa.DateTime(timezone=True), nullable=True),
        _now(),
        _updated(),
        sa.PrimaryKeyConstraint("learner_id"),
    )
    _create(
        existing,
        "evaluations",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("learner_id", sa.String(36), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        _now(),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("answers_count", sa.Integer(), nullable=False),
        sa.Column("practice_minutes", sa.Float(), nullable=False),
        sa.Column("cumulative_minutes", sa.Float(), nullable=False),
        sa.Column("target_level", sa.String(2), nullable=False),
        sa.Column("theta", sa.Float(), nullable=True),
        sa.Column("interview_theta", sa.Float(), nullable=True),
        sa.Column("criteria", sa.JSON(), nullable=False),
        sa.Column("facts", sa.JSON(), nullable=False),
        sa.Column("raw", sa.JSON(), nullable=False),
        sa.Column("prompt_version", sa.String(32), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        indexes={"ix_evaluations_learner_id": (("learner_id",), False)},
    )
    _create(
        existing,
        "review_cards",
        sa.Column("id", sa.String(36), nullable=False),
        sa.Column("learner_id", sa.String(36), nullable=False),
        sa.Column("kind", sa.String(8), nullable=False),
        sa.Column("key", sa.String(200), nullable=False),
        sa.Column("front", sa.Text(), nullable=False),
        sa.Column("back", sa.Text(), nullable=False),
        sa.Column("example", sa.Text(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("interval_days", sa.Float(), nullable=False),
        sa.Column("ease", sa.Float(), nullable=False),
        sa.Column("reps", sa.Integer(), nullable=False),
        sa.Column("lapses", sa.Integer(), nullable=False),
        _now(),
        _updated(),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("learner_id", "kind", "key", name="uq_card_key"),
        indexes={
            "ix_review_cards_due_at": (("due_at",), False),
            "ix_review_cards_learner_id": (("learner_id",), False),
        },
    )
    _create(
        existing,
        "dictionary_cache",
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("query", sa.String(200), nullable=False),
        sa.Column("entry", sa.JSON(), nullable=False),
        _now(),
        sa.PrimaryKeyConstraint("key"),
    )


def downgrade() -> None:
    for name in (
        "dictionary_cache",
        "review_cards",
        "evaluations",
        "learner_profiles",
        "auth_sessions",
        "users",
        "turns",
        "sessions",
    ):
        op.drop_table(name)
