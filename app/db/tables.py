"""Relational schema.

Constraints carry correctness guarantees instead of application code:
- (session_id, idx) unique: two concurrent requests cannot create the same turn.
- (session_id, idempotency_key) unique: a retried request never creates a duplicate.
- (learner_id, kind, key) unique on review cards: a mistake seen again updates its card.
- (learner_id, idempotency_key) unique on corrections: a retried request is not paid twice.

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
    # The scenario this session ran, for situations described by the learner (null for
    # catalogue scenarios). A snapshot: editing or deleting the custom scenario later
    # never changes a past conversation.
    scenario: Mapped[dict | None] = mapped_column(JSON, nullable=True)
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


# --- Custom scenarios and corrections ------------------------------------------------------


class CustomScenarioRow(Base):
    """A situation described by the learner, kept so it can be practised again.

    `title` and `description` are what the learner confirmed. `spec` (the role-play
    behind it, with the opening line) is generated on the first practice and reused
    after; a revision clears it.
    """

    __tablename__ = "custom_scenarios"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    learner_id: Mapped[str] = mapped_column(String(36), index=True)
    level: Mapped[str] = mapped_column(String(2))
    explain_lang: Mapped[str] = mapped_column(String(2))
    base_scenario_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    request: Mapped[str] = mapped_column(Text, default="")
    instructions: Mapped[list] = mapped_column(JSON, default=list)
    revisions: Mapped[int] = mapped_column(Integer, default=0)
    title: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    spec: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    practice_count: Mapped[int] = mapped_column(Integer, default=0)
    last_practiced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_session_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    start_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    prompt_version: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )


class CorrectionRow(Base):
    """A text the learner typed or said for a full correction: one of their notes."""

    __tablename__ = "corrections"
    __table_args__ = (UniqueConstraint("learner_id", "idempotency_key", name="uq_correction_idem"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    learner_id: Mapped[str] = mapped_column(String(36), index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    input_mode: Mapped[str] = mapped_column(String(8))
    text: Mapped[str] = mapped_column(Text)
    result: Mapped[dict] = mapped_column(JSON)
    speech: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    audio_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    prompt_version: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
