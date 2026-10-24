"""HTTP routes. Thin: parse input, call the service, shape the output."""

from __future__ import annotations

import logging
from datetime import timedelta, timezone
from typing import Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    Header,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi import Path as PathParam
from fastapi.responses import FileResponse
from sqlalchemy import text

from app.api.deps import (
    get_auth,
    get_corrections,
    get_custom_scenarios,
    get_dictionary,
    get_evaluations,
    get_journey,
    get_profiles,
    get_reviews,
    get_service,
    learner_id,
    parse_uuid,
    rate_limit_auth,
    rate_limit_corrections,
    rate_limit_dictionary,
    rate_limit_scenarios,
    rate_limit_turns,
)
from app.api.schemas import (
    CardOut,
    CardsOut,
    ConfigOut,
    ContextOut,
    CorrectionListItem,
    CorrectionOut,
    CorrectionReviewIn,
    CustomScenarioOut,
    DictionaryOut,
    GradeIn,
    JourneyOut,
    LoginIn,
    MeOut,
    ProfileIn,
    ProfileOut,
    ScenarioOut,
    SessionListItem,
    SessionOut,
    SignupIn,
    StartSessionIn,
    TurnOut,
    WordIn,
)
from app.core.clock import as_utc
from app.core.errors import AppError
from app.db.tables import UserRow
from app.domain.models import (
    EXPLAIN_LANG_NAMES,
    LEVELS,
    DictionaryResult,
    ExplainLang,
    Level,
    SessionSummary,
)
from app.services.audio import AudioInput
from app.services.auth import COOKIE_NAME, AuthService
from app.services.conversation import ConversationService
from app.services.corrections import CorrectionService
from app.services.custom_scenarios import CustomScenarioService
from app.services.dictionary import DictionaryService
from app.services.evaluation import EvaluationService
from app.services.journey import JourneyService, profile_dict
from app.services.profile import ProfileService
from app.services.review import ReviewService

logger = logging.getLogger(__name__)

health = APIRouter(tags=["health"])
api = APIRouter(prefix="/api", tags=["api"])

AUDIO_CACHE = {"Cache-Control": "private, max-age=604800, immutable"}


@health.get("/healthz")
async def liveness() -> dict:
    return {"status": "ok"}


@health.get("/readyz")
async def readiness(request: Request) -> dict:
    async with request.app.state.engine.connect() as conn:
        await conn.execute(text("SELECT 1"))
    p = request.app.state.providers
    return {
        "status": "ready",
        "version": request.app.state.settings.app_version,
        "stt": p.stt.name,
        "llm": p.llm.name,
        "tts": p.tts.name if p.tts else "browser",
    }


@api.get("/config", response_model=ConfigOut)
async def config(request: Request) -> ConfigOut:
    s = request.app.state.settings
    p = request.app.state.providers
    return ConfigOut(
        demo_mode=p.demo_mode,
        tts_mode="server" if p.tts else "browser",
        tts_voice=s.tts_voice,
        stt=p.stt.name,
        llm=p.llm.name,
        levels=list(LEVELS),
        explain_langs={"fr": "Français", "ar": "العربية", "en": "English"},
        max_audio_bytes=s.max_audio_bytes,
        evaluation_interval_hours=s.evaluation_interval_hours,
        version=s.app_version,
    )


@api.get("/scenarios", response_model=list[ScenarioOut])
async def list_scenarios(request: Request, level: Level | None = None) -> list[ScenarioOut]:
    return [ScenarioOut.of(s) for s in request.app.state.catalog.list(level)]


# --- Accounts -----------------------------------------------------------------------------


def _me(user: UserRow) -> MeOut:
    return MeOut(
        authenticated=True, learner_id=user.id, email=user.email, display_name=user.display_name
    )


def _set_session_cookie(request: Request, response: Response, token: str) -> None:
    settings = request.app.state.settings
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=settings.session_days * 86400,
        httponly=True,
        samesite="lax",
        secure=settings.app_env == "prod",
        path="/",
    )


@api.get("/me", response_model=MeOut)
async def me(request: Request, auth: AuthService = Depends(get_auth)) -> MeOut:
    token = request.cookies.get(COOKIE_NAME)
    user = await auth.user_for_token(token) if token else None
    return _me(user) if user else MeOut(authenticated=False)


