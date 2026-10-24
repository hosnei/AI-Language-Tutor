"""FastAPI dependencies: identity, services, rate limiting."""

from __future__ import annotations

import math
import uuid

from fastapi import Header, Request

from app.core.errors import AppError, AuthRequiredError, RateLimitedError
from app.core.ratelimit import RateLimiter
from app.services.auth import COOKIE_NAME, AuthService
from app.services.conversation import ConversationService
from app.services.corrections import CorrectionService
from app.services.custom_scenarios import CustomScenarioService
from app.services.dictionary import DictionaryService
from app.services.evaluation import EvaluationService
from app.services.journey import JourneyService
from app.services.profile import ProfileService
from app.services.review import ReviewService


def get_service(request: Request) -> ConversationService:
    return request.app.state.conversation


def get_auth(request: Request) -> AuthService:
    return request.app.state.auth


def get_profiles(request: Request) -> ProfileService:
    return request.app.state.profiles


def get_journey(request: Request) -> JourneyService:
    return request.app.state.journey


def get_evaluations(request: Request) -> EvaluationService:
    return request.app.state.evaluations


def get_dictionary(request: Request) -> DictionaryService:
    return request.app.state.dictionary


def get_reviews(request: Request) -> ReviewService:
    return request.app.state.reviews


def get_custom_scenarios(request: Request) -> CustomScenarioService:
    return request.app.state.custom_scenarios


def get_corrections(request: Request) -> CorrectionService:
    return request.app.state.corrections


def parse_uuid(value: str | None) -> str | None:
    try:
        return str(uuid.UUID(value or ""))
    except ValueError:
        return None


async def learner_id(
    request: Request,
    x_learner_id: str | None = Header(default=None, alias="X-Learner-Id"),
) -> str:
    """Who is asking.

    1. A valid session cookie: the account's id (the header is ignored).
    2. Otherwise the anonymous UUID the browser generated and keeps in X-Learner-Id,
       unless an account owns that id: then the request must log in first, so a copied
       id is not enough to read someone's journey.
    """
    auth: AuthService = request.app.state.auth
    token = request.cookies.get(COOKIE_NAME)
    if token:
        user = await auth.user_for_token(token)
        if user is not None:
            return user.id

    anonymous = parse_uuid(x_learner_id)
    if anonymous is None:
        raise AppError("Missing or invalid X-Learner-Id header.")
    if await auth.is_registered(anonymous):
        raise AuthRequiredError("Connecte-toi pour retrouver ton parcours.")
    return anonymous


async def _take(limiter: RateLimiter, key: str, message: str) -> None:
    wait = await limiter.acquire(key)
    if wait > 0:
        raise RateLimitedError(message, headers={"Retry-After": str(math.ceil(wait))})


async def rate_limit_turns(request: Request, learner: str) -> None:
    await _take(
        request.app.state.rate_limiter,
        f"turn:{learner}",
        "Too many answers in a short time. Wait a few seconds.",
    )


async def rate_limit_dictionary(request: Request, learner: str) -> None:
    await _take(
        request.app.state.dictionary_limiter,
        f"dict:{learner}",
        "Trop de recherches d'affilée. Attends quelques secondes.",
    )


async def rate_limit_scenarios(request: Request, learner: str) -> None:
    await _take(
        request.app.state.scenario_limiter,
        f"scen:{learner}",
        "Trop de demandes d'affilée. Attends quelques secondes.",
    )


async def rate_limit_corrections(request: Request, learner: str) -> None:
    await _take(
        request.app.state.correction_limiter,
        f"corr:{learner}",
        "Une correction à la fois : attends quelques secondes avant la suivante.",
    )


async def rate_limit_auth(request: Request) -> None:
    client = request.client.host if request.client else "unknown"
    await _take(
        request.app.state.auth_limiter,
        f"auth:{client}",
        "Trop de tentatives. Attends une minute avant de réessayer.",
    )
