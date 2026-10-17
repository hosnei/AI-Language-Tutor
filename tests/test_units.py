from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from app.core.errors import ProviderError
from app.core.locks import KeyedLocks
from app.core.ratelimit import InMemoryTokenBucket
from app.domain.models import SessionSummary, TutorFeedback
from app.domain.scenarios import ScenarioCatalog
from app.providers.base import ChatMessage
from app.providers.fake import FakeTTS
from app.providers.http import request_with_retry
from app.services.llm_json import complete_structured, extract_json
from app.services.tts_cache import TtsCache

VALID = {"reply": "Wie alt sind Sie?", "correction": {"has_errors": False}}


class ScriptedChat:
    name = "scripted"

    def __init__(self, outputs: list[str]) -> None:
        self.outputs = outputs
        self.calls = 0

    async def complete(self, messages, **kwargs) -> str:
        self.calls += 1
        return self.outputs.pop(0)


@pytest.mark.parametrize(
    "raw",
    [
        json.dumps(VALID),
        "```json\n" + json.dumps(VALID) + "\n```",
        "Sure! Here is the JSON:\n" + json.dumps(VALID) + "\nHope it helps.",
    ],
)
def test_extract_json_tolerates_wrappers(raw: str) -> None:
    assert extract_json(raw)["reply"] == "Wie alt sind Sie?"


def test_extract_json_rejects_garbage() -> None:
    assert extract_json("no json here") is None
    assert extract_json("[1, 2, 3]") is None


async def test_structured_output_repairs_once() -> None:
    llm = ScriptedChat(["not json at all", json.dumps(VALID)])
    parsed, _ = await complete_structured(
        llm, [ChatMessage("user", "hi")], TutorFeedback, temperature=0.4, max_tokens=100
    )
    assert parsed is not None and parsed.reply == "Wie alt sind Sie?"
    assert llm.calls == 2


async def test_structured_output_gives_up_after_retry() -> None:
    llm = ScriptedChat(["nope", json.dumps({"reply": ""})])  # empty reply fails validation
    parsed, raw = await complete_structured(
        llm, [ChatMessage("user", "hi")], TutorFeedback, temperature=0.4, max_tokens=100
    )
    assert parsed is None


def test_feedback_model_drops_empty_errors_and_caps_vocab() -> None:
    fb = TutorFeedback.model_validate(
        {
            "reply": "Gut!",
            "correction": {"has_errors": True, "errors": [{"type": "verb"}, {"original": "a"}]},
            "vocabulary": [{"de": f"Wort{i}"} for i in range(10)],
        }
    )
    assert len(fb.correction.errors) == 1
    assert len(fb.vocabulary) == 6


def test_summary_model_requires_comment() -> None:
    with pytest.raises(ValueError):
        SessionSummary.model_validate({})


def test_catalog_is_consistent() -> None:
    catalog = ScenarioCatalog.from_file()
    for s in catalog.list():
        assert s.question_ideas, s.id
        assert {"fr", "ar", "en"} <= set(s.summary), s.id
        for level in s.levels:
            assert s.opening_for(level)


async def test_token_bucket_refills() -> None:
    bucket = InMemoryTokenBucket(per_minute=60, burst=2)  # 1 token per second
    assert await bucket.acquire("k") == 0
    assert await bucket.acquire("k") == 0
    wait = await bucket.acquire("k")
    assert 0 < wait <= 1.0
    assert await bucket.acquire("other") == 0  # buckets are per key


async def test_keyed_locks_serialise_same_key_and_clean_up() -> None:
    locks = KeyedLocks()
    order: list[str] = []

    async def job(key: str, name: str, delay: float) -> None:
        async with locks.hold(key):
            order.append(f"{name}-start")
            await asyncio.sleep(delay)
            order.append(f"{name}-end")

    await asyncio.gather(job("s1", "a", 0.05), job("s1", "b", 0.0))
    assert order == ["a-start", "a-end", "b-start", "b-end"]
    assert len(locks) == 0


async def test_tts_cache_coalesces_concurrent_requests(tmp_path) -> None:
    tts = FakeTTS()
    cache = TtsCache(tts, tmp_path)
    paths = await asyncio.gather(
        *[cache.get_or_create("Guten Tag!", voice="v", rate="+0%") for _ in range(5)]
    )
    assert len(set(paths)) == 1 and paths[0].exists()
    assert tts.calls == 1
    other = await cache.get_or_create("Guten Tag!", voice="v", rate="-15%")
    assert other != paths[0]  # speed is part of the cache key


async def test_retry_on_429_then_success() -> None:
    responses = [httpx.Response(429, headers={"retry-after": "0"}), httpx.Response(200, json={})]

    async def send() -> httpx.Response:
        return responses.pop(0)

    res = await request_with_retry(send, provider="LLM", max_retries=2, base_delay_s=0)
    assert res.status_code == 200


async def test_rate_limit_after_retries_is_a_retryable_busy_error() -> None:
    from app.core.errors import ProviderBusyError

    async def send() -> httpx.Response:
        return httpx.Response(
            429, headers={"retry-after": "7.2"}, json={"error": {"message": "OTPM"}}
        )

    with pytest.raises(ProviderBusyError) as exc:
        await request_with_retry(send, provider="LLM", max_retries=1, base_delay_s=0, max_delay_s=0)
    assert exc.value.status_code == 503
    assert exc.value.headers["Retry-After"] == "8"


async def test_no_retry_on_auth_error() -> None:
    calls = 0

    async def send() -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(401, json={"error": {"message": "Invalid API Key"}})

    with pytest.raises(ProviderError) as exc:
        await request_with_retry(send, provider="LLM", max_retries=3, base_delay_s=0)
    assert calls == 1
    assert "API key" in exc.value.message


async def test_openai_compat_chat_falls_back_without_json_mode() -> None:
    from app.providers.openai_compat import OpenAICompatChat

    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        if "response_format" in body:
            return httpx.Response(400, json={"error": {"message": "json mode unsupported"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        chat = OpenAICompatChat(client, base_url="https://x/v1", api_key="k", model="m")
        out = await chat.complete([ChatMessage("user", "hi")], json_mode=True)
        assert out == "{}"
        assert chat.supports_json_mode is False
        await chat.complete([ChatMessage("user", "again")], json_mode=True)
    assert "response_format" not in seen[-1]
    assert len(seen) == 3
