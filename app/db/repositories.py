"""Data access. The only module that writes SQL."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import selectinload

from app.core.errors import ConflictError, NotFoundError
from app.db.tables import (
    AuthSessionRow,
    CorrectionRow,
    CustomScenarioRow,
    DictionaryCacheRow,
    EvaluationRow,
    ProfileRow,
    ReviewCardRow,
    SessionRow,
    TurnRow,
    UserRow,
)


class SessionRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    async def create_with_opening(
        self,
        *,
        learner_id: str,
        scenario_id: str,
        level: str,
        explain_lang: str,
        opening_text: str,
        scenario_snapshot: dict | None = None,
    ) -> SessionRow:
        async with self._sf() as db, db.begin():
            row = SessionRow(
                learner_id=learner_id,
                scenario_id=scenario_id,
                level=level,
                explain_lang=explain_lang,
                scenario=scenario_snapshot,
            )
            db.add(row)
            await db.flush()
            db.add(TurnRow(session_id=row.id, idx=0, tutor_text=opening_text))
        return await self.get(row.id, learner_id)

    async def get(self, session_id: str, learner_id: str) -> SessionRow:
        async with self._sf() as db:
            row = await db.scalar(
                select(SessionRow)
                .options(selectinload(SessionRow.turns))
                .where(SessionRow.id == session_id, SessionRow.learner_id == learner_id)
            )
        if row is None:
            # Same response whether the session doesn't exist or belongs to someone else.
            raise NotFoundError("Session not found.")
        return row

    async def list_for_learner(self, learner_id: str, limit: int = 20) -> list[SessionRow]:
        async with self._sf() as db:
            result = await db.scalars(
                select(SessionRow)
                .where(SessionRow.learner_id == learner_id)
                .order_by(SessionRow.created_at.desc())
                .limit(limit)
            )
            return list(result)

    async def recent_turns(self, session_id: str, limit: int) -> list[TurnRow]:
        async with self._sf() as db:
            result = await db.scalars(
                select(TurnRow)
                .where(TurnRow.session_id == session_id)
                .order_by(TurnRow.idx.desc())
                .limit(limit)
            )
            return list(reversed(list(result)))

    async def all_turns(self, session_id: str) -> list[TurnRow]:
        async with self._sf() as db:
            result = await db.scalars(
                select(TurnRow).where(TurnRow.session_id == session_id).order_by(TurnRow.idx)
            )
            return list(result)

    async def find_turn_by_key(self, session_id: str, key: str) -> TurnRow | None:
        async with self._sf() as db:
            return await db.scalar(
                select(TurnRow).where(
                    TurnRow.session_id == session_id, TurnRow.idempotency_key == key
                )
            )

    async def get_turn(self, session_id: str, turn_id: str) -> TurnRow:
        async with self._sf() as db:
            row = await db.scalar(
                select(TurnRow).where(TurnRow.session_id == session_id, TurnRow.id == turn_id)
            )
        if row is None:
            raise NotFoundError("Turn not found.")
        return row

    async def append_turn(self, turn: TurnRow) -> TurnRow:
        """Insert a turn at the next index. Unique constraints arbitrate races."""
        async with self._sf() as db:
            try:
                async with db.begin():
                    current = await db.scalar(
                        select(func.max(TurnRow.idx)).where(TurnRow.session_id == turn.session_id)
                    )
                    turn.idx = (current or 0) + 1
                    db.add(turn)
            except (IntegrityError, OperationalError) as exc:
                # IntegrityError: unique constraint lost a race (e.g. another replica).
                # OperationalError: SQLite could not get the write lock in time.
                if turn.idempotency_key:
                    existing = await self.find_turn_by_key(turn.session_id, turn.idempotency_key)
                    if existing is not None:
                        return existing
                raise ConflictError(
                    "Another answer was saved at the same time. Reload the conversation."
                ) from exc
        return turn

    async def save_summary(self, session_id: str, summary: dict) -> None:
        async with self._sf() as db, db.begin():
            row = await db.get(SessionRow, session_id)
            if row is None:
                raise NotFoundError("Session not found.")
            row.summary = summary
            row.status = "finished"


class UserRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    async def get(self, user_id: str) -> UserRow | None:
        async with self._sf() as db:
            return await db.get(UserRow, user_id)

    async def get_by_email(self, email: str) -> UserRow | None:
        async with self._sf() as db:
            return await db.scalar(select(UserRow).where(UserRow.email == email))

    async def create(self, user: UserRow) -> UserRow:
        async with self._sf() as db:
            try:
                async with db.begin():
                    db.add(user)
            except IntegrityError as exc:  # email or id already taken
                raise ConflictError("Cet e-mail a déjà un compte. Connecte-toi.") from exc
        return user

    async def set_password_hash(self, user_id: str, password_hash: str) -> None:
        async with self._sf() as db, db.begin():
            row = await db.get(UserRow, user_id)
            if row is not None:
                row.password_hash = password_hash

    async def add_session(self, row: AuthSessionRow) -> None:
        async with self._sf() as db, db.begin():
            db.add(row)

    async def user_for_token(self, token_hash: str, now: datetime) -> UserRow | None:
        async with self._sf() as db:
            return await db.scalar(
                select(UserRow)
                .join(AuthSessionRow, AuthSessionRow.user_id == UserRow.id)
                .where(AuthSessionRow.token_hash == token_hash, AuthSessionRow.expires_at > now)
            )

    async def delete_session(self, token_hash: str) -> None:
        async with self._sf() as db, db.begin():
            await db.execute(delete(AuthSessionRow).where(AuthSessionRow.token_hash == token_hash))

    async def purge_expired_sessions(self, now: datetime) -> None:
        async with self._sf() as db, db.begin():
            await db.execute(delete(AuthSessionRow).where(AuthSessionRow.expires_at <= now))


class ProfileRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    async def get(self, learner_id: str) -> ProfileRow | None:
        async with self._sf() as db:
            return await db.get(ProfileRow, learner_id)

    async def upsert(self, learner_id: str, fields: dict[str, Any]) -> ProfileRow:
        async with self._sf() as db:
            try:
                async with db.begin():
                    row = await db.get(ProfileRow, learner_id)
                    if row is None:
                        row = ProfileRow(learner_id=learner_id)
                        db.add(row)
                    for name, value in fields.items():
                        setattr(row, name, value)
            except IntegrityError as exc:  # created concurrently by another request
                raise ConflictError("Le profil vient d'être modifié. Réessaie.") from exc
        return row


class JourneyRepository:
    """Reads the learner's answers across sessions and stores evaluations."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    @staticmethod
    def _answers(learner_id: str, since: datetime | None):  # noqa: ANN205
        query = (
            select(TurnRow, SessionRow.scenario_id, SessionRow.level)
            .join(SessionRow, SessionRow.id == TurnRow.session_id)
            .where(SessionRow.learner_id == learner_id, TurnRow.learner_text.is_not(None))
        )
        if since is not None:
            query = query.where(TurnRow.created_at > since)
        return query

    async def answers_since(
        self, learner_id: str, since: datetime | None, limit: int = 500
    ) -> list[tuple[TurnRow, str, str]]:
        """Answers after `since`, oldest first (at most the `limit` most recent)."""
        async with self._sf() as db:
            result = await db.execute(
                self._answers(learner_id, since).order_by(TurnRow.created_at.desc()).limit(limit)
            )
            rows = [(t, scenario_id, level) for t, scenario_id, level in result.all()]
        return list(reversed(rows))

    async def pending_stats(
        self, learner_id: str, since: datetime | None
    ) -> tuple[int, datetime | None]:
        """How many answers wait for evaluation, and when the oldest of them was given."""
        async with self._sf() as db:
            count, first = (
                await db.execute(
                    select(func.count(TurnRow.id), func.min(TurnRow.created_at))
                    .join(SessionRow, SessionRow.id == TurnRow.session_id)
                    .where(
                        SessionRow.learner_id == learner_id,
                        TurnRow.learner_text.is_not(None),
                        *([TurnRow.created_at > since] if since is not None else []),
                    )
                )
            ).one()
        return int(count or 0), first

    async def answer_times(self, learner_id: str, since: datetime) -> list[tuple[str, datetime]]:
        """(session_id, created_at) of every answer after `since`: practice time and streaks."""
        async with self._sf() as db:
            result = await db.execute(
                select(TurnRow.session_id, TurnRow.created_at)
                .join(SessionRow, SessionRow.id == TurnRow.session_id)
                .where(
                    SessionRow.learner_id == learner_id,
                    TurnRow.learner_text.is_not(None),
                    TurnRow.created_at > since,
                )
                .order_by(TurnRow.created_at)
            )
            return [(sid, at) for sid, at in result.all()]

    async def total_answers(self, learner_id: str) -> int:
        count, _ = await self.pending_stats(learner_id, None)
        return count

    async def summaries_since(
        self, learner_id: str, since: datetime | None
    ) -> list[tuple[str, str, dict]]:
        """(scenario_id, level, summary) of debriefs written after `since`."""
        query = select(SessionRow.scenario_id, SessionRow.level, SessionRow.summary).where(
            SessionRow.learner_id == learner_id, SessionRow.summary.is_not(None)
        )
        if since is not None:
            query = query.where(SessionRow.updated_at > since)
        async with self._sf() as db:
            result = await db.execute(query.order_by(SessionRow.updated_at.desc()).limit(10))
            return [(sid, level, summary) for sid, level, summary in result.all()]

    async def learners_with_answers_since(self, since: datetime) -> list[str]:
        """Learners with role-play answers or corrected texts after `since`."""
        async with self._sf() as db:
            answered = await db.scalars(
                select(SessionRow.learner_id)
                .join(TurnRow, TurnRow.session_id == SessionRow.id)
                .where(TurnRow.learner_text.is_not(None), TurnRow.created_at > since)
                .distinct()
            )
            wrote = await db.scalars(
                select(CorrectionRow.learner_id).where(CorrectionRow.created_at > since).distinct()
            )
            return list(dict.fromkeys([*answered, *wrote]))

    # Corrected texts ("Corrections et notes") are extra evidence for the evaluation.

    async def corrections_since(
        self, learner_id: str, since: datetime | None, limit: int = 200
    ) -> list[CorrectionRow]:
        """Corrections after `since`, oldest first (at most the `limit` most recent)."""
        query = select(CorrectionRow).where(CorrectionRow.learner_id == learner_id)
        if since is not None:
            query = query.where(CorrectionRow.created_at > since)
        async with self._sf() as db:
            result = await db.scalars(query.order_by(CorrectionRow.created_at.desc()).limit(limit))
            return list(reversed(list(result)))

    async def pending_corrections(
        self, learner_id: str, since: datetime | None
    ) -> tuple[int, datetime | None]:
        """How many corrections wait for evaluation, and when the oldest was made."""
        async with self._sf() as db:
            count, first = (
                await db.execute(
                    select(func.count(CorrectionRow.id), func.min(CorrectionRow.created_at)).where(
                        CorrectionRow.learner_id == learner_id,
                        *([CorrectionRow.created_at > since] if since is not None else []),
                    )
                )
            ).one()
        return int(count or 0), first

    async def latest_evaluation(self, learner_id: str) -> EvaluationRow | None:
        async with self._sf() as db:
            return await db.scalar(
                select(EvaluationRow)
                .where(EvaluationRow.learner_id == learner_id)
                .order_by(EvaluationRow.created_at.desc())
                .limit(1)
            )

    async def evaluation_history(self, learner_id: str, limit: int = 90) -> list[EvaluationRow]:
        """Most recent evaluations, oldest first."""
        async with self._sf() as db:
            result = await db.scalars(
                select(EvaluationRow)
                .where(EvaluationRow.learner_id == learner_id)
                .order_by(EvaluationRow.created_at.desc())
                .limit(limit)
            )
            return list(reversed(list(result)))

    async def add_evaluation(self, row: EvaluationRow) -> EvaluationRow:
        async with self._sf() as db, db.begin():
            db.add(row)
        return row


class ReviewRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    async def upsert(self, card: ReviewCardRow, *, resurface: bool) -> ReviewCardRow:
        """Insert a card, or refresh the text of the existing one with the same key.

        `resurface=True` makes an existing card due now: the mistake came back.
        """
        async with self._sf() as db:
            for attempt in range(2):
                try:
                    async with db.begin():
                        row = await db.scalar(
                            select(ReviewCardRow).where(
                                ReviewCardRow.learner_id == card.learner_id,
                                ReviewCardRow.kind == card.kind,
                                ReviewCardRow.key == card.key,
                            )
                        )
                        if row is None:
                            db.add(card)
                            return card
                        row.front, row.back = card.front, card.back
                        row.example = card.example or row.example
                        if resurface:
                            row.due_at = card.due_at
                            row.interval_days = 0.0
                            row.reps = 0
                        return row
                except IntegrityError:
                    # Lost an insert race: the next attempt finds the row and updates it.
                    if attempt:
                        raise
        raise AssertionError("unreachable")

    async def due(self, learner_id: str, now: datetime, limit: int) -> list[ReviewCardRow]:
        async with self._sf() as db:
            result = await db.scalars(
                select(ReviewCardRow)
                .where(ReviewCardRow.learner_id == learner_id, ReviewCardRow.due_at <= now)
                .order_by(ReviewCardRow.due_at)
                .limit(limit)
            )
            return list(result)

    async def count_due(self, learner_id: str, now: datetime) -> int:
        async with self._sf() as db:
            return int(
                await db.scalar(
                    select(func.count(ReviewCardRow.id)).where(
                        ReviewCardRow.learner_id == learner_id, ReviewCardRow.due_at <= now
                    )
                )
                or 0
            )

    async def list_cards(self, learner_id: str, kind: str | None = None) -> list[ReviewCardRow]:
        query = select(ReviewCardRow).where(ReviewCardRow.learner_id == learner_id)
        if kind:
            query = query.where(ReviewCardRow.kind == kind)
        async with self._sf() as db:
            result = await db.scalars(query.order_by(ReviewCardRow.created_at.desc()).limit(500))
            return list(result)

    async def get(self, learner_id: str, card_id: str) -> ReviewCardRow:
        async with self._sf() as db:
            row = await db.scalar(
                select(ReviewCardRow).where(
                    ReviewCardRow.id == card_id, ReviewCardRow.learner_id == learner_id
                )
            )
        if row is None:
            raise NotFoundError("Carte introuvable.")
        return row

    async def save_schedule(self, card: ReviewCardRow) -> None:
        async with self._sf() as db, db.begin():
            row = await db.get(ReviewCardRow, card.id)
            if row is None:
                raise NotFoundError("Carte introuvable.")
            row.due_at, row.interval_days = card.due_at, card.interval_days
            row.ease, row.reps, row.lapses = card.ease, card.reps, card.lapses

    async def delete(self, learner_id: str, card_id: str) -> None:
        async with self._sf() as db, db.begin():
            await db.execute(
                delete(ReviewCardRow).where(
                    ReviewCardRow.id == card_id, ReviewCardRow.learner_id == learner_id
                )
            )


class DictionaryRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    async def get(self, key: str) -> dict | None:
        async with self._sf() as db:
            row = await db.get(DictionaryCacheRow, key)
            return row.entry if row else None

    async def put(self, key: str, query: str, entry: dict) -> None:
        async with self._sf() as db:
            try:
                async with db.begin():
                    db.add(DictionaryCacheRow(key=key, query=query[:200], entry=entry))
            except IntegrityError:
                pass  # the same lookup was cached concurrently: keep the first one


class CustomScenarioRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    async def create(self, row: CustomScenarioRow) -> CustomScenarioRow:
        async with self._sf() as db, db.begin():
            db.add(row)
        return row

    async def get(self, scenario_id: str, learner_id: str) -> CustomScenarioRow:
        async with self._sf() as db:
            row = await db.scalar(
                select(CustomScenarioRow).where(
                    CustomScenarioRow.id == scenario_id, CustomScenarioRow.learner_id == learner_id
                )
            )
        if row is None:
            # Same response whether it doesn't exist or belongs to someone else.
            raise NotFoundError("Situation introuvable.")
        return row

    async def list_for_learner(self, learner_id: str, limit: int = 50) -> list[CustomScenarioRow]:
        async with self._sf() as db:
            result = await db.scalars(
                select(CustomScenarioRow)
                .where(CustomScenarioRow.learner_id == learner_id)
                .order_by(
                    func.coalesce(
                        CustomScenarioRow.last_practiced_at, CustomScenarioRow.created_at
                    ).desc()
                )
                .limit(limit)
            )
            return list(result)

    async def save(self, row: CustomScenarioRow, **fields: Any) -> CustomScenarioRow:
        """Write `fields` to the stored row and return it with them applied."""
        async with self._sf() as db, db.begin():
            stored = await db.get(CustomScenarioRow, row.id)
            if stored is None:
                raise NotFoundError("Situation introuvable.")
            for name, value in fields.items():
                setattr(stored, name, value)
        return stored

    async def delete(self, scenario_id: str, learner_id: str) -> None:
        async with self._sf() as db, db.begin():
            await db.execute(
                delete(CustomScenarioRow).where(
                    CustomScenarioRow.id == scenario_id, CustomScenarioRow.learner_id == learner_id
                )
            )


class CorrectionRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._sf = session_factory

    async def add(self, row: CorrectionRow) -> CorrectionRow:
        async with self._sf() as db:
            try:
                async with db.begin():
                    db.add(row)
            except IntegrityError:
                # A retried request won the race: return the correction it stored.
                if row.idempotency_key:
                    existing = await self.find_by_key(row.learner_id, row.idempotency_key)
                    if existing is not None:
                        return existing
                raise
        return row

    async def find_by_key(self, learner_id: str, key: str) -> CorrectionRow | None:
        async with self._sf() as db:
            return await db.scalar(
                select(CorrectionRow).where(
                    CorrectionRow.learner_id == learner_id, CorrectionRow.idempotency_key == key
                )
            )

    async def get(self, correction_id: str, learner_id: str) -> CorrectionRow:
        async with self._sf() as db:
            row = await db.scalar(
                select(CorrectionRow).where(
                    CorrectionRow.id == correction_id, CorrectionRow.learner_id == learner_id
                )
            )
        if row is None:
            raise NotFoundError("Correction introuvable.")
        return row

    async def list_for_learner(self, learner_id: str, limit: int = 30) -> list[CorrectionRow]:
        async with self._sf() as db:
            result = await db.scalars(
                select(CorrectionRow)
                .where(CorrectionRow.learner_id == learner_id)
                .order_by(CorrectionRow.created_at.desc())
                .limit(limit)
            )
            return list(result)

    async def delete(self, correction_id: str, learner_id: str) -> None:
        async with self._sf() as db, db.begin():
            await db.execute(
                delete(CorrectionRow).where(
                    CorrectionRow.id == correction_id, CorrectionRow.learner_id == learner_id
                )
            )
