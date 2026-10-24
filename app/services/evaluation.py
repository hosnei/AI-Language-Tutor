"""The daily evaluation: one LLM call per learner and per day refreshes their context.

During the day, answers are only saved (with Whisper's speech signals for voice
answers). An evaluation becomes due when there are new answers and
`evaluation_interval_hours` have passed since the last evaluation (or, for a new
learner, since their first answer). It is triggered by a background loop, when the
learner opens their dashboard, and right after the placement test.

What the LLM receives: the profile, the previous evaluation and the history, facts
measured in code over ALL pending answers, the session debriefs, and a sample of
the answers (bounded so one evaluation stays under the provider's per-minute token
limit). Texts the learner had corrected ("Corrections et notes") are extra evidence:
they count as pending too, with their own facts and sample. What it returns
(`DailyEvaluation`) is validated, blended with the previous levels, stored, and turned
into review cards.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.core.clock import as_utc, utcnow
from app.core.config import Settings
from app.core.errors import ProviderBusyError
from app.core.locks import KeyedLocks
from app.core.logging import log_event
from app.db.repositories import JourneyRepository, ProfileRepository
from app.db.tables import CorrectionRow, EvaluationRow, ProfileRow, TurnRow
from app.domain.models import CRITERIA, EXPLAIN_LANG_NAMES, DailyEvaluation
from app.domain.scenarios import ScenarioCatalog
from app.providers.base import ChatMessage, ChatModel
from app.services import metrics, progress, prompts
from app.services.llm_json import complete_structured
from app.services.review import ReviewService

logger = logging.getLogger(__name__)

Answer = tuple[TurnRow, str, str]  # (turn, scenario_id, session level)

RETRY_AFTER_FAILURE = timedelta(minutes=30)
ACTIVE_WINDOW = timedelta(minutes=10)  # answered this recently = still practising
# Evaluations run in the background, so they can wait out a busy minute on the free tier.
BUSY_RETRIES = 3
BUSY_MAX_WAIT_S = 60.0


@dataclass(frozen=True)
class DueState:
    pending: int  # role-play answers and corrected texts waiting for evaluation
    last: EvaluationRow | None
    next_at: datetime | None
    due: bool
    pending_texts: int = 0  # the corrected texts among them


def sample_evenly(items: list, k: int) -> list:
    """At most k items spread over the whole period, in order, always keeping the last."""
    if len(items) <= k:
        return items
    step = (len(items) - 1) / (k - 1)
    return [items[round(i * step)] for i in range(k)]


class EvaluationService:
    def __init__(
        self,
        *,
        settings: Settings,
        journey: JourneyRepository,
        profiles: ProfileRepository,
        reviews: ReviewService,
        catalog: ScenarioCatalog,
        llm: ChatModel,
    ) -> None:
        self.settings = settings
        self.journey = journey
        self.profiles = profiles
        self.reviews = reviews
        self.catalog = catalog
        self.llm = llm
        self._locks = KeyedLocks()
        self._running: set[str] = set()
        self._failed_at: dict[str, datetime] = {}

    def is_running(self, learner_id: str) -> bool:
        return learner_id in self._running

    def _cooling_down(self, learner_id: str) -> bool:
        """After a failed evaluation, wait before retrying instead of calling again per visit."""
        failed = self._failed_at.get(learner_id)
        return failed is not None and utcnow() - failed < RETRY_AFTER_FAILURE

    async def due_state(self, learner_id: str) -> DueState:
        last = await self.journey.latest_evaluation(learner_id)
        since = as_utc(last.period_end) if last else None
        answers, first_answer = await self.journey.pending_stats(learner_id, since)
        texts, first_text = await self.journey.pending_corrections(learner_id, since)
        pending = answers + texts
        firsts = [as_utc(t) for t in (first_answer, first_text) if t is not None]
        first_pending = min(firsts) if firsts else None
        anchor = as_utc(last.created_at) if last else first_pending
        next_at = (
            anchor + timedelta(hours=self.settings.evaluation_interval_hours) if anchor else None
        )
        due = (
            pending > 0
            and next_at is not None
            and utcnow() >= next_at
            and not self._cooling_down(learner_id)
        )
        return DueState(pending=pending, last=last, next_at=next_at, due=due, pending_texts=texts)

    async def run_if_due(self, learner_id: str) -> EvaluationRow | None:
        async with self._locks.hold(learner_id):
            state = await self.due_state(learner_id)  # re-checked under the lock
            if not state.due:
                return None
            return await self._evaluate(learner_id, state.last, kind="daily")

    async def run_now(self, learner_id: str, kind: str = "placement") -> EvaluationRow | None:
        """Evaluate pending answers immediately (after the placement test)."""
        async with self._locks.hold(learner_id):
            state = await self.due_state(learner_id)
            if state.pending == 0:
                return None
            return await self._evaluate(learner_id, state.last, kind=kind)

    async def run_due_all(self) -> int:
        """Evaluate every learner who is due. Sequential, to respect provider rate limits.

        Learners who are practising right now are skipped until they pause: one evaluation
        uses about a minute's worth of the free tier's output tokens, which would make
        their next answers wait.
        """
        now = utcnow()
        candidates = await self.journey.learners_with_answers_since(now - timedelta(days=30))
        done = 0
        for learner_id in candidates:
            try:
                recent = now - ACTIVE_WINDOW
                speaking = await self.journey.answer_times(learner_id, recent)
                writing = await self.journey.corrections_since(learner_id, recent, limit=1)
                if speaking or writing:
                    continue
                if await self.run_if_due(learner_id) is not None:
                    done += 1
            except Exception:  # one learner's failure must not stop the others
                logger.exception("Daily evaluation failed for learner %s", learner_id[:8])
        return done

    # --- the evaluation itself ----------------------------------------------------------

    async def _evaluate(
        self, learner_id: str, last: EvaluationRow | None, *, kind: str
    ) -> EvaluationRow | None:
        self._running.add(learner_id)
        try:
            since = as_utc(last.period_end) if last else None
            answers = await self.journey.answers_since(learner_id, since)
            written = await self.journey.corrections_since(learner_id, since)
            if not answers and not written:
                return None
            profile = await self.profiles.get(learner_id)
            history = await self.journey.evaluation_history(learner_id, limit=30)
            debriefs = await self.journey.summaries_since(learner_id, since)
            weekly = await self.weekly_minutes(learner_id)

            facts = self._facts(answers, written, weekly)
            target = profile.target_level if profile else "B1"
            lang = profile.explain_lang if profile else "fr"
            messages = [
                ChatMessage(
                    "system",
                    prompts.evaluation_system_prompt(
                        target=target,
                        exam=profile.target_exam if profile else "goethe",
                        explain_lang=lang,
                        weekly_minutes=round(
                            max(weekly, profile.weekly_goal_min if profile else 0)
                        ),
                    ),
                ),
                ChatMessage(
                    "user",
                    self._user_message(profile, last, history, facts, debriefs, answers, written),
                ),
            ]
            try:
                judged, raw = await self._judge(messages)
            except Exception:
                self._failed_at[learner_id] = utcnow()
                raise
            if judged is None or not judged.has_levels():
                # Answers stay pending: the evaluation is retried after the cooldown.
                self._failed_at[learner_id] = utcnow()
                logger.error("Daily evaluation unusable for %s: %r", learner_id[:8], raw[:300])
                return None
            self._failed_at.pop(learner_id, None)

            row = self._build_row(learner_id, kind, target, last, answers, written, facts, judged)
            await self.journey.add_evaluation(row)
            cards = await self.reviews.sync_from_evaluation(learner_id, judged)
            log_event(
                logger,
                "evaluation",
                learner=learner_id[:8],
                kind=kind,
                answers=len(answers),
                texts=len(written),
                theta=row.theta,
                cards=cards,
            )
            return row
        finally:
            self._running.discard(learner_id)

    async def _judge(self, messages: list[ChatMessage]) -> tuple[DailyEvaluation | None, str]:
        for attempt in range(BUSY_RETRIES + 1):
            try:
                return await complete_structured(
                    self.llm,
                    messages,
                    DailyEvaluation,
                    temperature=0.2,
                    max_tokens=self.settings.evaluation_max_tokens,
                )
            except ProviderBusyError as exc:
                if attempt == BUSY_RETRIES:
                    raise
                wait = min(BUSY_MAX_WAIT_S, float(exc.headers.get("Retry-After", "20")))
                logger.info("LLM busy: evaluation waits %.0fs before retrying", wait)
                await asyncio.sleep(wait)
        raise AssertionError("unreachable")

    async def weekly_minutes(self, learner_id: str) -> float:
        times = await self.journey.answer_times(learner_id, utcnow() - timedelta(days=14))
        return round(metrics.practice_minutes([(s, as_utc(t)) for s, t in times]) / 2, 1)

    def _facts(
        self, answers: list[Answer], written: list[CorrectionRow], weekly_minutes: float
    ) -> dict:
        texts = [t.learner_text or "" for t, _, _ in answers]
        text = metrics.text_metrics(texts)
        speech = [s for t, _, _ in answers if (s := (t.feedback or {}).get("speech"))]
        speech += [c.speech for c in written if c.speech]  # spoken texts for correction
        # The period covers both kinds of evidence: anything older than its end is done.
        times = sorted(
            [as_utc(t.created_at) for t, _, _ in answers] + [as_utc(c.created_at) for c in written]
        )
        facts = {
            "period_start": times[0].isoformat(),
            "period_end": times[-1].isoformat(),
            "scenarios": sorted({sid for _, sid, _ in answers}),
            "text": text,
            "errors": metrics.error_stats([t.feedback or {} for t, _, _ in answers], text["words"]),
            "speech": metrics.speech_summary(speech),
            "practice_minutes": metrics.practice_minutes(
                [(t.session_id, as_utc(t.created_at)) for t, _, _ in answers]
            ),
            "weekly_minutes": weekly_minutes,
        }
        if written:
            written_text = metrics.text_metrics([c.text for c in written])
            facts["written"] = {
                "text": written_text,
                "errors": metrics.error_stats(
                    [{"correction": c.result} for c in written], written_text["words"]
                ),
            }
        return facts

    def _user_message(
        self,
        profile: ProfileRow | None,
        last: EvaluationRow | None,
        history: list[EvaluationRow],
        facts: dict,
        debriefs: list[tuple[str, str, dict]],
        answers: list[Answer],
        written: list[CorrectionRow],
    ) -> str:
        shown = sample_evenly(answers, self.settings.evaluation_max_answers)
        texts = sample_evenly(written, max(5, self.settings.evaluation_max_answers // 3))
        return prompts.evaluation_user_message(
            profile=_profile_lines(profile),
            previous=_previous_lines(last),
            history=[
                f"{as_utc(e.created_at):%Y-%m-%d}: {progress.level_label(e.theta)} ({e.theta})"
                for e in history[-10:]
            ],
            facts=_fact_lines(facts),
            debriefs=[
                f"{scenario_id} ({level}): estimated {s.get('estimated_level', '?')}; "
                + "; ".join(e.get("pattern", "") for e in (s.get("recurring_errors") or [])[:3])
                for scenario_id, level, s in debriefs[:5]
            ],
            answers=[_answer_line(a) for a in shown],
            omitted=len(answers) - len(shown),
            scenarios=[
                f"{s.id}: {', '.join(s.levels)}, {s.title}"
                for s in self.catalog.list()
                if s.kind == "roleplay"
            ],
            written=[_written_line(c) for c in texts],
            written_omitted=len(written) - len(texts),
        )

    def _build_row(
        self,
        learner_id: str,
        kind: str,
        target: str,
        last: EvaluationRow | None,
        answers: list[Answer],
        written: list[CorrectionRow],
        facts: dict,
        judged: DailyEvaluation,
    ) -> EvaluationRow:
        previous = (last.criteria if last else None) or {}
        evidence = len(answers) + len(written)
        criteria: dict[str, dict] = {}
        for name in CRITERIA:
            today = judged.criteria.get(name)
            before = previous.get(name) or {}
            criteria[name] = {
                "level": progress.blend(
                    before.get("level"), today.level if today else None, evidence
                ),
                "today": today.level if today else None,
                "comment": (today.comment if today and today.level is not None else "")
                or before.get("comment", ""),
            }
        levels = [c["level"] for c in criteria.values() if c["level"] is not None]
        interview_answers = sum(1 for _, sid, _ in answers if self._is_interview(sid)) or len(
            answers
        )
        return EvaluationRow(
            learner_id=learner_id,
            kind=kind,
            created_at=utcnow(),
            period_start=datetime.fromisoformat(facts["period_start"]),
            period_end=datetime.fromisoformat(facts["period_end"]),
            answers_count=evidence,
            practice_minutes=facts["practice_minutes"],
            cumulative_minutes=round(
                (last.cumulative_minutes if last else 0.0) + facts["practice_minutes"], 1
            ),
            target_level=target,
            theta=round(sum(levels) / len(levels), 2) if levels else None,
            interview_theta=progress.blend(
                last.interview_theta if last else None, judged.interview.level, interview_answers
            ),
            criteria=criteria,
            facts=facts,
            raw=judged.model_dump(),
            prompt_version=prompts.EVALUATION_PROMPT_VERSION,
        )

    def _is_interview(self, scenario_id: str) -> bool:
        try:
            return self.catalog.get(scenario_id).interview
        except Exception:  # a scenario removed from the catalogue
            return False


def _profile_lines(profile: ProfileRow | None) -> list[str]:
    if profile is None:
        return ["no profile yet (assume target B1, Goethe)"]
    lines = [
        f"target: {profile.target_exam} {profile.target_level}",
        f"exam date: {profile.exam_date.isoformat() if profile.exam_date else 'not set'}",
        f"explanations in: {EXPLAIN_LANG_NAMES.get(profile.explain_lang, 'French')}",
        f"weekly practice goal: {profile.weekly_goal_min} min",
    ]
    if profile.ausbildung_field:
        lines.append(f"Ausbildung: {profile.ausbildung_field}")
    if profile.interests:
        lines.append(f"interests: {profile.interests}")
    if profile.placement_level:
        lines.append(f"placement test result: {profile.placement_level}")
    return lines


def _previous_lines(last: EvaluationRow | None) -> list[str]:
    if last is None:
        return []
    judged = DailyEvaluation.model_validate(last.raw)
    levels = ", ".join(
        f"{k} {v['level']}" for k, v in last.criteria.items() if v.get("level") is not None
    )
    lines = [
        f"date: {as_utc(last.created_at):%Y-%m-%d}, overall {progress.level_label(last.theta)} "
        f"({last.theta}); {levels}",
        f"summary: {judged.summary}",
    ]
    if judged.focus_next:
        lines.append("focus given: " + "; ".join(f.title for f in judged.focus_next))
    if judged.need_to_know:
        lines.append("rules given: " + "; ".join(k.topic for k in judged.need_to_know))
    if judged.coach_notes:
        lines.append(f"coach_notes: {judged.coach_notes}")
    return lines


def _fact_lines(facts: dict) -> list[str]:
    text, errors, speech = facts["text"], facts["errors"], facts["speech"]
    lines = [
        f"answers: {text['answers']}, words: {text['words']}, "
        f"words per answer: {text['words_per_answer']}",
        f"subordinate clauses per 100 words: {text['subordinate_clauses_per_100w']}, "
        f"connectors per 100 words: {text['connectors_per_100w']}, "
        f"Konjunktiv II uses: {text['konjunktiv2_uses']}, "
        f"lexical variety (MATTR): {text['lexical_variety']}",
        f"tutor corrections: {errors['errors']} ({errors['errors_per_100w']} per 100 words), "
        f"answers without error: {errors['answers_without_error']}, by type: {errors['by_type']}",
        f"practice time this period: {facts['practice_minutes']} min, "
        f"weekly average (14 days): {facts['weekly_minutes']} min",
    ]
    if errors["repeated"]:
        lines.append(
            "repeated mistakes: "
            + "; ".join(f"{r['wrong']} -> {r['right']} (x{r['count']})" for r in errors["repeated"])
        )
    if written := facts.get("written"):
        w_text, w_errors = written["text"], written["errors"]
        lines.append(
            f"CORRECTED TEXTS: {w_text['answers']}, words: {w_text['words']}, "
            f"subordinate clauses per 100 words: {w_text['subordinate_clauses_per_100w']}, "
            f"connectors per 100 words: {w_text['connectors_per_100w']}, "
            f"errors: {w_errors['errors']} ({w_errors['errors_per_100w']} per 100 words), "
            f"by type: {w_errors['by_type']}"
        )
    if speech.get("voice_answers"):
        lines.append(
            "MEASURED SPEECH SIGNALS: "
            f"voice answers {speech['voice_answers']}, minutes spoken {speech['minutes_spoken']}, "
            f"avg words/min {speech['avg_wpm']}, pause ratio {speech['avg_pause_ratio']}, "
            f"fillers per 100 words {speech['fillers_per_100w']}, "
            f"speech-recognition confidence {speech['avg_confidence']} (0-1, higher = clearer)"
        )
    else:
        lines.append("MEASURED SPEECH SIGNALS: no voice answers in this period")
    return lines


def _answer_line(answer: Answer) -> str:
    turn, scenario_id, level = answer
    fb = turn.feedback or {}
    correction = fb.get("correction") or {}
    return prompts.answer_line(
        when=f"{as_utc(turn.created_at):%m-%d %H:%M}",
        scenario_id=scenario_id,
        level=level,
        mode=turn.input_mode or "text",
        text=turn.learner_text or "",
        corrected=correction.get("corrected", "") if correction.get("has_errors") else "",
        error_types=[str(e.get("type", "")) for e in correction.get("errors") or []],
        speech=fb.get("speech"),
    )


def _written_line(row: CorrectionRow) -> str:
    result = row.result or {}
    return prompts.written_line(
        when=f"{as_utc(row.created_at):%m-%d %H:%M}",
        mode=row.input_mode,
        text=row.text,
        corrected=result.get("corrected_text", "") if result.get("has_errors") else "",
        error_types=[str(e.get("type", "")) for e in result.get("errors") or []],
        speech=row.speech,
    )
