"""Deterministic offline providers.

Used by the test suite and as a "demo mode" when no API key is configured, so
the whole app (UI, persistence, flow) runs without any network access.
"""

from __future__ import annotations

import json
import re

from app.providers.base import ChatMessage, Segment, Transcript

DEMO_NOTE = "Mode démo : ajoute GROQ_API_KEY dans .env pour un vrai tuteur IA."

# A few classic mistakes of French- and Arabic-speaking learners, for the demo tutor.
_RULES: list[tuple[re.Pattern[str], str, str, str]] = [
    (
        re.compile(r"\bich habe (\d+) jahre? alt\b", re.I),
        r"ich bin \1 Jahre alt",
        "verb",
        "L'âge se dit avec « sein » : ich bin 25 Jahre alt (pas « haben » comme en français).",
    ),
    (
        re.compile(r"\bich bin geboren in (\w+)", re.I),
        r"ich bin in \1 geboren",
        "word_order",
        "Le participe « geboren » va à la fin : Ich bin in Casablanca geboren.",
    ),
    (
        re.compile(r"\bich komme von (\w+)", re.I),
        r"ich komme aus \1",
        "preposition",
        "Pour l'origine (pays, ville), on utilise « aus » : Ich komme aus Marokko.",
    ),
]


class FakeSTT:
    name = "fake"

    def __init__(self, text: str = "Ich habe 24 Jahre alt und ich komme von Marokko.") -> None:
        self.text = text
        self.languages: list[str | None] = []

    async def transcribe(
        self,
        audio: bytes,
        *,
        filename: str,
        content_type: str,
        language: str | None,
        prompt: str | None = None,
    ) -> Transcript:
        self.languages.append(language)
        # Two segments with a one-second pause: realistic input for the fluency metrics.
        segments = (
            Segment(start=0.2, end=2.0, avg_logprob=-0.25, no_speech_prob=0.01),
            Segment(start=3.0, end=4.6, avg_logprob=-0.35, no_speech_prob=0.02),
        )
        return Transcript(
            text=self.text, language=language or "german", duration_s=5.0, segments=segments
        )


