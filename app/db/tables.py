"""Relational schema.

Constraints carry correctness guarantees instead of application code:
- (session_id, idx) unique: two concurrent requests cannot create the same turn.
- (session_id, idempotency_key) unique: a retried request never creates a duplicate.
- (learner_id, kind, key) unique on review cards: a mistake seen again updates its card.

Every schema change needs an Alembic migration in app/db/migrations/versions
(`make migration m="..."`); tests/test_migrations.py fails when one is missing.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from sqlalchemy import (
    JSON,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class SessionRow(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    learner_id: Mapped[str] = mapped_column(String(36), index=True)
    scenario_id: Mapped[str] = mapped_column(String(64))
    level: Mapped[str] = mapped_column(String(2))
    explain_lang: Mapped[str] = mapped_column(String(2))
    status: Mapped[str] = mapped_column(String(16), default="active")
    summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )

    turns: Mapped[list[TurnRow]] = relationship(
        back_populates="session", order_by="TurnRow.idx", cascade="all, delete-orphan"
    )


class TurnRow(Base):
    __tablename__ = "turns"
    __table_args__ = (
        UniqueConstraint("session_id", "idx", name="uq_turn_idx"),
        UniqueConstraint("session_id", "idempotency_key", name="uq_turn_idem"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("sessions.id", ondelete="CASCADE"), index=True
    )
    idx: Mapped[int] = mapped_column(Integer)
    idempotency_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    input_mode: Mapped[str | None] = mapped_column(String(8), nullable=True)
    learner_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    tutor_text: Mapped[str] = mapped_column(Text)
    feedback: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    audio_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    timings_ms: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    session: Mapped[SessionRow] = relationship(back_populates="turns")


# --- Accounts ---------------------------------------------------------------------------


class UserRow(Base):
    """A registered learner. `id` is the learner id, so signing up keeps existing data."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AuthSessionRow(Base):
    """A login. Only a SHA-256 of the cookie token is stored."""

    __tablename__ = "auth_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


# --- Learner journey ----------------------------------------------------------------------


class ProfileRow(Base):
    __tablename__ = "learner_profiles"

    learner_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    target_level: Mapped[str] = mapped_column(String(2), default="B1")
    target_exam: Mapped[str] = mapped_column(String(8), default="goethe")
    exam_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    ausbildung_field: Mapped[str] = mapped_column(String(120), default="")
    interests: Mapped[str] = mapped_column(String(300), default="")
    explain_lang: Mapped[str] = mapped_column(String(2), default="fr")
    weekly_goal_min: Mapped[int] = mapped_column(Integer, default=120)
    placement_level: Mapped[str | None] = mapped_column(String(2), nullable=True)
    placement_done_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )


class EvaluationRow(Base):
    """One daily (or placement) evaluation: the learner model at a point in time.

    `raw` is the validated LLM judgement of the period; `criteria` and `theta` are the
    values after blending with the previous evaluation; `facts` are measured in code.
    Answers created after `period_end` are the ones still waiting for evaluation.
    """

    __tablename__ = "evaluations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    learner_id: Mapped[str] = mapped_column(String(36), index=True)
    kind: Mapped[str] = mapped_column(String(16), default="daily")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    answers_count: Mapped[int] = mapped_column(Integer)
    practice_minutes: Mapped[float] = mapped_column(Float, default=0.0)
    cumulative_minutes: Mapped[float] = mapped_column(Float, default=0.0)
    target_level: Mapped[str] = mapped_column(String(2))
    theta: Mapped[float | None] = mapped_column(Float, nullable=True)
    interview_theta: Mapped[float | None] = mapped_column(Float, nullable=True)
    criteria: Mapped[dict] = mapped_column(JSON)
    facts: Mapped[dict] = mapped_column(JSON)
    raw: Mapped[dict] = mapped_column(JSON)
    prompt_version: Mapped[str] = mapped_column(String(32))


class ReviewCardRow(Base):
    """Spaced-repetition card: a rule to remember or a word to learn."""

    __tablename__ = "review_cards"
    __table_args__ = (UniqueConstraint("learner_id", "kind", "key", name="uq_card_key"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    learner_id: Mapped[str] = mapped_column(String(36), index=True)
    kind: Mapped[str] = mapped_column(String(8))  # "rule" or "word"
    key: Mapped[str] = mapped_column(String(200))
    front: Mapped[str] = mapped_column(Text)
    back: Mapped[str] = mapped_column(Text)
    example: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(16))  # "evaluation" or "dictionary"
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    interval_days: Mapped[float] = mapped_column(Float, default=0.0)
    ease: Mapped[float] = mapped_column(Float, default=2.5)
    reps: Mapped[int] = mapped_column(Integer, default=0)
    lapses: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )


class DictionaryCacheRow(Base):
    __tablename__ = "dictionary_cache"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    query: Mapped[str] = mapped_column(String(200))
    entry: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