@api.post("/auth/signup", response_model=MeOut, status_code=201)
async def signup(
    body: SignupIn,
    request: Request,
    response: Response,
    x_learner_id: str | None = Header(default=None, alias="X-Learner-Id"),
    auth: AuthService = Depends(get_auth),
) -> MeOut:
    await rate_limit_auth(request)
    user, token = await auth.signup(
        email=body.email,
        password=body.password,
        display_name=body.display_name,
        claim_id=parse_uuid(x_learner_id),  # keep this browser's journey
    )
    _set_session_cookie(request, response, token)
    return _me(user)


@api.post("/auth/login", response_model=MeOut)
async def login(
    body: LoginIn,
    request: Request,
    response: Response,
    auth: AuthService = Depends(get_auth),
) -> MeOut:
    await rate_limit_auth(request)
    user, token = await auth.login(email=body.email, password=body.password)
    _set_session_cookie(request, response, token)
    return _me(user)


@api.post("/auth/logout", status_code=204)
async def logout(
    request: Request, response: Response, auth: AuthService = Depends(get_auth)
) -> None:
    token = request.cookies.get(COOKIE_NAME)
    if token:
        await auth.logout(token)
    response.delete_cookie(COOKIE_NAME, path="/")


# --- Profile, journey, context files -------------------------------------------------------


def _tz(offset_minutes: int) -> timezone:
    """The browser's `Date.getTimezoneOffset()` (UTC+1 gives -60) as a timezone."""
    return timezone(timedelta(minutes=-offset_minutes))


async def _evaluate_in_background(
    evaluations: EvaluationService, learner: str, *, placement: bool = False
) -> None:
    try:
        if placement:
            await evaluations.run_now(learner, kind="placement")
        else:
            await evaluations.run_if_due(learner)
    except Exception:  # never let a background task crash the server
        logger.exception("Background evaluation failed for learner %s", learner[:8])


@api.get("/profile", response_model=ProfileOut)
async def get_profile(
    learner: str = Depends(learner_id), profiles: ProfileService = Depends(get_profiles)
) -> ProfileOut:
    row = await profiles.get(learner)
    return ProfileOut(**profile_dict(row)) if row else ProfileOut(exists=False)


@api.put("/profile", response_model=ProfileOut)
async def save_profile(
    body: ProfileIn,
    learner: str = Depends(learner_id),
    profiles: ProfileService = Depends(get_profiles),
) -> ProfileOut:
    if body.explain_lang not in EXPLAIN_LANG_NAMES:
        raise AppError("Unsupported explanation language.")
    row = await profiles.save(learner, body.model_dump())
    return ProfileOut(**profile_dict(row))


@api.get("/journey", response_model=JourneyOut)
async def journey(
    background: BackgroundTasks,
    tz_offset: int = Query(default=0, ge=-840, le=840),
    learner: str = Depends(learner_id),
    journey_service: JourneyService = Depends(get_journey),
    evaluations: EvaluationService = Depends(get_evaluations),
) -> JourneyOut:
    data = await journey_service.overview(learner, _tz(tz_offset))
    if data["due_now"] and not data["evaluating"]:
        # Opening the app is also a trigger: the daily evaluation runs after this response.
        background.add_task(_evaluate_in_background, evaluations, learner)
        data["evaluating"] = True
    return JourneyOut.model_validate(data)


@api.get("/context", response_model=ContextOut)
async def context(
    tz_offset: int = Query(default=0, ge=-840, le=840),
    learner: str = Depends(learner_id),
    journey_service: JourneyService = Depends(get_journey),
) -> ContextOut:
    return ContextOut.model_validate(
        {"files": await journey_service.context_files(learner, _tz(tz_offset))}
    )


# --- Conversations ------------------------------------------------------------------------


async def _read_audio(request: Request, audio: UploadFile) -> AudioInput:
    limit = request.app.state.settings.max_audio_bytes
    data = await audio.read(limit + 1)  # bounded read: never buffer more than the limit
    return AudioInput(
        data=data,
        filename=audio.filename or "answer.webm",
        content_type=audio.content_type or "audio/webm",
    )


