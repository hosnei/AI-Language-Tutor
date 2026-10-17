"""The learner's profile and the context the tutor gets about them in every turn."""

from __future__ import annotations

from datetime import date
from typing import Any

from app.core.clock import utcnow
from app.db.repositories import JourneyRepository, ProfileRepository
from app.db.tables import ProfileRow
from app.domain.models import LEVEL_INDEX, DailyEvaluation, LearnerContext, Level
from app.services import progress

PROFILE_FIELDS = (
    "target_level",
    "target_exam",
    "exam_date",
    "ausbildung_field",
    "interests",
    "explain_lang",
    "weekly_goal_min",
)


class ProfileService:
    def __init__(self, profiles: ProfileRepository, journey: JourneyRepository) -> None:
        self.profiles = profiles
        self.journey = journey

    async def get(self, learner_id: str) -> ProfileRow | None:
        return await self.profiles.get(learner_id)

    async def save(self, learner_id: str, data: dict[str, Any]) -> ProfileRow:
        fields = {k: v for k, v in data.items() if k in PROFILE_FIELDS}
        for text_field in ("ausbildung_field", "interests"):
            if text_field in fields:
                fields[text_field] = " ".join(str(fields[text_field] or "").split())
        return await self.profiles.upsert(learner_id, fields)

    async def set_placement(self, learner_id: str, estimated_level: str) -> None:
        level = estimated_level.strip().upper()[:2]
        await self.profiles.upsert(
            learner_id,
            {
                "placement_level": level if level in LEVEL_INDEX else None,
                "placement_done_at": utcnow(),
            },
        )

    async def explain_lang_and_level(self, learner_id: str) -> tuple[str, Level]:
        """Explanation language and the level to pitch examples at (dictionary)."""
        profile = await self.profiles.get(learner_id)
        latest = await self.journey.latest_evaluation(learner_id)
        lang = profile.explain_lang if profile else "fr"
        target = profile.target_level if profile else "B1"
        if latest is not None and latest.theta is not None:
            return lang, progress.practice_level(latest.theta, target)
        if profile and profile.placement_level in LEVEL_INDEX:
            return lang, profile.placement_level  # type: ignore[return-value]
        return lang, "A2"

    async def prompt_context(self, learner_id: str) -> LearnerContext | None:
        profile = await self.profiles.get(learner_id)
        latest = await self.journey.latest_evaluation(learner_id)
        if profile is None and latest is None:
            return None

        ctx = LearnerContext()
        if profile is not None:
            ctx.target_level = profile.target_level
            ctx.target_exam = profile.target_exam
            ctx.exam_date = _iso(profile.exam_date)
            ctx.ausbildung_field = profile.ausbildung_field
            ctx.interests = profile.interests
        if latest is not None:
            judged = DailyEvaluation.model_validate(latest.raw)
            levels = {k: (v or {}).get("level") for k, v in latest.criteria.items()}
            ctx.theta = latest.theta
            ctx.level_label = progress.level_label(latest.theta)
            ctx.weakest = progress.weakest(levels) or ""
            ctx.focus = [f.title for f in judged.focus_next[:2]]
            ctx.watch = [
                f"{k.wrong} -> {k.right}" if k.wrong and k.right else k.topic
                for k in judged.need_to_know[:3]
            ]
            ctx.coach_notes = judged.coach_notes
        return ctx


def _iso(value: date | None) -> str:
    return value.isoformat() if value else ""
