"""Adapters for any OpenAI-compatible API.

One adapter covers Groq (default, free tier), OpenAI, OpenRouter, Ollama
(`http://localhost:11434/v1`), Gemini's OpenAI endpoint, or a self-hosted
faster-whisper server. Only the base URL, key and model change.
"""

from __future__ import annotations

import logging

import httpx

from app.core.errors import ProviderError
from app.core.logging import log_event
from app.providers.base import ChatMessage, Segment, Transcript
from app.providers.http import request_with_retry

logger = logging.getLogger(__name__)


class OpenAICompatSTT:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        max_retries: int = 2,
    ) -> None:
        self.client = client
        self.url = base_url.rstrip("/") + "/audio/transcriptions"
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.model = model
        self.max_retries = max_retries
        self.name = f"openai_compat:{model}"

    async def transcribe(
        self,
        audio: bytes,
        *,
        filename: str,
        content_type: str,
        language: str | None,
        prompt: str | None = None,
    ) -> Transcript:
        data = {
            "model": self.model,
            "response_format": "verbose_json",
            "temperature": "0",
        }
        if language:
            data["language"] = language
        if prompt:
            data["prompt"] = prompt

        async def send() -> httpx.Response:
            files = {"file": (filename, audio, content_type)}
            return await self.client.post(self.url, headers=self.headers, data=data, files=files)

        response = await request_with_retry(
            send, provider="Speech-to-text", max_retries=self.max_retries
        )
        body = response.json()
        return Transcript(
            text=(body.get("text") or "").strip(),
            language=body.get("language"),
            duration_s=body.get("duration"),
            segments=_segments(body.get("segments")),
        )


def _segments(raw: object) -> tuple[Segment, ...]:
    if not isinstance(raw, list):
        return ()
    out: list[Segment] = []
    for seg in raw:
        try:
            out.append(
                Segment(
                    start=float(seg["start"]),
                    end=float(seg["end"]),
                    text=str(seg.get("text") or ""),
                    avg_logprob=seg.get("avg_logprob"),
                    no_speech_prob=seg.get("no_speech_prob"),
                )
            )
        except (AttributeError, KeyError, TypeError, ValueError):
            continue  # a malformed segment only costs us one fluency data point
    return tuple(out)


class OpenAICompatChat:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        json_mode: bool = True,
        max_retries: int = 2,
    ) -> None:
        self.client = client
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.model = model
        self.supports_json_mode = json_mode
        self.max_retries = max_retries
        self.name = f"openai_compat:{model}"

    async def complete(
        self,
        messages: list[ChatMessage],
        *,
        json_mode: bool = False,
        temperature: float = 0.4,
        max_tokens: int = 800,
    ) -> str:
        payload: dict = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if json_mode and self.supports_json_mode:
            payload["response_format"] = {"type": "json_object"}

        async def send() -> httpx.Response:
            return await self.client.post(self.url, headers=self.headers, json=payload)

        try:
            response = await request_with_retry(send, provider="LLM", max_retries=self.max_retries)
        except ProviderError as exc:
            # Some models/providers reject JSON mode. Degrade once, then remember it.
            if "response_format" in payload and "error 400" in exc.message:
                logger.warning("JSON mode rejected by %s, falling back to plain output", self.model)
                self.supports_json_mode = False
                payload.pop("response_format")
                response = await request_with_retry(
                    send, provider="LLM", max_retries=self.max_retries
                )
            else:
                raise
        body = response.json()
        usage = body.get("usage") or {}
        if usage:  # free tiers are metered in tokens per minute and per day
            log_event(
                logger,
                "llm usage",
                model=self.model,
                prompt_tokens=usage.get("prompt_tokens"),
                completion_tokens=usage.get("completion_tokens"),
            )
        try:
            return body["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("LLM returned an unexpected response shape.") from exc
