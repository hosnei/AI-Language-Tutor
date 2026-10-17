"""Ports: the interfaces the application depends on.

Services only see these protocols. Concrete adapters (Groq, Ollama, Edge TTS,
fakes for tests) live next to this file and are wired in `factory.py`, so a
provider can be swapped by changing configuration, not code.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

Role = Literal["system", "user", "assistant"]


@dataclass(frozen=True)
class ChatMessage:
    role: Role
    content: str


@dataclass(frozen=True)
class Segment:
    """A stretch of speech as Whisper timed it; used for fluency signals."""

    start: float
    end: float
    text: str = ""
    avg_logprob: float | None = None
    no_speech_prob: float | None = None


@dataclass(frozen=True)
class Transcript:
    text: str
    language: str | None = None
    duration_s: float | None = None
    segments: tuple[Segment, ...] = ()


class SpeechToText(Protocol):
    name: str

    async def transcribe(
        self,
        audio: bytes,
        *,
        filename: str,
        content_type: str,
        language: str | None,  # None: let the model detect it
        prompt: str | None = None,
    ) -> Transcript: ...


class ChatModel(Protocol):
    name: str

    async def complete(
        self,
        messages: list[ChatMessage],
        *,
        json_mode: bool = False,
        temperature: float = 0.4,
        max_tokens: int = 800,
    ) -> str: ...


class TextToSpeech(Protocol):
    name: str
    media_type: str

    async def synthesize(self, text: str, *, voice: str, rate: str) -> bytes: ...
