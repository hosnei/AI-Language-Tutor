"""Application factory and composition root.

All long-lived resources (HTTP connection pool, DB engine, providers, caches)
are created once in the lifespan and shared through `app.state`.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import api, health
from app.core.config import Settings, get_settings
from app.core.errors import register_error_handlers
from app.core.logging import setup_logging
from app.core.middleware import RequestContextMiddleware
from app.core.ratelimit import InMemoryTokenBucket
from app.db.engine import create_engine, create_session_factory, init_db
from app.db.repositories import (
    CorrectionRepository,
    CustomScenarioRepository,
    DictionaryRepository,
    JourneyRepository,
    ProfileRepository,
    ReviewRepository,
    SessionRepository,
    UserRepository,
)
from app.domain.scenarios import get_catalog
from app.providers.factory import Providers, build_providers
from app.services.auth import AuthService
from app.services.conversation import ConversationService
from app.services.corrections import CorrectionService
from app.services.custom_scenarios import CustomScenarioService
from app.services.dictionary import DictionaryService
from app.services.evaluation import EvaluationService
from app.services.journey import JourneyService
from app.services.profile import ProfileService
from app.services.review import ReviewService
from app.services.tts_cache import TtsCache

WEB_DIR = Path(__file__).resolve().parent / "web"
logger = logging.getLogger("app")


async def evaluation_loop(evaluations: EvaluationService, every_minutes: float) -> None:
    """Run the daily evaluations that are due, every few minutes, while the server runs."""
    await asyncio.sleep(10)  # let startup finish (and catch up after downtime)
    while True:
        try:
            done = await evaluations.run_due_all()
            if done:
                logger.info("daily evaluations done: %s", done)
        except Exception:
            logger.exception("Evaluation loop iteration failed")
        await asyncio.sleep(every_minutes * 60)


def create_app(settings: Settings | None = None, providers: Providers | None = None) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level, settings.log_json)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        timeout = httpx.Timeout(settings.request_timeout_s, connect=5.0)
        limits = httpx.Limits(max_connections=50, max_keepalive_connections=20)
        async with httpx.AsyncClient(timeout=timeout, limits=limits) as client:
            engine = create_engine(settings.database_url)
            await init_db(engine)
            prov = providers or build_providers(settings, client)
            catalog = get_catalog()
            tts_cache = TtsCache(prov.tts, settings.tts_cache_dir) if prov.tts else None
            sf = create_session_factory(engine)
            journey_repo = JourneyRepository(sf)
            profile_repo = ProfileRepository(sf)

            profiles = ProfileService(profile_repo, journey_repo)
            reviews = ReviewService(ReviewRepository(sf))
            evaluations = EvaluationService(
                settings=settings,
                journey=journey_repo,
                profiles=profile_repo,
                reviews=reviews,
                catalog=catalog,
                llm=prov.llm,
            )

            app.state.settings = settings
            app.state.engine = engine
            app.state.providers = prov
            app.state.catalog = catalog
            app.state.rate_limiter = InMemoryTokenBucket(settings.rate_limit_per_minute)
            app.state.dictionary_limiter = InMemoryTokenBucket(settings.dictionary_rate_per_minute)
            app.state.auth_limiter = InMemoryTokenBucket(settings.auth_rate_per_minute)
            app.state.scenario_limiter = InMemoryTokenBucket(settings.scenario_rate_per_minute)
            app.state.correction_limiter = InMemoryTokenBucket(settings.correction_rate_per_minute)
            app.state.auth = AuthService(settings=settings, users=UserRepository(sf))
            app.state.profiles = profiles
            app.state.reviews = reviews
            app.state.evaluations = evaluations
            app.state.journey = JourneyService(
                journey=journey_repo,
                profiles=profile_repo,
                reviews=reviews,
                evaluations=evaluations,
                catalog=catalog,
            )
            app.state.dictionary = DictionaryService(
                settings=settings,
                repo=DictionaryRepository(sf),
                llm=prov.llm,
                stt=prov.stt,
                tts_cache=tts_cache,
                profiles=profiles,
            )
            session_repo = SessionRepository(sf)
            app.state.conversation = ConversationService(
                settings=settings,
                repo=session_repo,
                catalog=catalog,
                stt=prov.stt,
                llm=prov.llm,
                tts_cache=tts_cache,
                profiles=profiles,
            )
            app.state.custom_scenarios = CustomScenarioService(
                settings=settings,
                repo=CustomScenarioRepository(sf),
                sessions=session_repo,
                catalog=catalog,
                llm=prov.llm,
                stt=prov.stt,
                profiles=profiles,
            )
            app.state.corrections = CorrectionService(
                settings=settings,
                repo=CorrectionRepository(sf),
                llm=prov.llm,
                stt=prov.stt,
                tts_cache=tts_cache,
                profiles=profiles,
                reviews=reviews,
            )
            if prov.demo_mode:
                logger.warning("No API key found: running in DEMO MODE with a scripted tutor.")
            logger.info(
                "ready version=%s stt=%s llm=%s tts=%s evaluation_every=%sh",
                settings.app_version,
                prov.stt.name,
                prov.llm.name,
                prov.tts.name if prov.tts else "browser",
                settings.evaluation_interval_hours,
            )
            loop_task = (
                asyncio.create_task(evaluation_loop(evaluations, settings.evaluation_check_minutes))
                if settings.evaluation_check_minutes > 0
                else None
            )
            try:
                yield
            finally:
                if loop_task is not None:
                    loop_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await loop_task
                await engine.dispose()

    app = FastAPI(
        title="Sprechstunde",
        version="0.1.0",
        description="German speaking-exam practice (A1 to B1) with voice role-plays.",
        lifespan=lifespan,
    )
    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)
    app.include_router(health)
    app.include_router(api)

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
