"""Domain errors and their mapping to HTTP responses.

Services raise these; only the API layer knows about status codes.
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)


class AppError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(self, message: str, *, headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.headers = headers or {}


class AuthRequiredError(AppError):
    status_code = 401
    code = "auth_required"


class InvalidCredentialsError(AppError):
    status_code = 401
    code = "invalid_credentials"


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"


class ConflictError(AppError):
    status_code = 409
    code = "conflict"


class PayloadTooLargeError(AppError):
    status_code = 413
    code = "payload_too_large"


class UnsupportedMediaError(AppError):
    status_code = 415
    code = "unsupported_media"


class RateLimitedError(AppError):
    status_code = 429
    code = "rate_limited"


class ProviderError(AppError):
    """An external AI provider (STT, LLM, TTS) failed after retries."""

    status_code = 502
    code = "provider_error"


class ProviderBusyError(ProviderError):
    """The provider's rate limit is still reached after retries: retrying later will work.

    Free tiers meter tokens per minute, so this is expected now and then. 503 with
    Retry-After lets the client retry the same request (same idempotency key) on its own.
    """

    status_code = 503
    code = "provider_busy"


class EmptyTranscriptError(AppError):
    status_code = 422
    code = "empty_transcript"


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _handle_app_error(request: Request, exc: AppError) -> JSONResponse:
        # Provider failures are operational problems: make them visible in the server log.
        log = logger.error if exc.status_code >= 500 else logger.info
        log("%s %s -> %s %s", request.method, request.url.path, exc.status_code, exc.message)
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
            headers=exc.headers,
        )
