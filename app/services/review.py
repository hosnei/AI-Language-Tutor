"""Review cards with spaced repetition (a simplified SM-2).

Cards come from three places: the daily evaluation (rules the learner keeps getting
wrong, words they were missing), words the learner saves from the dictionary, and
mistakes the learner saves from a correction.
A rule that shows up again in a later evaluation is made due immediately: the
mistake is back, so the card is too.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from app.core.clock import utcnow
from app.db.repositories import ReviewRepository
from app.db.tables import ReviewCardRow
from app.domain.models import DailyEvaluation

Grade = Literal["again", "good", "easy"]

_MIN_EASE = 1.3
_KEY_JUNK = re.compile(r"[^\wäöüß ]+", re.I)


def card_key(text: str) -> str:
    return " ".join(_KEY_JUNK.sub(" ", text.lower()).split())[:200]


@dataclass(frozen=True)
class Schedule:
    due_at: datetime
    interval_days: float
    ease: float
    reps: int
    lapses: int


def next_schedule(
    *, interval_days: float, ease: float, reps: int, lapses: int, grade: Grade, now: datetime
) -> Schedule:
    """again: see it again in 10 minutes; good: 1, 3, then x ease days; easy: longer, easier."""
    if grade == "again":
        return Schedule(
            due_at=now + timedelta(minutes=10),
            interval_days=0.0,
            ease=max(_MIN_EASE, ease - 0.2),
            reps=0,
            lapses=lapses + 1,
        )
    reps += 1
    if reps == 1:
        interval = 1.0
    elif reps == 2:
        interval = 3.0
    else:
        interval = round(max(1.0, interval_days) * ease, 1)
    if grade == "easy":
        interval = round(interval * 1.3 + (2 if reps == 1 else 0), 1)
        ease += 0.15
    return Schedule(
        due_at=now + timedelta(days=interval),
        interval_days=interval,
        ease=round(ease, 2),
        reps=reps,
        lapses=lapses,
    )


class ReviewService:
    def __init__(self, repo: ReviewRepository) -> None:
        self.repo = repo

    async def due(self, learner_id: str, limit: int = 20) -> list[ReviewCardRow]:
        return await self.repo.due(learner_id, utcnow(), limit)

    async def count_due(self, learner_id: str) -> int:
        return await self.repo.count_due(learner_id, utcnow())

    async def cards(self, learner_id: str, kind: str | None = None) -> list[ReviewCardRow]:
        return await self.repo.list_cards(learner_id, kind)

    async def grade(self, learner_id: str, card_id: str, grade: Grade) -> ReviewCardRow:
        card = await self.repo.get(learner_id, card_id)
        s = next_schedule(
            interval_days=card.interval_days,
            ease=card.ease,
            reps=card.reps,
            lapses=card.lapses,
            grade=grade,
            now=utcnow(),
        )
        card.due_at, card.interval_days, card.ease = s.due_at, s.interval_days, s.ease
        card.reps, card.lapses = s.reps, s.lapses
        await self.repo.save_schedule(card)
        return card

    async def delete(self, learner_id: str, card_id: str) -> None:
        await self.repo.delete(learner_id, card_id)

    async def add_word(
        self, learner_id: str, *, de: str, meaning: str, example: str = ""
    ) -> ReviewCardRow:
        return await self.repo.upsert(
            ReviewCardRow(
                learner_id=learner_id,
                kind="word",
                key=card_key(de),
                front=de.strip(),
                back=meaning.strip(),
                example=example.strip(),
                source="dictionary",
                due_at=utcnow(),
            ),
            resurface=False,
        )

    async def add_rule(
        self, learner_id: str, *, wrong: str, right: str, rule: str = "", source: str
    ) -> ReviewCardRow:
        """A mistake the learner chose to remember: the same mistake saved again is due now."""
        return await self.repo.upsert(
            ReviewCardRow(
                learner_id=learner_id,
                kind="rule",
                key=card_key(wrong),
                front=wrong.strip(),
                back=right.strip(),
                example=rule.strip(),
                source=source,
                due_at=utcnow(),
            ),
            resurface=True,
        )

    async def sync_from_evaluation(self, learner_id: str, evaluation: DailyEvaluation) -> int:
        now = utcnow()
        count = 0
        for item in evaluation.need_to_know:
            front = item.wrong or item.topic
            back = item.right or item.rule
            if not front or not back:
                continue
            await self.repo.upsert(
                ReviewCardRow(
                    learner_id=learner_id,
                    kind="rule",
                    key=card_key(f"{item.topic} {item.wrong}"),
                    front=front,
                    back=back,
                    example=item.rule if item.right else "",
                    source="evaluation",
                    due_at=now,
                ),
                resurface=True,
            )
            count += 1
        for word in evaluation.vocabulary:
            if not word.de or not word.meaning:
                continue
            await self.repo.upsert(
                ReviewCardRow(
                    learner_id=learner_id,
                    kind="word",
                    key=card_key(word.de),
                    front=word.de,
                    back=word.meaning,
                    source="evaluation",
                    due_at=now,
                ),
                resurface=False,
            )
            count += 1
        return count