@api.post("/sessions", response_model=SessionOut, status_code=201)
async def start_session(
    body: StartSessionIn,
    request: Request,
    learner: str = Depends(learner_id),
    svc: ConversationService = Depends(get_service),
) -> SessionOut:
    if body.explain_lang not in EXPLAIN_LANG_NAMES:
        raise AppError("Unsupported explanation language.")
    row = await svc.start_session(
        learner_id=learner,
        scenario_id=body.scenario_id,
        level=body.level,
        explain_lang=body.explain_lang,
    )
    return _session_out(request, row)


@api.get("/sessions", response_model=list[SessionListItem])
async def list_sessions(
    request: Request,
    learner: str = Depends(learner_id),
    svc: ConversationService = Depends(get_service),
) -> list[SessionListItem]:
    catalog = request.app.state.catalog
    rows = await svc.list_sessions(learner)
    return [
        SessionListItem(
            id=r.id,
            scenario_id=r.scenario_id,
            scenario_title=catalog.resolve(r.scenario_id, r.scenario).title,
            level=r.level,
            status=r.status,
            created_at=as_utc(r.created_at),
        )
        for r in rows
    ]


@api.get("/sessions/{session_id}", response_model=SessionOut)
async def get_session(
    session_id: str,
    request: Request,
    learner: str = Depends(learner_id),
    svc: ConversationService = Depends(get_service),
) -> SessionOut:
    return _session_out(request, await svc.get_session(session_id, learner))


@api.post("/sessions/{session_id}/turns", response_model=TurnOut, status_code=201)
async def take_turn(
    session_id: str,
    request: Request,
    audio: UploadFile | None = File(default=None),
    text: str | None = Form(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=64),
    learner: str = Depends(learner_id),
    svc: ConversationService = Depends(get_service),
) -> TurnOut:
    if (audio is None) == (not text):
        raise AppError("Send either an audio recording or a text answer.")
    await rate_limit_turns(request, learner)

    turn = await svc.take_turn(
        session_id=session_id,
        learner_id=learner,
        text=text,
        audio=await _read_audio(request, audio) if audio is not None else None,
        idempotency_key=idempotency_key,
    )
    return TurnOut.of(turn, tts_enabled=request.app.state.providers.tts is not None)


@api.get("/sessions/{session_id}/turns/{turn_id}/audio")
async def turn_audio(
    session_id: str,
    turn_id: str,
    learner: str = Depends(learner_id),
    svc: ConversationService = Depends(get_service),
) -> FileResponse:
    path = await svc.tutor_audio(session_id, learner, turn_id)
    # Content-addressed and immutable: browsers may cache it for a long time.
    return FileResponse(path, media_type="audio/mpeg", headers=AUDIO_CACHE)


@api.post("/sessions/{session_id}/finish", response_model=SessionSummary)
async def finish_session(
    session_id: str,
    background: BackgroundTasks,
    learner: str = Depends(learner_id),
    svc: ConversationService = Depends(get_service),
    evaluations: EvaluationService = Depends(get_evaluations),
) -> SessionSummary:
    result = await svc.finish_session(session_id, learner)
    if result.placement_finished:
        # The placement test gives the first evaluation now, not tomorrow.
        background.add_task(_evaluate_in_background, evaluations, learner, placement=True)
    return result.summary


# --- Dictionary ---------------------------------------------------------------------------


@api.post("/dictionary", response_model=DictionaryOut)
async def dictionary_lookup(
    request: Request,
    query: str | None = Form(default=None, max_length=200),
    audio: UploadFile | None = File(default=None),
    learner: str = Depends(learner_id),
    svc: DictionaryService = Depends(get_dictionary),
) -> DictionaryOut:
    if (audio is None) == (not query):
        raise AppError("Envoie soit un mot écrit, soit un enregistrement.")
    await rate_limit_dictionary(request, learner)
    out = await svc.lookup(
        learner,
        query=query,
        audio=await _read_audio(request, audio) if audio is not None else None,
    )
    result = DictionaryResult.model_validate(out["result"])
    tts = request.app.state.providers.tts is not None
    urls = [f"/api/dictionary/{out['key']}/audio?i={i}" for i in range(len(result.speakable()))]
    return DictionaryOut(
        key=out["key"],
        query=out["query"],
        heard=out["heard"],
        cached=out["cached"],
        result=result,
        audio=urls if tts else [],
    )


