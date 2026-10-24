"""Situations described by the learner: propose, revise, then practise (and practise again).

1. propose: the learner's description (typed or spoken, in any language) becomes a
   title and a short description, one LLM call. The learner confirms it, or asks for a
   change (one more call per revision).
2. start: the first practice expands the proposal into the role-play brief, with the
   tutor's opening line (one call). The brief is stored, so practising the same
   situation again costs nothing, exactly like a catalogue scenario.

Every session keeps a snapshot of the scenario it ran, so revising or deleting a
situation later never changes a past conversation.
"""

from __future__ import annotations

import json
import logging
import unicodedata
from typing import TypeVar

from pydantic import BaseModel

from app.core.clock import utcnow
from app.core.config import Settings
from app.core.errors import AppError, EmptyTranscriptError, ProviderError
from app.core.locks import KeyedLocks
from app.core.logging import log_event
from app.db.repositories import CustomScenarioRepository, SessionRepository
from app.db.tables import CustomScenarioRow, SessionRow
from app.domain.models import (
    CUSTOM_PREFIX,
    EXPLAIN_LANG_NAMES,
    MAX_CUSTOM_REVISIONS,
    ExplainLang,
    Level,
    Scenario,
    ScenarioProposal,
    ScenarioSpec,
)
from app.domain.scenarios import ScenarioCatalog
from app.providers.base import ChatMessage, ChatModel, SpeechToText
from app.services import prompts
from app.services.audio import AudioInput, validate_audio
from app.services.llm_json import complete_structured
from app.services.profile import ProfileService

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


def clean_text(text: str | None, limit: int) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").split())[:limit]


