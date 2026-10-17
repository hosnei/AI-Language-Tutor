"""Turn untrusted LLM output into validated domain objects.

LLMs sometimes wrap JSON in markdown fences, add prose around it, or omit
fields. We extract, validate, retry once with an explicit repair instruction,
and only then fall back to a degraded but safe result.
"""

from __future__ import annotations

import json
import logging
import re
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from app.providers.base import ChatMessage, ChatModel

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I | re.M)


def extract_json(raw: str) -> dict | None:
    text = _FENCE.sub("", raw.strip())
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else None
    except json.JSONDecodeError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        value = json.loads(text[start : end + 1])
        return value if isinstance(value, dict) else None
    except json.JSONDecodeError:
        return None


def parse_model(raw: str, model: type[T]) -> T | None:
    data = extract_json(raw)
    if data is None:
        return None
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        logger.warning("LLM JSON failed validation for %s: %s", model.__name__, exc.errors()[:3])
        return None


async def complete_structured(
    llm: ChatModel,
    messages: list[ChatMessage],
    model: type[T],
    *,
    temperature: float,
    max_tokens: int,
) -> tuple[T | None, str]:
    """Ask for JSON, validate it, retry once with a repair instruction.

    Returns (parsed or None, last raw text) so the caller can decide on a fallback.
    """
    raw = await llm.complete(
        messages, json_mode=True, temperature=temperature, max_tokens=max_tokens
    )
    parsed = parse_model(raw, model)
    if parsed is not None:
        return parsed, raw

    logger.warning("Invalid structured output, retrying once")
    repair = messages + [
        ChatMessage("assistant", raw[:2000]),
        ChatMessage(
            "user",
            "Your last answer was not valid JSON with the required fields. "
            "Answer again with ONLY the JSON object, nothing else.",
        ),
    ]
    raw = await llm.complete(repair, json_mode=True, temperature=0.1, max_tokens=max_tokens)
    return parse_model(raw, model), raw