@api.get("/dictionary/{key}/audio")
async def dictionary_audio(
    key: str = PathParam(pattern=r"^[0-9a-f]{64}$"),
    i: int = Query(default=0, ge=0, le=50),
    learner: str = Depends(learner_id),
    svc: DictionaryService = Depends(get_dictionary),
) -> FileResponse:
    return FileResponse(await svc.audio(key, i), media_type="audio/mpeg", headers=AUDIO_CACHE)


# --- Custom scenarios (situations described by the learner) -------------------------------


@api.post("/custom-scenarios", response_model=CustomScenarioOut, status_code=201)
async def propose_scenario(
    request: Request,
    level: Level = Form(),
    explain_lang: ExplainLang = Form(default="fr"),
    description: str | None = Form(default=None, max_length=2000),
    base_scenario_id: str | None = Form(default=None, max_length=64),
    audio: UploadFile | None = File(default=None),
    learner: str = Depends(learner_id),
    svc: CustomScenarioService = Depends(get_custom_scenarios),
) -> CustomScenarioOut:
    if audio is not None and description:
        raise AppError("Envoie soit une description écrite, soit un enregistrement.")
    await rate_limit_scenarios(request, learner)
    row, heard = await svc.propose(
        learner,
        description=description,
        audio=await _read_audio(request, audio) if audio is not None else None,
        level=level,
        explain_lang=explain_lang,
        base_scenario_id=base_scenario_id or None,
    )
    return CustomScenarioOut.of(row, heard)


@api.get("/custom-scenarios", response_model=list[CustomScenarioOut])
async def list_custom_scenarios(
    learner: str = Depends(learner_id),
    svc: CustomScenarioService = Depends(get_custom_scenarios),
) -> list[CustomScenarioOut]:
    return [CustomScenarioOut.of(r) for r in await svc.list(learner)]


@api.get("/custom-scenarios/{scenario_id}", response_model=CustomScenarioOut)
async def get_custom_scenario(
    scenario_id: str,
    learner: str = Depends(learner_id),
    svc: CustomScenarioService = Depends(get_custom_scenarios),
) -> CustomScenarioOut:
    return CustomScenarioOut.of(await svc.get(scenario_id, learner))


@api.post("/custom-scenarios/{scenario_id}/revise", response_model=CustomScenarioOut)
async def revise_scenario(
    scenario_id: str,
    request: Request,
    instruction: str | None = Form(default=None, max_length=2000),
    audio: UploadFile | None = File(default=None),
    learner: str = Depends(learner_id),
    svc: CustomScenarioService = Depends(get_custom_scenarios),
) -> CustomScenarioOut:
    if (audio is None) == (not instruction):
        raise AppError("Envoie soit une modification écrite, soit un enregistrement.")
    await rate_limit_scenarios(request, learner)
    row, heard = await svc.revise(
        scenario_id,
        learner,
        instruction=instruction,
        audio=await _read_audio(request, audio) if audio is not None else None,
    )
    return CustomScenarioOut.of(row, heard)


@api.post("/custom-scenarios/{scenario_id}/start", response_model=SessionOut, status_code=201)
async def start_custom_scenario(
    scenario_id: str,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=64),
    learner: str = Depends(learner_id),
    svc: CustomScenarioService = Depends(get_custom_scenarios),
) -> SessionOut:
    await rate_limit_scenarios(request, learner)
    return _session_out(request, await svc.start(scenario_id, learner, idempotency_key))


@api.delete("/custom-scenarios/{scenario_id}", status_code=204)
async def delete_custom_scenario(
    scenario_id: str,
    learner: str = Depends(learner_id),
    svc: CustomScenarioService = Depends(get_custom_scenarios),
) -> None:
    await svc.delete(scenario_id, learner)


# --- Corrections and notes ----------------------------------------------------------------


