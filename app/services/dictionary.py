"""Quick dictionary: a word or phrase in German, French, Arabic or English, typed or spoken.

Lookups are cached in the database by (prompt version, explanation language, level,
query), so a word asked twice costs one LLM call. Spoken queries go through Whisper
without a language hint, so the learner can say the French or Arabic word they are
looking for. Audio for headwords and examples reuses the content-addressed TTS cache.
"""

from __future__ import annotations

import hashlib
import logging
import unicodedata
from pathlib import Path

from app.core.config import Settings
from app.core.errors import AppError, EmptyTranscriptError, NotFoundError, ProviderError
from app.core.logging import log_event
from app.db.repositories import DictionaryRepository
from app.domain.models import DictionaryResult
from app.providers.base import ChatMessage, ChatModel, SpeechToText
from app.services import prompts
from app.services.audio import AudioInput, validate_audio
from app.services.llm_json import complete_structured
from app.services.profile import ProfileService
from app.services.tts_cache import TtsCache

logger = logging.getLogger(__name__)

MAX_QUERY_CHARS = 120


def normalize_query(text: str) -> str:
    """Trim and collapse whitespace; keep case (German: Essen is not essen)."""
    text = unicodedata.normalize("NFC", text)
    return " ".join(text.split()).strip(" .!?;:,")[:MAX_QUERY_CHARS]


class DictionaryService:
    def __init__(
        self,
        *,
        settings: Settings,
        repo: DictionaryRepository,
        llm: ChatModel,
        stt: SpeechToText,
        tts_cache: TtsCache | None,
        profiles: ProfileService,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.llm = llm
        self.stt = stt
        self.tts_cache = tts_cache
        self.profiles = profiles

    async def lookup(self, learner_id: str, *, query: str | None, audio: AudioInput | None) -> dict:
        heard: str | None = None
        if audio is not None:
            validate_audio(audio, max_bytes=self.settings.max_audio_bytes)
            transcript = await self.stt.transcribe(
                audio.data,
                filename=audio.filename,
                content_type=audio.content_type,
                language=None,  # the learner may say the French or Arabic word
            )
            heard = transcript.text.strip()
            if not heard:
                raise EmptyTranscriptError("Je n'ai rien entendu. Dis le mot ou la phrase.")
            query = heard

        text = normalize_query(query or "")
        if not text:
            raise AppError("Écris ou dis un mot ou une phrase.")

        lang, level = await self.profiles.explain_lang_and_level(learner_id)
        key = hashlib.sha256(
            f"{prompts.DICTIONARY_PROMPT_VERSION}|{lang}|{level}|{text}".encode()
        ).hexdigest()

        cached = await self.repo.get(key)
        if cached is not None:
            return {"key": key, "query": text, "heard": heard, "cached": True, "result": cached}

        messages = [
            ChatMessage("system", prompts.dictionary_system_prompt(lang, level)),
            ChatMessage("user", prompts.dictionary_user_message(text)),
        ]
        result, raw = await complete_structured(
            self.llm, messages, DictionaryResult, temperature=0.2, max_tokens=900
        )
        if result is None:
            logger.error("Dictionary output unusable for %r: %r", text, raw[:300])
            raise ProviderError("Le dictionnaire n'a pas pu répondre. Réessaie.")
        entry = result.model_dump()
        await self.repo.put(key, text, entry)
        log_event(logger, "dictionary", query=text[:40], lang=lang, level=level)
        return {"key": key, "query": text, "heard": heard, "cached": False, "result": entry}

    async def audio(self, key: str, index: int) -> Path:
        if self.tts_cache is None:
            raise AppError("Server-side speech is disabled (TTS_PROVIDER=browser).")
        entry = await self.repo.get(key)
        if entry is None:
            raise NotFoundError("Entrée introuvable.")
        # Only text that is part of a cached entry can be spoken: no open TTS endpoint.
        texts = DictionaryResult.model_validate(entry).speakable()
        if not 0 <= index < len(texts):
            raise NotFoundError("Audio introuvable.")
        return await self.tts_cache.get_or_create(
            texts[index], voice=self.settings.tts_voice, rate="-10%"
        )
