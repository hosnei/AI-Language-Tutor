"""Conversation use cases: start a session, take a turn, finish with a debrief.

This is the orchestration layer. It depends only on ports (STT, LLM, TTS
protocols) and the repository, never on HTTP or a concrete vendor.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from app.core.config import Settings
from app.core.errors import AppError, EmptyTranscriptError
from app.core.locks import KeyedLocks
from app.core.logging import log_event
from app.db.repositories import SessionRepository
from app.db.tables import SessionRow, TurnRow
from app.domain.models import (
    ExplainLang,
    InputMode,
    Level,
    SessionSummary,
    TutorFeedback,
)
from app.domain.scenarios import ScenarioCatalog
from app.providers.base import ChatMessage, ChatModel, SpeechToText
from app.services import metrics, prompts
from app.services.audio import AudioInput, validate_audio
from app.services.llm_json import complete_structured
from app.services.profile import ProfileService
from app.services.tts_cache import TtsCache

logger = logging.getLogger(__name__)

__all__ = ["AudioInput", "ConversationService", "FinishResult"]

TTS_RATE_BY_LEVEL: dict[str, str] = {"A1": "-15%", "A2": "-8%", "B1": "+0%", "B2": "+5%"}

FALLBACK_REPLY = (
    "Entschuldigung, das habe ich nicht ganz verstanden. Können Sie das bitte wiederholen?"
)


@dataclass(frozen=True)
class FinishResult:
    summary: SessionSummary
    # True only when this call finished a placement test: the caller then runs the
    # first evaluation right away instead of waiting for the daily one.
    placement_finished: bool = False


class _Timer:
    """Collects per-stage latencies (stt, llm) for logs and the API response."""

    def __init__(self) -> None:
        self.marks: dict[str, float] = {}

    @contextmanager
    def track(self, name: str) -> Iterator[None]:
        start = time.perf_counter()
        try:
            yield
        finally:
            self.marks[name] = round((time.perf_counter() - start) * 1000, 1)


class ConversationService:
    def __init__(
        self,
        *,
        settings: Settings,
        repo: SessionRepository,
        catalog: ScenarioCatalog,
        stt: SpeechToText,
        llm: ChatModel,
        tts_cache: TtsCache | None,
        profiles: ProfileService | None = None,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.catalog = catalog
        self.stt = stt
        self.llm = llm
        self.tts_cache = tts_cache
        self.profiles = profiles
        self._turn_locks = KeyedLocks()

    # --- Sessions ---------------------------------------------------------------

    async def start_session(
        self, *, learner_id: str, scenario_id: str, level: Level, explain_lang: ExplainLang
    ) -> SessionRow:
        scenario = self.catalog.get(scenario_id)
        if level not in scenario.levels:
            raise AppError(
                f"Scenario '{scenario.title}' is available for {', '.join(scenario.levels)}."
            )
        # The opening line is static content: zero LLM latency and cost for the first turn.
        return await self.repo.create_with_opening(
            learner_id=learner_id,
            scenario_id=scenario_id,
            level=level,
            explain_lang=explain_lang,
            opening_text=scenario.opening_for(level),
        )

    async def get_session(self, session_id: str, learner_id: str) -> SessionRow:
        return await self.repo.get(session_id, learner_id)

    async def list_sessions(self, learner_id: str) -> list[SessionRow]:
        return await self.repo.list_for_learner(learner_id)

    # --- Turns ------------------------------------------------------------------

    async def take_turn(
        self,
        *,
        session_id: str,
        learner_id: str,
        text: str | None,
        audio: AudioInput | None,
        idempotency_key: str | None,
    ) -> TurnRow:
        # One answer at a time per conversation: the LLM must see history in order,
        # and a duplicate request waiting here will find the first one's result.
        async with self._turn_locks.hold(session_id):
            session = await self.repo.get(session_id, learner_id)
            if session.status != "active":
                raise AppError("This session is finished. Start a new one to keep practising.")

            # Idempotency: a retried request (flaky mobile network) returns the stored turn
            # instead of paying for STT + LLM again and creating a duplicate.
            if idempotency_key:
                existing = await self.repo.find_turn_by_key(session_id, idempotency_key)
                if existing is not None:
                    log_event(logger, "turn replayed", session=session_id[:8])
                    return existing

            return await self._run_turn(session, text, audio, idempotency_key)

    async def _run_turn(
        self,
        session: SessionRow,
        text: str | None,
        audio: AudioInput | None,
        idempotency_key: str | None,
    ) -> TurnRow:
        session_id = session.id
        timer = _Timer()
        input_mode: InputMode
        audio_seconds: float | None = None
        speech: dict | None = None

        if audio is not None:
            input_mode = "voice"
            validate_audio(audio, max_bytes=self.settings.max_audio_bytes)
            with timer.track("stt"):
                transcript = await self.stt.transcribe(
                    audio.data,
                    filename=audio.filename,
                    content_type=audio.content_type,
                    language="de",
                    prompt=prompts.STT_VERBATIM_PROMPT,
                )
            learner_text = transcript.text.strip()
            audio_seconds = transcript.duration_s
            if not learner_text:
                raise EmptyTranscriptError("No speech detected. Tap the microphone and speak.")
            # The audio is not kept, so its fluency signals are saved with the answer
            # for the daily evaluation. Pure arithmetic, no extra call.
            speech = metrics.speech_metrics(transcript)
        else:
            input_mode = "text"
            learner_text = (text or "").strip()
            if not learner_text:
                raise AppError("Write or say something first.")
        learner_text = learner_text[: self.settings.max_text_chars]

        scenario = self.catalog.resolve(session.scenario_id, session.scenario)
        history = await self.repo.recent_turns(session_id, self.settings.history_turns)
        learner = await self.profiles.prompt_context(session.learner_id) if self.profiles else None
        messages = [
            ChatMessage(
                "system",
                prompts.turn_system_prompt(
                    scenario, session.level, session.explain_lang, learner=learner
                ),
            ),
            *self._history_messages(history),
            ChatMessage("user", prompts.turn_user_message(learner_text, input_mode)),
        ]

        with timer.track("llm"):
            feedback, raw = await complete_structured(
                self.llm,
                messages,
                TutorFeedback,
                temperature=self.settings.llm_temperature,
                max_tokens=self.settings.llm_max_tokens,
            )
        degraded = feedback is None
        if feedback is None:
            logger.error("LLM output unusable after retry: %r", raw[:300])
            feedback = TutorFeedback(reply=FALLBACK_REPLY)

        stored = feedback.model_dump()
        stored["prompt_version"] = prompts.PROMPT_VERSION
        stored["degraded"] = degraded
        if speech:
            stored["speech"] = speech

        turn = await self.repo.append_turn(
            TurnRow(
                session_id=session_id,
                idx=0,  # assigned atomically by the repository
                idempotency_key=idempotency_key,
                input_mode=input_mode,
                learner_text=learner_text,
                tutor_text=feedback.reply,
                feedback=stored,
                audio_seconds=audio_seconds,
                timings_ms=timer.marks,
            )
        )
        log_event(
            logger,
            "turn",
            session=session_id[:8],
            idx=turn.idx,
            mode=input_mode,
            errors=len(feedback.correction.errors),
            degraded=degraded,
            **{f"{k}_ms": v for k, v in timer.marks.items()},
        )
        return turn

    @staticmethod
    def _history_messages(turns: list[TurnRow]) -> list[ChatMessage]:
        out: list[ChatMessage] = []
        for t in turns:
            if t.learner_text:
                out.append(
                    ChatMessage(
                        "user", prompts.turn_user_message(t.learner_text, t.input_mode or "text")
                    )
                )
            out.append(ChatMessage("assistant", t.tutor_text))
        return out

    # --- Audio ------------------------------------------------------------------

    async def tutor_audio(self, session_id: str, learner_id: str, turn_id: str) -> Path:
        if self.tts_cache is None:
            raise AppError("Server-side speech is disabled (TTS_PROVIDER=browser).")
        session = await self.repo.get(session_id, learner_id)
        turn = await self.repo.get_turn(session_id, turn_id)
        return await self.tts_cache.get_or_create(
            turn.tutor_text,
            voice=self.settings.tts_voice,
            rate=TTS_RATE_BY_LEVEL.get(session.level, "+0%"),
        )

    # --- Debrief ----------------------------------------------------------------

    async def finish_session(self, session_id: str, learner_id: str) -> FinishResult:
        session = await self.repo.get(session_id, learner_id)
        if session.summary:
            return FinishResult(SessionSummary.model_validate(session.summary))  # idempotent

        turns = await self.repo.all_turns(session_id)
        if not any(t.learner_text for t in turns):
            raise AppError("Answer at least once before asking for your debrief.")

        scenario = self.catalog.resolve(session.scenario_id, session.scenario)
        lines: list[str] = []
        for t in turns[-30:]:
            if t.learner_text:
                lines.append(f"LEARNER: {t.learner_text}")
                corr = (t.feedback or {}).get("correction") or {}
                if corr.get("has_errors") and corr.get("corrected"):
                    lines.append(f"  (correct version: {corr['corrected']})")
            lines.append(f"TUTOR: {t.tutor_text}")

        messages = [
            ChatMessage(
                "system",
                prompts.summary_system_prompt(scenario, session.level, session.explain_lang),
            ),
            ChatMessage("user", prompts.summary_user_message(lines)),
        ]
        summary, raw = await complete_structured(
            self.llm, messages, SessionSummary, temperature=0.3, max_tokens=1200
        )
        if summary is None:
            logger.error("Summary output unusable: %r", raw[:300])
            raise AppError("The debrief could not be generated. Try again in a moment.")

        await self.repo.save_summary(session_id, summary.model_dump())
        placement = scenario.kind == "placement"
        if placement and self.profiles is not None:
            await self.profiles.set_placement(learner_id, summary.estimated_level)
        return FinishResult(summary, placement_finished=placement)
