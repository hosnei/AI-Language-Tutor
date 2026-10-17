"""Unit tests for the deterministic parts of the learner model (no LLM, no database)."""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta

import pytest

from app.domain.models import DailyEvaluation, DictionaryResult
from app.providers.base import Segment, Transcript
from app.services import metrics, progress
from app.services.evaluation import sample_evenly
from app.services.review import card_key, next_schedule

NOW = datetime(2026, 10, 17, 9, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("theta", "label"),
    [
        (None, "?"),
        (0.6, "pré-A1"),
        (0.8, "A1-"),
        (1.5, "A1+"),
        (1.9, "A2-"),
        (2.0, "A2"),
        (2.49, "A2"),
        (2.6, "A2+"),
        (2.8, "B1-"),
        (3.0, "B1"),
        (4.9, "C1-"),
        (5.3, "C1"),
    ],
)
def test_level_label(theta: float | None, label: str) -> None:
    assert progress.level_label(theta) == label


def test_blend_weights_new_judgement_by_evidence() -> None:
    assert progress.blend(None, 2.4, 3) == 2.4  # first evaluation: taken as is
    assert progress.blend(2.0, None, 10) == 2.0  # no evidence today: keep the previous level
    assert progress.blend(2.0, 3.0, 4) == 2.3  # few answers: weight 0.3
    assert progress.blend(2.0, 3.0, 10) == 2.5  # 10 answers: weight 0.5
    assert progress.blend(2.0, 3.0, 40) == 2.8  # many answers: capped at 0.8


@pytest.mark.parametrize(
    ("theta", "target", "pct"),
    [(None, "B1", None), (1.5, "B1", 0), (2.5, "B1", 50), (3.2, "B1", 100), (3.5, "B2", 50)],
)
def test_readiness_pct(theta: float | None, target: str, pct: int | None) -> None:
    assert progress.readiness_pct(theta, target) == pct


def test_practice_level_is_nearest_level_capped_at_target() -> None:
    assert progress.practice_level(None, "B1") == "A1"
    assert progress.practice_level(2.4, "B1") == "A2"
    assert progress.practice_level(2.6, "B1") == "B1"
    assert progress.practice_level(3.8, "B1") == "B1"
    assert progress.practice_level(3.8, "B2") == "B2"


def test_projection_from_measured_trend() -> None:
    # +0.2 level per 2 hours of practice = 0.1 per hour; gap 0.6 = 6 hours; 2 hours a week.
    points = [(0.0, 2.0), (120.0, 2.2), (240.0, 2.4)]
    projection = progress.project(points, 2.4, "B1", weekly_minutes=120)
    assert projection is not None
    assert math.isclose(projection.gain_per_hour, 0.1)
    assert projection.weeks == 3.0


def test_projection_refuses_to_guess() -> None:
    flat = [(0.0, 2.0), (120.0, 2.0), (240.0, 1.9)]
    assert progress.project(flat, 2.0, "B1", 120) is None  # no positive trend
    assert progress.project(flat[:2], 2.0, "B1", 120) is None  # too few points
    rising = [(0.0, 2.0), (120.0, 2.2), (240.0, 2.4)]
    assert progress.project(rising, 2.4, "B1", weekly_minutes=0) is None  # no practice
    reached = progress.project(rising, 3.1, "B1", 120)
    assert reached is not None and reached.weeks == 0


def test_speech_metrics_from_whisper_segments() -> None:
    transcript = Transcript(
        text="Äh ich wohne seit zwei Jahren in Rabat",
        duration_s=5.0,
        segments=(
            Segment(start=0.2, end=2.0, avg_logprob=-0.2),
            Segment(start=3.0, end=4.6, avg_logprob=-0.4),
            Segment(start=4.6, end=4.9, avg_logprob=-3.0, no_speech_prob=0.9),  # noise, dropped
        ),
    )
    m = metrics.speech_metrics(transcript)
    assert m is not None
    assert m["speaking_s"] == 3.4
    assert m["pauses"] == 1  # the 1-second gap
    assert m["fillers"] == 1 and m["words"] == 7  # "Äh" is a filler, not a word
    assert m["wpm"] == round(7 / (3.4 / 60))
    expected = (1.8 * math.exp(-0.2) + 1.6 * math.exp(-0.4)) / 3.4
    assert m["confidence"] == round(expected, 2)
    assert metrics.speech_metrics(Transcript(text="Hallo")) is None  # no timing at all


def test_text_metrics_counts_structures() -> None:
    m = metrics.text_metrics(
        [
            "Ich lerne Deutsch, weil ich eine Ausbildung machen möchte.",
            "Deshalb würde ich gern nach Deutschland gehen.",
        ]
    )
    assert m["answers"] == 2 and m["words"] == 16
    assert m["subordinate_clauses_per_100w"] == round(100 / 16, 1)  # weil
    assert m["konjunktiv2_uses"] == 2  # möchte, würde
    assert m["connectors_per_100w"] == round(100 / 16, 1)  # deshalb
    assert 0 < m["lexical_variety"] <= 1


