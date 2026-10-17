"""The learner model's arithmetic: levels, blending, readiness and time-to-target.

The ability scale θ is the numeric CEFR scale (A1 = 1.0, A2 = 2.0, B1 = 3.0,
B2 = 4.0, C1 = 5.0). The LLM judges each day's answers on that scale; this module
turns those judgements into stable numbers. It is pure and fully unit-tested.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from app.domain.models import LEVEL_INDEX, LEVELS, Level

_LABELS = ("A1", "A2", "B1", "B2", "C1")


def level_label(theta: float | None) -> str:
    """Nearest level with a modifier: 1.9 -> "A2-" (almost A2), 2.0 -> "A2", 2.6 -> "A2+".

    The "-" band is the last quarter before a level, so a learner the coach describes
    as "A2 with weak grammar" (criteria 2, 2, 2, 1.5, 2 -> 1.9) does not read "A1+".
    """
    if theta is None:
        return "?"
    if theta < 0.75:
        return "pré-A1"
    if theta >= 5.0:
        return "C1"
    base = math.floor(theta + 0.25)
    offset = theta - base
    if offset < 0:
        return _LABELS[base - 1] + "-"
    return _LABELS[base - 1] + ("+" if offset >= 0.5 else "")


def blend(previous: float | None, new: float | None, answers: int) -> float | None:
    """Move from the previous level towards today's judgement.

    The weight of the new judgement grows with the evidence behind it (number of answers
    in the period), from 0.3 for a handful of answers to 0.8 for twenty or more, so a
    single bad or great day does not swing the estimate.
    """
    if new is None:
        return previous
    if previous is None:
        return round(new, 2)
    weight = min(0.8, max(0.3, answers / 20))
    return round(previous + weight * (new - previous), 2)


def readiness_pct(theta: float | None, target: str) -> int | None:
    """Progress through the band below the target: θ = target - 1 is 0 %, θ >= target is 100 %."""
    if theta is None:
        return None
    goal = LEVEL_INDEX[target]
    return round(max(0.0, min(1.0, theta - (goal - 1))) * 100)


def practice_level(theta: float | None, target: str) -> Level:
    """The level to practise at: the nearest level to θ, never above the target."""
    if theta is None:
        return "A1"
    index = max(1, min(LEVEL_INDEX[target], round(theta)))
    return LEVELS[index - 1]


def weakest(criteria: dict[str, float | None]) -> str | None:
    rated = {k: v for k, v in criteria.items() if v is not None}
    return min(rated, key=rated.__getitem__) if rated else None


@dataclass(frozen=True)
class Projection:
    weeks: float
    gain_per_hour: float


def project(
    points: list[tuple[float, float]],
    theta: float,
    target: str,
    weekly_minutes: float,
) -> Projection | None:
    """Weeks to the target from the measured learning rate.

    `points` are (cumulative practice minutes, θ) of past evaluations. A least-squares
    line gives θ gained per practice hour; the remaining gap divided by that rate gives
    hours, and the learner's current weekly practice time turns hours into weeks.
    Returns None when progress is not measurable yet (too few points, no practice, or
    no positive trend). The caller decides how much history is "enough".
    """
    goal = LEVEL_INDEX[target]
    if theta >= goal:
        return Projection(weeks=0.0, gain_per_hour=0.0)
    if len(points) < 3 or weekly_minutes < 10:
        return None
    xs = [m / 60 for m, _ in points]
    ys = [t for _, t in points]
    mean_x, mean_y = sum(xs) / len(xs), sum(ys) / len(ys)
    var_x = sum((x - mean_x) ** 2 for x in xs)
    if var_x < 0.25:  # less than ~30 min of practice spread across the points
        return None
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)) / var_x
    if slope <= 0:
        return None
    hours_left = (goal - theta) / slope
    weeks = hours_left / (weekly_minutes / 60)
    return Projection(weeks=round(min(weeks, 520.0), 1), gain_per_hour=round(slope, 3))