class FakeChat:
    name = "fake"

    def __init__(self) -> None:
        self.calls: list[list[ChatMessage]] = []

    async def complete(
        self,
        messages: list[ChatMessage],
        *,
        json_mode: bool = False,
        temperature: float = 0.4,
        max_tokens: int = 800,
    ) -> str:
        self.calls.append(messages)
        system = messages[0].content if messages else ""
        if "TASK: SESSION_SUMMARY" in system:
            return json.dumps(self._summary(), ensure_ascii=False)
        if "TASK: DAILY_EVALUATION" in system:
            return json.dumps(self._evaluation(messages[-1].content), ensure_ascii=False)
        if "TASK: DICTIONARY" in system:
            return json.dumps(self._dictionary(messages[-1].content), ensure_ascii=False)
        if "TASK: SCENARIO_PROPOSAL" in system:
            return json.dumps(self._proposal(messages[-1].content), ensure_ascii=False)
        if "TASK: SCENARIO_SPEC" in system:
            return json.dumps(self._spec(messages[-1].content), ensure_ascii=False)
        if "TASK: TEXT_CORRECTION" in system:
            return json.dumps(self._correction(messages[-1].content), ensure_ascii=False)
        return json.dumps(self._turn(messages, system), ensure_ascii=False)

    @staticmethod
    def _proposal(user: str) -> dict:
        if "CHANGE REQUEST:" in user:
            change = user.split("CHANGE REQUEST:", 1)[1].split("\n", 1)[0].strip()
            return {
                "title": "Termin beim Arzt vereinbaren",
                "description": f"(démo) Situation modifiée : {change}. {DEMO_NOTE}",
            }
        request = user.split("LEARNER'S REQUEST:", 1)[-1].strip()
        return {
            "title": "Termin beim Arzt",
            "description": f"(démo) Tu pratiques : {request} {DEMO_NOTE}",
        }

    @staticmethod
    def _spec(user: str) -> dict:
        title = user.split("TITLE:", 1)[-1].split("\n", 1)[0].strip()
        return {
            "tutor_role": f"A friendly receptionist (demo partner) for the situation: {title}.",
            "goal": "The learner explains what they need and agrees on a solution.",
            "address_form": "Sie",
            "opening": "Guten Tag! Was kann ich für Sie tun?",
            "question_ideas": [
                "Wie ist Ihr Name, bitte?",
                "Wann haben Sie Zeit?",
                "Haben Sie noch eine Frage?",
            ],
            "interview": False,
        }

    def _correction(self, user: str) -> dict:
        text = user.split("LEARNER'S TEXT:", 1)[-1].strip()
        corrected, errors = self._apply_rules(text)
        return {
            "corrected_text": corrected if errors else text,
            "has_errors": bool(errors),
            "errors": errors,
            "expressions": [
                {
                    "original": "Ich mache eine Pause",
                    "better": "Ich mache kurz Pause",
                    "explanation": "(démo) Plus naturel à l'oral.",
                    "kind": "unnatural",
                }
            ],
            "improved_version": corrected or text,
            "overall_comment": f"Bon texte ! {DEMO_NOTE}",
            "estimated_level": "A2",
            "strengths": ["Phrases courtes et claires."],
            "tips": ["Révise « sein » pour l'âge."],
            "vocabulary": [{"de": "die Ausbildung", "meaning": "la formation professionnelle"}],
        }

    @staticmethod
    def _apply_rules(text: str) -> tuple[str, list[dict]]:
        """Correct the classic mistakes of `_RULES` found in `text`."""
        corrected, errors = text, []
        for pattern, repl, kind, explanation in _RULES:
            match = pattern.search(corrected)
            if match:
                fixed = pattern.sub(repl, match.group(0))
                errors.append(
                    {
                        "type": kind,
                        "original": match.group(0),
                        "fix": fixed,
                        "explanation": explanation,
                    }
                )
                corrected = corrected.replace(match.group(0), fixed)
        if corrected:
            corrected = corrected[0].upper() + corrected[1:]
        return corrected, errors

    @staticmethod
    def _evaluation(user: str) -> dict:
        spoke = "mode=voice" in user
        return {
            "criteria": {
                "task": {"level": 1.9, "comment": "Tu réponds aux questions simples."},
                "coherence": {"level": 1.6, "comment": "Peu de connecteurs."},
                "vocabulary": {"level": 1.8, "comment": "Vocabulaire de base."},
                "grammar": {"level": 1.5, "comment": "Confusion haben / sein."},
                "fluency": {"level": 1.7 if spoke else None, "comment": "Débit lent."},
            },
            "interview": {"level": None, "comment": ""},
            "confidence": "low",
            "summary": f"Niveau A1 solide, l'A2 approche. {DEMO_NOTE}",
            "progress_note": "",
            "strengths": ["Tu réponds avec des phrases complètes."],
            "focus_next": [
                {
                    "title": "L'âge avec « sein »",
                    "why": "Erreur répétée.",
                    "how": "Refais « Se présenter » et dis ton âge trois fois.",
                    "scenario_id": "sich-vorstellen",
                }
            ],
            "need_to_know": [
                {
                    "topic": "L'âge",
                    "rule": "On dit « ich bin … Jahre alt », jamais « ich habe ».",
                    "wrong": "Ich habe 24 Jahre alt.",
                    "right": "Ich bin 24 Jahre alt.",
                }
            ],
            "vocabulary": [{"de": "die Ausbildung", "meaning": "la formation professionnelle"}],
            "eta_weeks": {"min": 20, "max": 30},
            "message": "Continue comme ça, un peu chaque jour !",
            "coach_notes": "Apprenant motivé, vise une Ausbildung. Confond haben et sein.",
        }

    @staticmethod
    def _dictionary(user: str) -> dict:
        query = user.split("QUERY:", 1)[-1].strip() or "Termin"
        return {
            "query": query,
            "detected_language": "de",
            "did_you_mean": "",
            "entries": [
                {
                    "de": query,
                    "pos": "phrase",
                    "meaning": f"(démo) traduction de « {query} »",
                    "examples": [
                        {"de": f"Ich lerne das Wort {query}.", "tr": "J'apprends ce mot."}
                    ],
                    "collocations": [],
                    "note": DEMO_NOTE,
                }
            ],
        }

    def _turn(self, messages: list[ChatMessage], system: str) -> dict:
        learner = next((m.content for m in reversed(messages) if m.role == "user"), "")
        learner = learner.split("LEARNER SAID:", 1)[-1].strip()
        questions = re.findall(r"^- (.+)$", system.split("QUESTION_IDEAS:", 1)[-1], re.M)
        asked = sum(1 for m in messages if m.role == "user")
        question = questions[asked % len(questions)] if questions else "Und was machen Sie gern?"

        corrected, errors = self._apply_rules(learner)

        return {
            "reply": f"Danke! {question}",
            "reply_translation": f"Merci ! ({DEMO_NOTE})",
            "correction": {
                "has_errors": bool(errors),
                "corrected": corrected if errors else "",
                "errors": errors,
            },
            "better_version": "",
            "vocabulary": [{"de": "die Ausbildung", "meaning": "la formation professionnelle"}],
        }

    @staticmethod
    def _summary() -> dict:
        return {
            "overall_comment": f"Bonne séance ! {DEMO_NOTE}",
            "estimated_level": "A1",
            "strengths": ["Tu réponds avec des phrases complètes."],
            "recurring_errors": [
                {
                    "pattern": "« haben » au lieu de « sein » pour l'âge",
                    "example": "Ich habe 24 Jahre alt.",
                    "fix": "Ich bin 24 Jahre alt.",
                }
            ],
            "vocabulary": [{"de": "die Ausbildung", "meaning": "la formation professionnelle"}],
            "next_steps": ["Refais le scénario « Se présenter » demain."],
        }


class FakeTTS:
    name = "fake"
    media_type = "audio/mpeg"

    def __init__(self) -> None:
        self.calls = 0

    async def synthesize(self, text: str, *, voice: str, rate: str) -> bytes:
        self.calls += 1
        # A tiny valid MPEG frame header followed by padding; enough for tests.
        return b"\xff\xfb\x90\x64" + text.encode("utf-8")[:64].ljust(64, b"\x00")