class CustomScenarioService:
    def __init__(
        self,
        *,
        settings: Settings,
        repo: CustomScenarioRepository,
        sessions: SessionRepository,
        catalog: ScenarioCatalog,
        llm: ChatModel,
        stt: SpeechToText,
        profiles: ProfileService,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.sessions = sessions
        self.catalog = catalog
        self.llm = llm
        self.stt = stt
        self.profiles = profiles
        self._locks = KeyedLocks()

    # --- Propose and revise -------------------------------------------------------------

    async def propose(
        self,
        learner_id: str,
        *,
        description: str | None,
        audio: AudioInput | None,
        level: Level,
        explain_lang: ExplainLang,
        base_scenario_id: str | None = None,
    ) -> tuple[CustomScenarioRow, str | None]:
        """Returns the saved situation and, for a spoken description, what was heard."""
        if explain_lang not in EXPLAIN_LANG_NAMES:
            raise AppError("Unsupported explanation language.")
        base = self.catalog.get(base_scenario_id) if base_scenario_id else None
        heard = await self._listen(audio) if audio is not None else None
        request = clean_text(heard or description, self.settings.max_description_chars)
        if not request and base is None:
            raise AppError("Décris la situation que tu veux pratiquer.")

        messages = [
            ChatMessage("system", prompts.proposal_system_prompt(level, explain_lang, base)),
            ChatMessage("user", prompts.proposal_user_message(request, base)),
        ]
        proposal = await self._ask(messages, ScenarioProposal, max_tokens=300, temperature=0.6)
        row = await self.repo.create(
            CustomScenarioRow(
                learner_id=learner_id,
                level=level,
                explain_lang=explain_lang,
                base_scenario_id=base.id if base else None,
                request=request,
                instructions=[],
                revisions=0,
                title=proposal.title,
                description=proposal.description,
                practice_count=0,
                prompt_version=prompts.CUSTOM_SCENARIO_PROMPT_VERSION,
            )
        )
        log_event(logger, "scenario proposed", id=row.id[:8], level=level, base=bool(base))
        return row, heard

    async def revise(
        self,
        scenario_id: str,
        learner_id: str,
        *,
        instruction: str | None,
        audio: AudioInput | None,
    ) -> tuple[CustomScenarioRow, str | None]:
        async with self._locks.hold(scenario_id):
            row = await self.repo.get(scenario_id, learner_id)
            if row.revisions >= MAX_CUSTOM_REVISIONS:
                raise AppError(
                    "Tu as atteint le nombre maximum de modifications. Commence la situation "
                    "ou décris-en une nouvelle."
                )
            heard = await self._listen(audio) if audio is not None else None
            change = clean_text(heard or instruction, self.settings.max_description_chars)
            if not change:
                raise AppError("Dis ce que tu veux changer.")

            base = self._base(row)
            current = {"title": row.title, "description": row.description}
            messages = [
                ChatMessage(
                    "system", prompts.proposal_system_prompt(row.level, row.explain_lang, base)
                ),
                ChatMessage("user", prompts.proposal_user_message(row.request, base)),
                ChatMessage("assistant", json.dumps(current, ensure_ascii=False)),
                ChatMessage("user", prompts.proposal_revision_message(change)),
            ]
            proposal = await self._ask(messages, ScenarioProposal, max_tokens=300, temperature=0.5)
            # The brief described the old version: the next practice expands the new one.
            row = await self.repo.save(
                row,
                title=proposal.title,
                description=proposal.description,
                instructions=[*(row.instructions or []), change],
                revisions=row.revisions + 1,
                spec=None,
                prompt_version=prompts.CUSTOM_SCENARIO_PROMPT_VERSION,
            )
            log_event(logger, "scenario revised", id=row.id[:8], revisions=row.revisions)
            return row, heard

    # --- Practise -----------------------------------------------------------------------

    async def start(
        self, scenario_id: str, learner_id: str, idempotency_key: str | None
    ) -> SessionRow:
        async with self._locks.hold(scenario_id):
            row = await self.repo.get(scenario_id, learner_id)
            # A double tap or a network retry returns the session the first request made.
            if idempotency_key and row.start_key == idempotency_key and row.last_session_id:
                return await self.sessions.get(row.last_session_id, learner_id)

            spec = await self._spec(row)
            scenario = spec.to_scenario(
                scenario_id=f"{CUSTOM_PREFIX}{row.id}",
                title=row.title,
                description=row.description,
                level=row.level,
                explain_lang=row.explain_lang,
            )
            session = await self.sessions.create_with_opening(
                learner_id=learner_id,
                scenario_id=scenario.id,
                level=row.level,
                explain_lang=row.explain_lang,
                opening_text=spec.opening,
                scenario_snapshot=scenario.model_dump(),
            )
            await self.repo.save(
                row,
                practice_count=row.practice_count + 1,
                last_practiced_at=utcnow(),
                last_session_id=session.id,
                start_key=idempotency_key,
            )
            log_event(logger, "scenario started", id=row.id[:8], times=row.practice_count + 1)
            return session

    async def _spec(self, row: CustomScenarioRow) -> ScenarioSpec:
        if row.spec:
            return ScenarioSpec.model_validate(row.spec)
        learner = await self.profiles.prompt_context(row.learner_id)
        messages = [
            ChatMessage(
                "system",
                prompts.spec_system_prompt(row.level, row.explain_lang, learner, self._base(row)),
            ),
            ChatMessage("user", prompts.spec_user_message(row.title, row.description, row.request)),
        ]
        spec = await self._ask(messages, ScenarioSpec, max_tokens=700, temperature=0.5)
        await self.repo.save(row, spec=spec.model_dump())
        return spec

    # --- Saved situations ---------------------------------------------------------------

    async def list(self, learner_id: str) -> list[CustomScenarioRow]:
        return await self.repo.list_for_learner(learner_id)

    async def get(self, scenario_id: str, learner_id: str) -> CustomScenarioRow:
        return await self.repo.get(scenario_id, learner_id)

    async def delete(self, scenario_id: str, learner_id: str) -> None:
        await self.repo.delete(scenario_id, learner_id)

    # --- Helpers ------------------------------------------------------------------------

    def _base(self, row: CustomScenarioRow) -> Scenario | None:
        if not row.base_scenario_id:
            return None
        try:
            return self.catalog.get(row.base_scenario_id)
        except AppError:  # removed from the catalogue since: the description is enough
            return None

    async def _listen(self, audio: AudioInput) -> str:
        validate_audio(audio, max_bytes=self.settings.max_audio_bytes)
        transcript = await self.stt.transcribe(
            audio.data,
            filename=audio.filename,
            content_type=audio.content_type,
            language=None,  # the learner may describe the situation in French or Arabic
        )
        heard = transcript.text.strip()
        if not heard:
            raise EmptyTranscriptError("Je n'ai rien entendu. Décris la situation à voix haute.")
        return heard

    async def _ask(
        self, messages: list[ChatMessage], model: type[T], *, max_tokens: int, temperature: float
    ) -> T:
        parsed, raw = await complete_structured(
            self.llm, messages, model, temperature=temperature, max_tokens=max_tokens
        )
        if parsed is None:
            logger.error("%s output unusable: %r", model.__name__, raw[:300])
            raise ProviderError("La situation n'a pas pu être préparée. Réessaie.")
        return parsed