@api.post("/corrections", response_model=CorrectionOut, status_code=201)
async def correct_text(
    request: Request,
    text: str | None = Form(default=None, max_length=5000),
    audio: UploadFile | None = File(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=64),
    learner: str = Depends(learner_id),
    svc: CorrectionService = Depends(get_corrections),
) -> CorrectionOut:
    if (audio is None) == (not text):
        raise AppError("Envoie soit un texte écrit, soit un enregistrement.")
    await rate_limit_corrections(request, learner)
    row = await svc.correct(
        learner,
        text=text,
        audio=await _read_audio(request, audio) if audio is not None else None,
        idempotency_key=idempotency_key,
    )
    return CorrectionOut.of(row, tts_enabled=request.app.state.providers.tts is not None)


@api.get("/corrections", response_model=list[CorrectionListItem])
async def list_corrections(
    learner: str = Depends(learner_id),
    svc: CorrectionService = Depends(get_corrections),
) -> list[CorrectionListItem]:
    return [CorrectionListItem.of(r) for r in await svc.list(learner)]


@api.get("/corrections/{correction_id}", response_model=CorrectionOut)
async def get_correction(
    correction_id: str,
    request: Request,
    learner: str = Depends(learner_id),
    svc: CorrectionService = Depends(get_corrections),
) -> CorrectionOut:
    row = await svc.get(correction_id, learner)
    return CorrectionOut.of(row, tts_enabled=request.app.state.providers.tts is not None)


@api.delete("/corrections/{correction_id}", status_code=204)
async def delete_correction(
    correction_id: str,
    learner: str = Depends(learner_id),
    svc: CorrectionService = Depends(get_corrections),
) -> None:
    await svc.delete(correction_id, learner)


@api.post("/corrections/{correction_id}/review", response_model=CardOut, status_code=201)
async def correction_to_review(
    correction_id: str,
    body: CorrectionReviewIn,
    learner: str = Depends(learner_id),
    svc: CorrectionService = Depends(get_corrections),
) -> CardOut:
    return CardOut.of(await svc.to_review(learner, correction_id, body.kind, body.index))


@api.get("/corrections/{correction_id}/audio")
async def correction_audio(
    correction_id: str,
    part: Literal["corrected", "improved"] = Query(default="improved"),
    learner: str = Depends(learner_id),
    svc: CorrectionService = Depends(get_corrections),
) -> FileResponse:
    path = await svc.audio(correction_id, learner, part)
    return FileResponse(path, media_type="audio/mpeg", headers=AUDIO_CACHE)


# --- Review cards -------------------------------------------------------------------------


@api.get("/review", response_model=CardsOut)
async def review_due(
    limit: int = Query(default=20, ge=1, le=100),
    learner: str = Depends(learner_id),
    reviews: ReviewService = Depends(get_reviews),
) -> CardsOut:
    cards = await reviews.due(learner, limit)
    return CardsOut(cards=[CardOut.of(c) for c in cards], due=await reviews.count_due(learner))


@api.get("/review/cards", response_model=CardsOut)
async def review_cards(
    kind: Literal["rule", "word"] | None = None,
    learner: str = Depends(learner_id),
    reviews: ReviewService = Depends(get_reviews),
) -> CardsOut:
    cards = await reviews.cards(learner, kind)
    return CardsOut(cards=[CardOut.of(c) for c in cards], due=await reviews.count_due(learner))


@api.post("/review/words", response_model=CardOut, status_code=201)
async def save_word(
    body: WordIn,
    learner: str = Depends(learner_id),
    reviews: ReviewService = Depends(get_reviews),
) -> CardOut:
    card = await reviews.add_word(learner, de=body.de, meaning=body.meaning, example=body.example)
    return CardOut.of(card)


@api.post("/review/{card_id}", response_model=CardOut)
async def grade_card(
    card_id: str,
    body: GradeIn,
    learner: str = Depends(learner_id),
    reviews: ReviewService = Depends(get_reviews),
) -> CardOut:
    return CardOut.of(await reviews.grade(learner, card_id, body.grade))


@api.delete("/review/{card_id}", status_code=204)
async def delete_card(
    card_id: str,
    learner: str = Depends(learner_id),
    reviews: ReviewService = Depends(get_reviews),
) -> None:
    await reviews.delete(learner, card_id)


def _session_out(request: Request, row) -> SessionOut:  # noqa: ANN001
    scenario = request.app.state.catalog.resolve(row.scenario_id, row.scenario)
    return SessionOut.of(row, scenario, tts_enabled=request.app.state.providers.tts is not None)