def test_error_stats_finds_repeated_mistakes() -> None:
    wrong = {
        "correction": {
            "has_errors": True,
            "errors": [{"type": "verb", "original": "Ich habe 24", "fix": "Ich bin 24"}],
        }
    }
    stats = metrics.error_stats([wrong, wrong, {"correction": {"has_errors": False}}], 30)
    assert stats["errors"] == 2 and stats["by_type"] == {"verb": 2}
    assert stats["answers_without_error"] == 1
    assert stats["repeated"] == [{"wrong": "ich habe 24", "right": "Ich bin 24", "count": 2}]


def test_practice_minutes_and_streak() -> None:
    times = [
        ("s1", NOW),
        ("s1", NOW + timedelta(minutes=9)),
        ("s2", NOW + timedelta(hours=2)),  # a single answer counts one minute
        ("s3", NOW + timedelta(hours=5)),
        ("s3", NOW + timedelta(hours=7)),  # capped at 45 minutes per session
    ]
    assert metrics.practice_minutes(times) == 10 + 1 + 45
    today = date(2026, 10, 17)
    days = {today - timedelta(days=d) for d in (1, 2, 3, 5)}
    assert metrics.streak_days(days, today) == 3  # today not done yet: streak still alive
    assert metrics.streak_days(days | {today}, today) == 4
    assert metrics.streak_days({today - timedelta(days=3)}, today) == 0


def test_spaced_repetition_schedule() -> None:
    s = next_schedule(interval_days=0, ease=2.5, reps=0, lapses=0, grade="good", now=NOW)
    assert (s.interval_days, s.reps) == (1.0, 1)
    s = next_schedule(interval_days=1, ease=2.5, reps=1, lapses=0, grade="good", now=NOW)
    assert s.interval_days == 3.0
    s = next_schedule(interval_days=3, ease=2.5, reps=2, lapses=0, grade="good", now=NOW)
    assert s.interval_days == 7.5 and s.due_at == NOW + timedelta(days=7.5)
    again = next_schedule(interval_days=7.5, ease=2.5, reps=3, lapses=0, grade="again", now=NOW)
    assert (again.reps, again.lapses, again.ease) == (0, 1, 2.3)
    assert again.due_at == NOW + timedelta(minutes=10)
    easy = next_schedule(interval_days=0, ease=2.5, reps=0, lapses=0, grade="easy", now=NOW)
    assert easy.interval_days > 1 and easy.ease > 2.5


def test_card_key_ignores_case_and_punctuation() -> None:
    assert card_key("Ich habe 24 Jahre alt!") == card_key("ich habe  24 jahre alt")


def test_sample_evenly_keeps_order_and_both_ends() -> None:
    items = list(range(100))
    picked = sample_evenly(items, 5)
    assert picked == sorted(picked) and len(picked) == 5
    assert picked[0] == 0 and picked[-1] == 99
    assert sample_evenly(items[:3], 5) == [0, 1, 2]


def test_daily_evaluation_tolerates_llm_variations() -> None:
    judged = DailyEvaluation.model_validate(
        {
            "summary": "ok",
            "criteria": {
                "task": {"level": "A2+"},
                "grammar": {"level": "2,4"},
                "fluency": {"level": None},
                "invented": {"level": 3},
            },
            "confidence": "Medium",
            "focus_next": [{"title": f"t{i}"} for i in range(5)],
            "eta_weeks": {"min": 12, "max": 6},
        }
    )
    assert judged.criteria["task"].level == 2.5 and judged.criteria["grammar"].level == 2.4
    assert "invented" not in judged.criteria and judged.has_levels()
    assert judged.confidence == "medium" and len(judged.focus_next) == 3
    assert (judged.eta_weeks.min, judged.eta_weeks.max) == (6, 12)
    assert not DailyEvaluation.model_validate({"summary": "ok"}).has_levels()


async def test_background_evaluation_waits_out_a_busy_provider() -> None:
    import json

    from app.core.config import Settings
    from app.core.errors import ProviderBusyError
    from app.providers.base import ChatMessage
    from app.services.evaluation import EvaluationService

    class BusyOnce:
        name = "busy-once"
        calls = 0

        async def complete(self, messages, **kwargs) -> str:  # noqa: ANN001, ANN003
            self.calls += 1
            if self.calls == 1:
                raise ProviderBusyError("OTPM", headers={"Retry-After": "0"})
            return json.dumps({"summary": "ok", "criteria": {"task": {"level": 2.0}}})

    llm = BusyOnce()
    service = EvaluationService(
        settings=Settings(_env_file=None),
        journey=None,  # type: ignore[arg-type]
        profiles=None,  # type: ignore[arg-type]
        reviews=None,  # type: ignore[arg-type]
        catalog=None,  # type: ignore[arg-type]
        llm=llm,
    )
    judged, _ = await service._judge([ChatMessage("user", "x")])
    assert judged is not None and judged.criteria["task"].level == 2.0
    assert llm.calls == 2


def test_dictionary_speakable_order() -> None:
    result = DictionaryResult.model_validate(
        {"entries": [{"de": "der Termin", "examples": [{"de": "Ich habe einen Termin."}]}]}
    )
    assert result.speakable() == ["der Termin", "Ich habe einen Termin."]
