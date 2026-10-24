"""Domain types shared by services and the API.

`TutorFeedback`, `SessionSummary`, `DailyEvaluation` and `DictionaryResult` are
also the JSON contracts the LLM must follow; they are validated before anything
is stored or returned.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

Level = Literal["A1", "A2", "B1", "B2"]
LEVELS: tuple[Level, ...] = ("A1", "A2", "B1", "B2")
# Numeric CEFR scale used by the learner model: A1=1 ... B2=4, C1=5.
LEVEL_INDEX: dict[str, int] = {"A1": 1, "A2": 2, "B1": 3, "B2": 4, "C1": 5}
ExplainLang = Literal["fr", "ar", "en"]
InputMode = Literal["voice", "text"]
TargetExam = Literal["goethe", "telc", "osd"]
ScenarioKind = Literal["roleplay", "placement"]

EXPLAIN_LANG_NAMES: dict[str, str] = {
    "fr": "French",
    "ar": "Modern Standard Arabic (simple words)",
    "en": "English",
}

EXAM_NAMES: dict[str, str] = {"goethe": "Goethe-Zertifikat", "telc": "telc", "osd": "ÖSD"}


class LearnerContext(BaseModel):
    """What the tutor knows about the learner, refreshed by the daily evaluation."""

    target_level: str = "B1"
    target_exam: str = "goethe"
    exam_date: str = ""
    ausbildung_field: str = ""
    interests: str = ""
    theta: float | None = None
    level_label: str = ""
    weakest: str = ""
    focus: list[str] = Field(default_factory=list)
    watch: list[str] = Field(default_factory=list)
    coach_notes: str = ""


class Scenario(BaseModel):
    id: str
    title: str
    summary: dict[str, str]
    exam: str
    levels: list[Level]
    address_form: Literal["Sie", "du"]
    tutor_role: str
    goal: str
    opening: dict[str, str]
    question_ideas: list[str]
    kind: ScenarioKind = "roleplay"
    interview: bool = False  # answers here also count towards interview readiness

    def opening_for(self, level: Level) -> str:
        if level in self.opening:
            return self.opening[level]
        # Nearest available level, preferring the easier one.
        for candidate in LEVELS:
            if candidate in self.opening:
                return self.opening[candidate]
        raise ValueError(f"Scenario {self.id} has no opening line")

    def nearest_level(self, level: Level) -> Level:
        """The scenario level closest to `level` (ties go to the easier one)."""
        wanted = LEVEL_INDEX[level]
        return min(self.levels, key=lambda lv: (abs(LEVEL_INDEX[lv] - wanted), LEVEL_INDEX[lv]))


class ErrorItem(BaseModel):
    type: str = "grammar"
    original: str = ""
    fix: str = ""
    explanation: str = ""


class Correction(BaseModel):
    has_errors: bool = False
    corrected: str = ""
    errors: list[ErrorItem] = Field(default_factory=list)

    @field_validator("errors", mode="before")
    @classmethod
    def _drop_empty(cls, value: object) -> object:
        if isinstance(value, list):
            return [e for e in value if isinstance(e, dict) and (e.get("original") or e.get("fix"))]
        return value


class VocabItem(BaseModel):
    de: str
    meaning: str = ""


class TutorFeedback(BaseModel):
    reply: str = Field(min_length=1)
    reply_translation: str = ""
    correction: Correction = Field(default_factory=Correction)
    better_version: str = ""
    vocabulary: list[VocabItem] = Field(default_factory=list, max_length=6)

    @field_validator("vocabulary", mode="before")
    @classmethod
    def _cap_vocab(cls, value: object) -> object:
        return value[:6] if isinstance(value, list) else value


class RecurringError(BaseModel):
    pattern: str
    example: str = ""
    fix: str = ""


class SessionSummary(BaseModel):
    overall_comment: str
    estimated_level: str = ""
    strengths: list[str] = Field(default_factory=list)
    recurring_errors: list[RecurringError] = Field(default_factory=list)
    vocabulary: list[VocabItem] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)


def _cap(limit: int):  # noqa: ANN202
    """Build a `mode="before"` validator that truncates a list instead of rejecting it."""

    def cap(cls, value: object) -> object:  # noqa: ANN001
        return value[:limit] if isinstance(value, list) else value

    return classmethod(cap)


def _clip(limit: int):  # noqa: ANN202
    """Build a `mode="before"` validator that trims and shortens text instead of rejecting it."""

    def clip(cls, value: object) -> object:  # noqa: ANN001
        return " ".join(value.split())[:limit] if isinstance(value, str) else value

    return classmethod(clip)


# --- Custom scenarios (described by the learner) ----------------------------------------

CUSTOM_PREFIX = "custom:"
CUSTOM_EXAM = "Situation personnalisée"
MAX_CUSTOM_REVISIONS = 5  # each revision is one LLM call: protect the free-tier quota


class ScenarioProposal(BaseModel):
    """What the learner confirms before practising: a title and a short description."""

    title: str = Field(min_length=1)
    description: str = Field(min_length=1)

    _clip_title = field_validator("title", mode="before")(_clip(80))
    _clip_description = field_validator("description", mode="before")(_clip(300))


class ScenarioSpec(BaseModel):
    """The role-play behind a confirmed proposal, generated when it is first practised."""

    tutor_role: str = Field(min_length=1)
    goal: str = Field(min_length=1)
    address_form: Literal["Sie", "du"] = "Sie"
    opening: str = Field(min_length=1)
    question_ideas: list[str] = Field(min_length=1)
    interview: bool = False

    _clip_role = field_validator("tutor_role", mode="before")(_clip(400))
    _clip_goal = field_validator("goal", mode="before")(_clip(400))
    _clip_opening = field_validator("opening", mode="before")(_clip(300))
    _cap_ideas = field_validator("question_ideas", mode="before")(_cap(8))

    @field_validator("address_form", mode="before")
    @classmethod
    def _address(cls, value: object) -> object:
        return "du" if str(value or "").strip().lower() == "du" else "Sie"

    @field_validator("question_ideas")
    @classmethod
    def _clean_ideas(cls, value: list[str]) -> list[str]:
        ideas = [" ".join(q.split())[:200] for q in value if q and q.strip()]
        if not ideas:
            raise ValueError("at least one question idea")
        return ideas

    def to_scenario(
        self, *, scenario_id: str, title: str, description: str, level: Level, explain_lang: str
    ) -> Scenario:
        return Scenario(
            id=scenario_id,
            title=title,
            summary={explain_lang: description},
            exam=CUSTOM_EXAM,
            levels=[level],
            address_form=self.address_form,
            tutor_role=self.tutor_role,
            goal=self.goal,
            opening={level: self.opening},
            question_ideas=self.question_ideas,
            interview=self.interview,
        )


# --- Text corrections ("Corrections et notes") -------------------------------------------


class ExpressionItem(BaseModel):
    """Correct but unnatural German: what the learner said and what a German would say."""

    original: str = ""
    better: str = ""
    explanation: str = ""
    kind: str = "unnatural"  # literal_translation | unnatural | register | false_friend


class TextCorrection(BaseModel):
    corrected_text: str = ""
    has_errors: bool = False
    errors: list[ErrorItem] = Field(default_factory=list)
    expressions: list[ExpressionItem] = Field(default_factory=list)
    improved_version: str = ""
    overall_comment: str = ""
    estimated_level: str = ""
    strengths: list[str] = Field(default_factory=list)
    tips: list[str] = Field(default_factory=list)
    vocabulary: list[VocabItem] = Field(default_factory=list)

    _cap_errors = field_validator("errors", mode="before")(_cap(30))
    _cap_expressions = field_validator("expressions", mode="before")(_cap(10))
    _cap_strengths = field_validator("strengths", mode="before")(_cap(3))
    _cap_tips = field_validator("tips", mode="before")(_cap(3))
    _cap_vocab = field_validator("vocabulary", mode="before")(_cap(6))

    @field_validator("errors", mode="after")
    @classmethod
    def _drop_empty_errors(cls, value: list[ErrorItem]) -> list[ErrorItem]:
        return [e for e in value if e.original or e.fix]

    @field_validator("expressions", mode="after")
    @classmethod
    def _drop_empty_expressions(cls, value: list[ExpressionItem]) -> list[ExpressionItem]:
        return [e for e in value if e.original and e.better]

    def speakable(self) -> dict[str, str]:
        """German texts the audio endpoint may read aloud, by name."""
        parts = {"corrected": self.corrected_text, "improved": self.improved_version}
        return {name: text for name, text in parts.items() if text.strip()}


# --- Daily evaluation (the learner model's only LLM input) ----------------------------

# Goethe speaking criteria. Pronunciation is judged as "fluency" from Whisper signals.
CRITERIA: tuple[str, ...] = ("task", "coherence", "vocabulary", "grammar", "fluency")


class CriterionJudgement(BaseModel):
    """A level on the numeric CEFR scale (1.0 = A1 ... 5.0 = C1), or None without evidence."""

    level: float | None = None
    comment: str = ""

    @field_validator("level", mode="before")
    @classmethod
    def _parse_level(cls, value: object) -> object:
        if value is None or value == "":
            return None
        if isinstance(value, str):
            text = value.strip().upper()
            if text[:2] in LEVEL_INDEX:  # "A2" or "A2+" instead of a number
                return float(LEVEL_INDEX[text[:2]]) + (0.5 if text.endswith("+") else 0.0)
            value = text.replace(",", ".")
        try:
            return max(0.5, min(5.0, float(value)))
        except (TypeError, ValueError):
            return None


class FocusItem(BaseModel):
    title: str = Field(min_length=1)
    why: str = ""
    how: str = ""
    scenario_id: str = ""


class KnowItem(BaseModel):
    topic: str = Field(min_length=1)
    rule: str = ""
    wrong: str = ""
    right: str = ""


class EtaRange(BaseModel):
    min: float = Field(ge=0, le=520)
    max: float = Field(ge=0, le=520)


class DailyEvaluation(BaseModel):
    criteria: dict[str, CriterionJudgement] = Field(default_factory=dict)
    interview: CriterionJudgement = Field(default_factory=CriterionJudgement)
    confidence: Literal["low", "medium", "high"] = "low"
    summary: str = Field(min_length=1)
    progress_note: str = ""
    strengths: list[str] = Field(default_factory=list)
    focus_next: list[FocusItem] = Field(default_factory=list)
    need_to_know: list[KnowItem] = Field(default_factory=list)
    vocabulary: list[VocabItem] = Field(default_factory=list)
    eta_weeks: EtaRange | None = None
    message: str = ""
    coach_notes: str = ""

    _cap_strengths = field_validator("strengths", mode="before")(_cap(3))
    _cap_focus = field_validator("focus_next", mode="before")(_cap(3))
    _cap_know = field_validator("need_to_know", mode="before")(_cap(6))
    _cap_vocab = field_validator("vocabulary", mode="before")(_cap(8))

    @field_validator("criteria", mode="before")
    @classmethod
    def _known_criteria(cls, value: object) -> object:
        if isinstance(value, dict):
            return {k: v for k, v in value.items() if k in CRITERIA and isinstance(v, dict)}
        return value

    @field_validator("confidence", mode="before")
    @classmethod
    def _confidence(cls, value: object) -> object:
        text = str(value or "").strip().lower()
        return text if text in {"low", "medium", "high"} else "low"

    @field_validator("eta_weeks", mode="before")
    @classmethod
    def _eta(cls, value: object) -> object:
        if not isinstance(value, dict):
            return None
        try:
            lo, hi = sorted((float(value["min"]), float(value["max"])))
        except (KeyError, TypeError, ValueError):
            return None
        return {"min": lo, "max": hi} if 0 <= lo and hi <= 520 else None

    def has_levels(self) -> bool:
        return any(c.level is not None for c in self.criteria.values())


# --- Dictionary --------------------------------------------------------------------------


class DictExample(BaseModel):
    de: str = Field(min_length=1)
    tr: str = ""


class DictEntry(BaseModel):
    de: str = Field(min_length=1)
    pos: str = ""
    gender: str = ""
    plural: str = ""
    forms: str = ""
    meaning: str = ""
    usage: str = ""  # register: neutral, formal, informal
    examples: list[DictExample] = Field(default_factory=list)
    collocations: list[str] = Field(default_factory=list)
    note: str = ""

    _cap_examples = field_validator("examples", mode="before")(_cap(3))
    _cap_collocations = field_validator("collocations", mode="before")(_cap(4))


class DictionaryResult(BaseModel):
    query: str = ""
    detected_language: str = ""
    did_you_mean: str = ""
    entries: list[DictEntry] = Field(min_length=1)

    _cap_entries = field_validator("entries", mode="before")(_cap(2))

    def speakable(self) -> list[str]:
        """German strings the audio endpoint may read aloud, in a stable order."""
        texts: list[str] = []
        for entry in self.entries:
            texts.append(entry.de)
            texts.extend(ex.de for ex in entry.examples)
        return texts
