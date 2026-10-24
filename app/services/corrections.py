"""Corrections and notes: the learner types or says a text, the coach corrects all of it.

One LLM call per text returns every error with its fix and explanation, unnatural
expressions with what to say instead, an improved version and tips. Each correction
is kept as a note the learner can reopen, any mistake can become a review card, and
the daily evaluation reads the corrected texts as extra evidence.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Literal

from app.core.config import Settings
from app.core.errors import AppError, EmptyTranscriptError, NotFoundError, ProviderError
from app.core.logging import log_event
from app.db.repositories import CorrectionRepository
from app.db.tables import CorrectionRow, ReviewCardRow
from app.domain.models import InputMode, TextCorrection
from app.providers.base import ChatMessage, ChatModel, SpeechToText
from app.services import metrics, prompts
from app.services.audio import AudioInput, validate_audio
from app.services.llm_json import complete_structured
from app.services.profile import ProfileService
from app.services.review import ReviewService
from app.services.tts_cache import TtsCache

logger = logging.getLogger(__name__)

ReviewKind = Literal["error", "expression"]


class CorrectionService:
    def __init__(
        self,
        *,
        settings: Settings,
        repo: CorrectionRepository,
        llm: ChatModel,
        stt: SpeechToText,
        tts_cache: TtsCache | None,
        profiles: ProfileService,
        reviews: ReviewService,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.llm = llm
        self.stt = stt
        self.tts_cache = tts_cache
        self.profiles = profiles
        self.reviews = reviews

    async def correct(
        self,
        learner_id: str,
        *,
        text: str | None,
        audio: AudioInput | None,
        idempotency_key: str | None,
    ) -> CorrectionRow:
        # A retried request (flaky mobile network) returns the stored correction.
        if idempotency_key:
            existing = await self.repo.find_by_key(learner_id, idempotency_key)
            if existing is not None:
                return existing

        input_mode: InputMode
        speech: dict | None = None
        audio_seconds: float | None = None
        if audio is not None:
            input_mode = "voice"
            validate_audio(audio, max_bytes=self.settings.max_audio_bytes)
            transcript = await self.stt.transcribe(
                audio.data,
                filename=audio.filename,
                content_type=audio.content_type,
                language="de",
                prompt=prompts.STT_VERBATIM_PROMPT,  # keep the mistakes we want to correct
            )
            content = transcript.text.strip()
            if not content:
                raise EmptyTranscriptError("Je n'ai rien entendu. Appuie sur le micro et parle.")
            speech = metrics.speech_metrics(transcript)
            audio_seconds = transcript.duration_s
        else:
            input_mode = "text"
            content = (text or "").strip()
            if not content:
                raise AppError("Écris ou dis un texte en allemand.")
        if len(content) > self.settings.correction_max_chars:
            # Rejected, not cut: a silently shortened text would get a partial correction.
            raise AppError(
                f"Texte trop long ({len(content)} caractères). Maximum "
                f"{self.settings.correction_max_chars} caractères (environ 150 mots)."
            )

        lang, level = await self.profiles.explain_lang_and_level(learner_id)
        learner = await self.profiles.prompt_context(learner_id)
        messages = [
            ChatMessage(
                "system",
                prompts.correction_system_prompt(level, lang, learner.watch if learner else []),
            ),
            ChatMessage("user", prompts.correction_user_message(content, input_mode)),
        ]
        result, raw = await complete_structured(
            self.llm,
            messages,
            TextCorrection,
            temperature=0.2,
            max_tokens=self.settings.correction_max_tokens,
        )
        if result is None:
            logger.error("Correction output unusable: %r", raw[:300])
            raise ProviderError("La correction n'a pas pu être faite. Réessaie.")

        row = await self.repo.add(
            CorrectionRow(
                learner_id=learner_id,
                idempotency_key=idempotency_key,
                input_mode=input_mode,
                text=content,
                result=result.model_dump(),
                speech=speech,
                audio_seconds=audio_seconds,
                prompt_version=prompts.CORRECTION_PROMPT_VERSION,
            )
        )
        log_event(
            logger,
            "correction",
            mode=input_mode,
            chars=len(content),
            errors=len(result.errors),
            expressions=len(result.expressions),
        )
        return row

    async def list(self, learner_id: str) -> list[CorrectionRow]:
        return await self.repo.list_for_learner(learner_id)

    async def get(self, correction_id: str, learner_id: str) -> CorrectionRow:
        return await self.repo.get(correction_id, learner_id)

    async def delete(self, correction_id: str, learner_id: str) -> None:
        await self.repo.delete(correction_id, learner_id)

    async def to_review(
        self, learner_id: str, correction_id: str, kind: ReviewKind, index: int
    ) -> ReviewCardRow:
        row = await self.repo.get(correction_id, learner_id)
        result = TextCorrection.model_validate(row.result)
        items = result.errors if kind == "error" else result.expressions
        if not 0 <= index < len(items):
            raise NotFoundError("Élément introuvable.")
        item = items[index]
        if kind == "error":
            wrong, right = item.original, item.fix
        else:
            wrong, right = item.original, item.better
        if not wrong or not right:
            raise AppError("Cet élément ne peut pas devenir une carte.")
        return await self.reviews.add_rule(
            learner_id, wrong=wrong, right=right, rule=item.explanation, source="correction"
        )

    async def audio(self, correction_id: str, learner_id: str, part: str) -> Path:
        if self.tts_cache is None:
            raise AppError("Server-side speech is disabled (TTS_PROVIDER=browser).")
        row = await self.repo.get(correction_id, learner_id)
        # Only texts of the stored correction can be spoken: no open TTS endpoint.
        text = TextCorrection.model_validate(row.result).speakable().get(part)
        if not text:
            raise NotFoundError("Audio introuvable.")
        return await self.tts_cache.get_or_create(text, voice=self.settings.tts_voice, rate="-5%")
