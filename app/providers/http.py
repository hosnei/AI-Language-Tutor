"""Resilient HTTP calls: timeouts, retries with exponential backoff and jitter."""

from __future__ import annotations

import asyncio
import logging
import math
import random
from collections.abc import Awaitable, Callable

import httpx

from app.core.errors import ProviderBusyError, ProviderError

logger = logging.getLogger(__name__)

RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


async def request_with_retry(
    send: Callable[[], Awaitable[httpx.Response]],
    *,
    provider: str,
    max_retries: int = 2,
    base_delay_s: float = 0.5,
    max_delay_s: float = 8.0,
) -> httpx.Response:
    """Call `send` and retry transient failures.

    Honours `Retry-After` on 429. Raises ProviderError with a readable message
    once retries are exhausted or the error is not retryable (e.g. 401, 400).
    """
    attempt = 0
    while True:
        try:
            response = await send()
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            if attempt >= max_retries:
                raise ProviderError(f"{provider} is unreachable ({type(exc).__name__}).") from exc
            delay = _backoff(attempt, base_delay_s, max_delay_s)
            logger.warning("%s transport error, retrying in %.2fs: %s", provider, delay, exc)
        else:
            if response.status_code < 400:
                return response
            if response.status_code == 429 and attempt >= max_retries:
                wait = math.ceil(_retry_after(response) or max_delay_s)
                raise ProviderBusyError(
                    _describe(provider, response), headers={"Retry-After": str(max(1, wait))}
                )
            if response.status_code not in RETRYABLE_STATUS or attempt >= max_retries:
                raise ProviderError(_describe(provider, response))
            delay = _retry_after(response) or _backoff(attempt, base_delay_s, max_delay_s)
            delay = min(delay, max_delay_s)
            logger.warning(
                "%s returned %s, retrying in %.2fs", provider, response.status_code, delay
            )
        attempt += 1
        await asyncio.sleep(delay)


def _backoff(attempt: int, base: float, cap: float) -> float:
    return min(cap, base * (2**attempt)) * (0.5 + random.random() / 2)


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after")
    try:
        return float(value) if value else None
    except ValueError:
        return None


def _describe(provider: str, response: httpx.Response) -> str:
    detail = ""
    try:
        body = response.json()
        detail = body.get("error", {}).get("message", "") if isinstance(body, dict) else ""
    except ValueError:
        detail = response.text[:200]
    hints = {
        401: "check the API key in .env",
        403: "the API key is not allowed to use this model",
        404: "check the model name and base URL",
        413: "the audio file is too large",
        429: "rate limit reached, wait a moment",
    }
    hint = hints.get(response.status_code, "")
    parts = [f"{provider} error {response.status_code}", hint, detail]
    return ": ".join(p for p in parts if p)
