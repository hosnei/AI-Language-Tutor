"""The learner's journey: dashboard data and the readable context files.

Nothing here calls the LLM. It reads the latest evaluation, the evaluation history and
the answers saved since, and computes readiness and time-to-target in code.
"""

from __future__ import annotations

from datetime import timedelta, timezone

from app.core.clock import as_utc, utcnow
from app.db.repositories import JourneyRepository, ProfileRepository
from app.db.tables import EvaluationRow, ProfileRow
from app.domain.models import DailyEvaluation
from app.domain.scenarios import ScenarioCatalog
from app.services import context_files, metrics, progress
from app.services.evaluation import EvaluationService
from app.services.review import ReviewService

# A trend needs at least this many evaluations over this many days to be "measured".
MIN_POINTS_FOR_TREND = 3
MIN_DAYS_FOR_TREND = 7


class JourneyService:
    def __init__(
        self,
        *,
        journey: JourneyRepository,
        profiles: ProfileRepository,
        reviews: ReviewService,
        evaluations: EvaluationService,
        catalog: ScenarioCatalog,
    ) -> None:
        self.journey = journey
        self.profiles = profiles
        self.reviews = reviews
        self.evaluations = evaluations
        self.catalog = catalog

    async def overview(self, learner_id: str, tz: timezone) -> dict:
        state = await self.evaluations.due_state(learner_id)
        profile = await self.profiles.get(learner_id)
        history = await self.journey.evaluation_history(learner_id)
        last = state.last
        target = profile.target_level if profile else (last.target_level if last else "B1")

        now = utcnow()
        times = [
            (s, as_utc(t))
            for s, t in await self.journey.answer_times(learner_id, now - timedelta(days=60))
        ]
        week = [(s, t) for s, t in times if t > now - timedelta(days=7)]
        weekly = (
            metrics.practice_minutes([(s, t) for s, t in times if t > now - timedelta(days=14)]) / 2
        )

        return {
            "profile": profile_dict(profile) if profile else None,
            "placement_done": bool(profile and profile.placement_done_at),
            "target_level": target,
            "evaluation": self._evaluation(last, history, target, weekly) if last else None,
            "practice_level": progress.practice_level(last.theta, target)
            if last and last.theta is not None
            else (profile.placement_level if profile else None),
            "pending_answers": state.pending,
            "next_evaluation_at": state.next_at,
            "evaluating": self.evaluations.is_running(learner_id),
            "due_now": state.due,
            "timeline": [
                {"date": as_utc(e.created_at), "theta": e.theta}
                for e in history
                if e.theta is not None
            ],
            "stats": {
                "streak_days": metrics.streak_days(
                    {t.astimezone(tz).date() for _, t in times}, now.astimezone(tz).date()
                ),
                "minutes_7d": metrics.practice_minutes(week),
                "answers_7d": len(week),
                "total_answers": await self.journey.total_answers(learner_id),
            },
            "due_reviews": await self.reviews.count_due(learner_id),
        }

    def _evaluation(
        self, last: EvaluationRow, history: list[EvaluationRow], target: str, weekly: float
    ) -> dict:
        judged = DailyEvaluation.model_validate(last.raw)
        levels = {k: v.get("level") for k, v in last.criteria.items()}
        return {
            "date": as_utc(last.created_at),
            "kind": last.kind,
            "answers_count": last.answers_count,
            "theta": last.theta,
            "level_label": progress.level_label(last.theta),
            "criteria": {
                k: {
                    "level": v.get("level"),
                    "label": progress.level_label(v.get("level")),
                    "comment": v.get("comment", ""),
                }
                for k, v in last.criteria.items()
            },
            "weakest": progress.weakest(levels),
            "confidence": judged.confidence,
            "readiness_pct": progress.readiness_pct(last.theta, target),
            "interview_pct": progress.readiness_pct(last.interview_theta, target),
            "eta": eta(history, last, target, weekly, judged),
            "summary": judged.summary,
            "progress_note": judged.progress_note,
            "message": judged.message,
            "strengths": judged.strengths,
            "focus_next": [f.model_dump() for f in judged.focus_next],
            "recommended": self._recommended(judged, last.theta, target),
        }

    def _recommended(
        self, judged: DailyEvaluation, theta: float | None, target: str
    ) -> dict | None:
        """The first focus item that points at a known role-play, at the right level."""
        for item in judged.focus_next:
            try:
                scenario = self.catalog.get(item.scenario_id)
            except Exception:
                continue
            if scenario.kind != "roleplay":
                continue
            level = scenario.nearest_level(progress.practice_level(theta, target))
            return {"id": scenario.id, "title": scenario.title, "level": level, "why": item.title}
        return None

    async def context_files(self, learner_id: str, tz: timezone) -> list[dict]:
        state = await self.evaluations.due_state(learner_id)
        profile = await self.profiles.get(learner_id)
        history = await self.journey.evaluation_history(learner_id)
        since = as_utc(state.last.period_end) if state.last else None
        pending = await self.journey.answers_since(learner_id, since, limit=50)
        target = profile.target_level if profile else "B1"
        weekly = await self.evaluations.weekly_minutes(learner_id)
        last = state.last
        return context_files.render(
            profile=profile,
            last=last,
            judged=DailyEvaluation.model_validate(last.raw) if last else None,
            eta=eta(history, last, target, weekly, DailyEvaluation.model_validate(last.raw))
            if last
            else None,
            history=history,
            pending=pending,
            pending_total=state.pending - state.pending_texts,  # this file lists answers
            next_at=state.next_at,
            titles={s.id: s.title for s in self.catalog.list()},
            tz=tz,
        )


def eta(
    history: list[EvaluationRow],
    last: EvaluationRow,
    target: str,
    weekly_minutes: float,
    judged: DailyEvaluation,
) -> dict | None:
    """Weeks to the target: measured from the learner's own trend when possible."""
    if last.theta is None:
        return None
    if progress.readiness_pct(last.theta, target) == 100:
        return {"weeks_min": 0, "weeks_max": 0, "basis": "reached"}
    points = [(e.cumulative_minutes, e.theta) for e in history if e.theta is not None]
    if len(points) >= MIN_POINTS_FOR_TREND:
        span = as_utc(history[-1].created_at) - as_utc(history[0].created_at)
        if span >= timedelta(days=MIN_DAYS_FOR_TREND):
            projection = progress.project(points, last.theta, target, weekly_minutes)
            if projection is not None:
                # A measured trend is still noisy: show it as a range around the projection.
                return {
                    "weeks_min": round(projection.weeks * 0.8, 1),
                    "weeks_max": round(projection.weeks * 1.25, 1),
                    "basis": "measured",
                }
    if judged.eta_weeks is not None:
        return {
            "weeks_min": judged.eta_weeks.min,
            "weeks_max": judged.eta_weeks.max,
            "basis": "coach",
        }
    return None


def profile_dict(profile: ProfileRow) -> dict:
    return {
        "target_level": profile.target_level,
        "target_exam": profile.target_exam,
        "exam_date": profile.exam_date,
        "ausbildung_field": profile.ausbildung_field,
        "interests": profile.interests,
        "explain_lang": profile.explain_lang,
        "weekly_goal_min": profile.weekly_goal_min,
        "placement_level": profile.placement_level,
        "placement_done_at": as_utc(profile.placement_done_at)
        if profile.placement_done_at
        else None,
    }
