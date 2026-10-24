"""HTTP contracts (request/response bodies), separate from storage rows."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.core.clock import as_utc
from app.db.tables import CorrectionRow, CustomScenarioRow, ReviewCardRow, SessionRow, TurnRow
from app.domain.models import (
    MAX_CUSTOM_REVISIONS,
    DictionaryResult,
    ExplainLang,
    FocusItem,
    Level,
    Scenario,
    SessionSummary,
    TargetExam,
    TextCorrection,
    TutorFeedback,
)


class ScenarioOut(BaseModel):
    id: str
    title: str
    summary: dict[str, str]
    exam: str
    levels: list[Level]
    address_form: str
    kind: str
    interview: bool

    @classmethod
    def of(cls, s: Scenario) -> ScenarioOut:
        return cls(
            id=s.id,
            title=s.title,
            summary=s.summary,
            exam=s.exam,
            levels=s.levels,
            address_form=s.address_form,
            kind=s.kind,
            interview=s.interview,
        )


class StartSessionIn(BaseModel):
    scenario_id: str
    level: Level
    explain_lang: ExplainLang = "fr"


class TurnOut(BaseModel):
    id: str
    idx: int
    input_mode: str | None
    learner_text: str | None
    tutor_text: str
    feedback: TutorFeedback | None
    audio_url: str | None
    timings_ms: dict | None
    created_at: datetime

    @classmethod
    def of(cls, t: TurnRow, *, tts_enabled: bool) -> TurnOut:
        return cls(
            id=t.id,
            idx=t.idx,
            input_mode=t.input_mode,
            learner_text=t.learner_text,
            tutor_text=t.tutor_text,
            feedback=TutorFeedback.model_validate(t.feedback) if t.feedback else None,
            audio_url=f"/api/sessions/{t.session_id}/turns/{t.id}/audio" if tts_enabled else None,
            timings_ms=t.timings_ms,
            created_at=as_utc(t.created_at),
        )


class SessionOut(BaseModel):
    id: str
    scenario_id: str
    scenario_title: str
    exam: str
    level: Level
    explain_lang: ExplainLang
    status: str
    summary: SessionSummary | None
    turns: list[TurnOut]
    created_at: datetime

    @classmethod
    def of(cls, s: SessionRow, scenario: Scenario, *, tts_enabled: bool) -> SessionOut:
        return cls(
            id=s.id,
            scenario_id=s.scenario_id,
            scenario_title=scenario.title,
            exam=scenario.exam,
            level=s.level,
            explain_lang=s.explain_lang,
            status=s.status,
            summary=SessionSummary.model_validate(s.summary) if s.summary else None,
            turns=[TurnOut.of(t, tts_enabled=tts_enabled) for t in s.turns],
            created_at=as_utc(s.created_at),
        )


class SessionListItem(BaseModel):
    id: str
    scenario_id: str
    scenario_title: str
    level: Level
    status: str
    created_at: datetime


class ConfigOut(BaseModel):
    demo_mode: bool
    tts_mode: str  # "server" or "browser"
    tts_voice: str
    stt: str
    llm: str
    levels: list[str]
    explain_langs: dict[str, str]
    max_audio_bytes: int
    evaluation_interval_hours: float
    version: str


# --- Accounts -----------------------------------------------------------------------------


class SignupIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)
    display_name: str = Field(default="", max_length=80)


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)


class MeOut(BaseModel):
    authenticated: bool
    learner_id: str | None = None
    email: str | None = None
    display_name: str = ""


# --- Profile and journey ------------------------------------------------------------------


class ProfileIn(BaseModel):
    target_level: Level = "B1"
    target_exam: TargetExam = "goethe"
    exam_date: date | None = None
    ausbildung_field: str = Field(default="", max_length=120)
    interests: str = Field(default="", max_length=300)
    explain_lang: ExplainLang = "fr"
    weekly_goal_min: int = Field(default=120, ge=15, le=1500)


class ProfileOut(ProfileIn):
    exists: bool = True
    placement_level: str | None = None
    placement_done_at: datetime | None = None


class CriterionOut(BaseModel):
    level: float | None
    label: str
    comment: str = ""


class EtaOut(BaseModel):
    weeks_min: float
    weeks_max: float
    basis: Literal["measured", "coach", "reached"]


class RecommendedOut(BaseModel):
    id: str
    title: str
    level: Level
    why: str = ""


class EvaluationOut(BaseModel):
    date: datetime
    kind: str
    answers_count: int
    theta: float | None
    level_label: str
    criteria: dict[str, CriterionOut]
    weakest: str | None
    confidence: str
    readiness_pct: int | None
    interview_pct: int | None
    eta: EtaOut | None
    summary: str
    progress_note: str
    message: str
    strengths: list[str]
    focus_next: list[FocusItem]
    recommended: RecommendedOut | None


class StatsOut(BaseModel):
    streak_days: int
    minutes_7d: float
    answers_7d: int
    total_answers: int


class TimelinePoint(BaseModel):
    date: datetime
    theta: float


class JourneyOut(BaseModel):
    profile: ProfileOut | None
    placement_done: bool
    target_level: Level
    evaluation: EvaluationOut | None
    practice_level: Level | None  # the level the situations should be practised at now
    pending_answers: int
    next_evaluation_at: datetime | None
    evaluating: bool
    due_now: bool
    timeline: list[TimelinePoint]
    stats: StatsOut
    due_reviews: int


class ContextFileOut(BaseModel):
    name: str
    title: str
    updated_at: datetime | None
    content: str


class ContextOut(BaseModel):
    files: list[ContextFileOut]


# --- Dictionary and review ----------------------------------------------------------------


class DictionaryOut(BaseModel):
    key: str
    query: str
    heard: str | None  # what speech recognition understood, for a spoken query
    cached: bool
    result: DictionaryResult
    audio: list[str]  # one URL per text of `result.speakable()`, in the same order


class CardOut(BaseModel):
    id: str
    kind: str
    front: str
    back: str
    example: str
    source: str
    due_at: datetime
    interval_days: float
    reps: int

    @classmethod
    def of(cls, c: ReviewCardRow) -> CardOut:
        return cls(
            id=c.id,
            kind=c.kind,
            front=c.front,
            back=c.back,
            example=c.example or "",
            source=c.source,
            due_at=as_utc(c.due_at),
            interval_days=c.interval_days,
            reps=c.reps,
        )


class CardsOut(BaseModel):
    cards: list[CardOut]
    due: int


class GradeIn(BaseModel):
    grade: Literal["again", "good", "easy"]


# --- Custom scenarios and corrections -----------------------------------------------------


class CustomScenarioOut(BaseModel):
    id: str
    title: str
    description: str
    level: Level
    explain_lang: ExplainLang
    base_scenario_id: str | None
    request: str
    heard: str | None = None  # what speech recognition understood, for a spoken request
    revisions_left: int
    practice_count: int
    last_practiced_at: datetime | None
    created_at: datetime

    @classmethod
    def of(cls, row: CustomScenarioRow, heard: str | None = None) -> CustomScenarioOut:
        return cls(
            id=row.id,
            title=row.title,
            description=row.description,
            level=row.level,
            explain_lang=row.explain_lang,
            base_scenario_id=row.base_scenario_id,
            request=row.request,
            heard=heard,
            revisions_left=max(0, MAX_CUSTOM_REVISIONS - row.revisions),
            practice_count=row.practice_count,
            last_practiced_at=as_utc(row.last_practiced_at) if row.last_practiced_at else None,
            created_at=as_utc(row.created_at),
        )


class CorrectionOut(BaseModel):
    id: str
    input_mode: str
    text: str
    result: TextCorrection
    audio: dict[str, str]  # "corrected" / "improved" -> URL, when the server speaks
    created_at: datetime

    @classmethod
    def of(cls, row: CorrectionRow, *, tts_enabled: bool) -> CorrectionOut:
        result = TextCorrection.model_validate(row.result)
        audio = {
            part: f"/api/corrections/{row.id}/audio?part={part}" for part in result.speakable()
        }
        return cls(
            id=row.id,
            input_mode=row.input_mode,
            text=row.text,
            result=result,
            audio=audio if tts_enabled else {},
            created_at=as_utc(row.created_at),
        )


class CorrectionListItem(BaseModel):
    id: str
    input_mode: str
    excerpt: str
    errors: int
    created_at: datetime

    @classmethod
    def of(cls, row: CorrectionRow) -> CorrectionListItem:
        text = " ".join(row.text.split())
        return cls(
            id=row.id,
            input_mode=row.input_mode,
            excerpt=text if len(text) <= 90 else text[:89] + "…",
            errors=len((row.result or {}).get("errors") or []),
            created_at=as_utc(row.created_at),
        )


class CorrectionReviewIn(BaseModel):
    kind: Literal["error", "expression"]
    index: int = Field(ge=0, le=50)


class WordIn(BaseModel):
    de: str = Field(min_length=1, max_length=120)
    meaning: str = Field(default="", max_length=300)
    example: str = Field(default="", max_length=300)
