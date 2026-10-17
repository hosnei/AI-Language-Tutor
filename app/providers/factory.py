"""Composition root for providers: configuration in, adapters out."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from app.core.config import Settings
from app.providers.base import ChatModel, SpeechToText, TextToSpeech
from app.providers.edge_tts_provider import EdgeTTS
from app.providers.fake import FakeChat, FakeSTT, FakeTTS
from app.providers.openai_compat import OpenAICompatChat, OpenAICompatSTT


@dataclass
class Providers:
    stt: SpeechToText
    llm: ChatModel
    tts: TextToSpeech | None  # None means "the browser speaks" (speechSynthesis)

    @property
    def demo_mode(self) -> bool:
        return self.llm.name == "fake"


def build_providers(settings: Settings, client: httpx.AsyncClient) -> Providers:
    stt: SpeechToText
    if settings.resolved_stt_provider() == "openai_compat":
        stt = OpenAICompatSTT(
            client,
            base_url=settings.stt_base_url,
            api_key=settings.stt_api_key,
            model=settings.stt_model,
            max_retries=settings.provider_max_retries,
        )
    else:
        stt = FakeSTT()

    llm: ChatModel
    if settings.resolved_llm_provider() == "openai_compat":
        llm = OpenAICompatChat(
            client,
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key,
            model=settings.llm_model,
            json_mode=settings.llm_json_mode,
            max_retries=settings.provider_max_retries,
        )
    else:
        llm = FakeChat()

    tts: TextToSpeech | None
    if settings.tts_provider == "edge":
        tts = EdgeTTS()
    elif settings.tts_provider == "fake":
        tts = FakeTTS()
    else:
        tts = None

    return Providers(stt=stt, llm=llm, tts=tts)
