"""Deterministic measurements of the learner's answers. No LLM involved.

`speech_metrics` runs once per voice answer, because the audio is not kept: it turns
Whisper's timing and confidence into a few numbers saved with the answer.
Everything else runs once a day over all pending answers and is handed to the daily
evaluation as measured facts, so the LLM judges quality instead of counting.

The German patterns are heuristics (no parser): good for trends, not for grading
a single sentence.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from app.providers.base import Transcript

_WORD = re.compile(r"[A-Za-zÄÖÜäöüß]+(?:-[A-Za-zÄÖÜäöüß]+)*")
_FILLERS = re.compile(r"\b(?:ä+h+m*|ä+m+|e+h+m*|ö+h+m*|h+m+|mhm)\b", re.I)
_SUBORDINATORS = re.compile(
    r"\b(?:weil|dass|wenn|obwohl|ob|damit|nachdem|während|falls|bevor|seitdem|sodass)\b",
    re.I,
)
_KONJUNKTIV_II = re.compile(
    r"\b(?:würde|würdest|würden|würdet|könnte|könntest|könnten|hätte|hättest|hätten|"
    r"wäre|wärst|wären|möchte|möchtest|möchten|sollte|solltest|sollten|müsste|dürfte)\b",
    re.I,
)
_CONNECTORS = re.compile(
    r"\b(?:deshalb|deswegen|trotzdem|außerdem|zuerst|danach|dann|schließlich|denn|sondern|"
    r"zum beispiel|einerseits|andererseits|meiner meinung nach|zwar|jedoch|allerdings|"
    r"dennoch|folglich|daher|also)\b",
    re.I,
)

# Whisper segments are coarse; a gap this long between two of them is a real pause.
_PAUSE_GAP_S = 0.7
_SESSION_CAP_MIN = 45.0


def words(text: str) -> list[str]:
    return _WORD.findall(text)


def speech_metrics(transcript: Transcript) -> dict | None:
    """Fluency signals of one spoken answer, or None when the STT gave no timing."""
    segments = [
        s
        for s in transcript.segments
        if s.end > s.start and (s.no_speech_prob is None or s.no_speech_prob < 0.6)
    ]
    duration = transcript.duration_s or (segments[-1].end if segments else 0.0)
    if not duration:
        return None
    speaking = sum(s.end - s.start for s in segments) if segments else duration
    speaking = min(speaking, duration)
    n_words = len([w for w in words(transcript.text) if not _FILLERS.fullmatch(w)])
    pauses = sum(
        1 for a, b in zip(segments, segments[1:], strict=False) if b.start - a.end >= _PAUSE_GAP_S
    )

    confidence = None
    weighted = [(s.end - s.start, s.avg_logprob) for s in segments if s.avg_logprob is not None]
    if weighted:
        total = sum(d for d, _ in weighted)
        confidence = sum(d * math.exp(lp) for d, lp in weighted) / total if total else None

    return {
        "duration_s": round(duration, 1),
        "speaking_s": round(speaking, 1),
        "words": n_words,
        "wpm": round(n_words / (speaking / 60)) if speaking >= 1 else None,
        "pauses": pauses,
        "pause_ratio": round(max(0.0, 1 - speaking / duration), 2),
        "fillers": len(_FILLERS.findall(transcript.text)),
        "confidence": round(confidence, 2) if confidence is not None else None,
    }


def _mattr(tokens: list[str], window: int = 25) -> float | None:
    """Moving-average type/token ratio: lexical variety that does not drop with length."""
    if not tokens:
        return None
    if len(tokens) <= window:
        return len(set(tokens)) / len(tokens)
    ratios = [len(set(tokens[i : i + window])) / window for i in range(len(tokens) - window + 1)]
    return sum(ratios) / len(ratios)


def text_metrics(texts: list[str]) -> dict:
    tokens = [w.lower() for t in texts for w in words(t) if not _FILLERS.fullmatch(w)]
    n = len(tokens)
    joined = "\n".join(texts)
    per100 = (lambda count: round(100 * count / n, 1)) if n else (lambda _count: 0.0)
    variety = _mattr(tokens)
    return {
        "answers": len(texts),
        "words": n,
        "words_per_answer": round(n / len(texts), 1) if texts else 0.0,
        "subordinate_clauses_per_100w": per100(len(_SUBORDINATORS.findall(joined))),
        "connectors_per_100w": per100(len(_CONNECTORS.findall(joined))),
        "konjunktiv2_uses": len(_KONJUNKTIV_II.findall(joined)),
        "lexical_variety": round(variety, 2) if variety is not None else None,
    }


def error_stats(feedbacks: list[dict], total_words: int) -> dict:
    """Aggregate the tutor's corrections: which kinds of mistakes, and which ones repeat."""
    by_type: Counter[str] = Counter()
    pairs: Counter[tuple[str, str]] = Counter()
    correct = 0
    for fb in feedbacks:
        correction = (fb or {}).get("correction") or {}
        errors = correction.get("errors") or []
        if not correction.get("has_errors") or not errors:
            correct += 1
            continue
        for e in errors:
            by_type[str(e.get("type") or "grammar")] += 1
            original, fix = str(e.get("original") or "").strip(), str(e.get("fix") or "").strip()
            if original and fix:
                pairs[(original.lower(), fix)] += 1
    total = sum(by_type.values())
    return {
        "errors": total,
        "errors_per_100w": round(100 * total / total_words, 1) if total_words else 0.0,
        "answers_without_error": correct,
        "by_type": dict(by_type.most_common()),
        "repeated": [
            {"wrong": w, "right": r, "count": c} for (w, r), c in pairs.most_common(5) if c >= 2
        ],
    }


def speech_summary(samples: list[dict]) -> dict:
    """Average the per-answer speech signals of the voice answers of a period."""
    if not samples:
        return {"voice_answers": 0}

    def mean(key: str) -> float | None:
        values = [s[key] for s in samples if s.get(key) is not None]
        return sum(values) / len(values) if values else None

    total_words = sum(s.get("words") or 0 for s in samples)
    fillers = sum(s.get("fillers") or 0 for s in samples)
    wpm, pause_ratio, confidence = mean("wpm"), mean("pause_ratio"), mean("confidence")
    return {
        "voice_answers": len(samples),
        "minutes_spoken": round(sum(s.get("speaking_s") or 0 for s in samples) / 60, 1),
        "avg_wpm": round(wpm) if wpm is not None else None,
        "avg_pause_ratio": round(pause_ratio, 2) if pause_ratio is not None else None,
        "fillers_per_100w": round(100 * fillers / total_words, 1) if total_words else 0.0,
        "avg_confidence": round(confidence, 2) if confidence is not None else None,
    }


def practice_minutes(times: list[tuple[str, datetime]]) -> float:
    """Estimated practice time: per session, first to last answer plus one minute, capped."""
    by_session: dict[str, list[datetime]] = defaultdict(list)
    for session_id, at in times:
        by_session[session_id].append(at)
    total = 0.0
    for stamps in by_session.values():
        span = (max(stamps) - min(stamps)).total_seconds() / 60
        total += min(_SESSION_CAP_MIN, span + 1)
    return round(total, 1)


def streak_days(days: set[date], today: date) -> int:
    """Consecutive practice days ending today (or yesterday, if today is not done yet)."""
    day = today if today in days else today - timedelta(days=1)
    streak = 0
    while day in days:
        streak += 1
        day -= timedelta(days=1)
    return streak
