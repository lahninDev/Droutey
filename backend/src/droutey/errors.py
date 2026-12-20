"""Error codes and the admin error envelope (docs/API.md §2.4 and §3.1).

``ErrorCode`` is shared by the proxy and the admin API. The proxy renders errors in the provider's native
format (``proxy/responses.py``); everything else is rendered here as::

    {"error": {"code": "...", "message": "...", "details": [...]}}

Rules: messages never contain secrets; validation details never echo input values.
"""

import logging
from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Any, Final

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


class ErrorCode(StrEnum):
    # --- proxy: authentication (401) ---
    MISSING_API_KEY = "missing_api_key"
    INVALID_API_KEY = "invalid_api_key"
    KEY_REVOKED = "key_revoked"
    KEY_EXPIRED = "key_expired"
    # --- proxy: authorization (403) ---
    ROUTER_SUSPENDED = "router_suspended"
    PROVIDER_DISABLED = "provider_disabled"
    KEY_DISABLED = "key_disabled"
    MODEL_NOT_ALLOWED = "model_not_allowed"
    BUDGET_EXCEEDED = "budget_exceeded"
    PRICE_UNKNOWN = "price_unknown"
    # --- proxy: transient limits (429) ---
    RATE_LIMITED = "rate_limited"
    CONCURRENCY_LIMITED = "concurrency_limited"
    # --- shared: request problems ---
    INVALID_REQUEST = "invalid_request"
    NOT_FOUND = "not_found"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    REQUEST_TOO_LARGE = "request_too_large"
    # --- proxy: upstream / runtime ---
    UPSTREAM_UNREACHABLE = "upstream_unreachable"
    UPSTREAM_TIMEOUT = "upstream_timeout"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    STREAM_INTERRUPTED = "stream_interrupted"
    SERVICE_UNAVAILABLE = "service_unavailable"
    INTERNAL_ERROR = "internal_error"
    # --- admin ---
    UNAUTHORIZED = "unauthorized"
    INVALID_CREDENTIALS = "invalid_credentials"
    TOO_MANY_LOGIN_ATTEMPTS = "too_many_login_attempts"
    FORBIDDEN_ORIGIN = "forbidden_origin"
    CONFLICT = "conflict"
    UNSUPPORTED_MEDIA_TYPE = "unsupported_media_type"
    VALIDATION_ERROR = "validation_error"


ERROR_STATUS: Final[Mapping[ErrorCode, int]] = {
    ErrorCode.MISSING_API_KEY: 401,
    ErrorCode.INVALID_API_KEY: 401,
    ErrorCode.KEY_REVOKED: 401,
    ErrorCode.KEY_EXPIRED: 401,
    ErrorCode.ROUTER_SUSPENDED: 403,
    ErrorCode.PROVIDER_DISABLED: 403,
    ErrorCode.KEY_DISABLED: 403,
    ErrorCode.MODEL_NOT_ALLOWED: 403,
    ErrorCode.BUDGET_EXCEEDED: 403,
    ErrorCode.PRICE_UNKNOWN: 403,
    ErrorCode.RATE_LIMITED: 429,
    ErrorCode.CONCURRENCY_LIMITED: 429,
    ErrorCode.INVALID_REQUEST: 400,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.METHOD_NOT_ALLOWED: 405,
    ErrorCode.REQUEST_TOO_LARGE: 413,
    ErrorCode.UPSTREAM_UNREACHABLE: 502,
    ErrorCode.UPSTREAM_TIMEOUT: 504,
    ErrorCode.DEADLINE_EXCEEDED: 504,
    # Only ever sent as a mid-stream event; 502 is used if it must become a status.
    ErrorCode.STREAM_INTERRUPTED: 502,
    ErrorCode.SERVICE_UNAVAILABLE: 503,
    ErrorCode.INTERNAL_ERROR: 500,
    ErrorCode.UNAUTHORIZED: 401,
    ErrorCode.INVALID_CREDENTIALS: 401,
    ErrorCode.TOO_MANY_LOGIN_ATTEMPTS: 429,
    ErrorCode.FORBIDDEN_ORIGIN: 403,
    ErrorCode.CONFLICT: 409,
    ErrorCode.UNSUPPORTED_MEDIA_TYPE: 415,
    ErrorCode.VALIDATION_ERROR: 422,
}


class DrouteyError(Exception):
    """The one exception type services and the proxy raise for expected failures."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        details: Sequence[Mapping[str, Any]] | None = None,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details
        self.retry_after = retry_after

    @property
    def status(self) -> int:
        return ERROR_STATUS[self.code]

    def __repr__(self) -> str:
        return f"DrouteyError(code={self.code.value!r}, message={self.message!r})"


def admin_error_body(
    code: ErrorCode, message: str, details: Sequence[Mapping[str, Any]] | None = None
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": code.value, "message": message}
    if details is not None:
        error["details"] = [dict(d) for d in details]
    return {"error": error}


def admin_error_response(
    code: ErrorCode,
    message: str,
    *,
    details: Sequence[Mapping[str, Any]] | None = None,
    retry_after: int | None = None,
) -> JSONResponse:
    headers = {"Retry-After": str(retry_after)} if retry_after is not None else None
    return JSONResponse(
        admin_error_body(code, message, details), status_code=ERROR_STATUS[code], headers=headers
    )


_HTTP_STATUS_CODES: Final[Mapping[int, ErrorCode]] = {
    400: ErrorCode.INVALID_REQUEST,
    401: ErrorCode.UNAUTHORIZED,
    404: ErrorCode.NOT_FOUND,
    405: ErrorCode.METHOD_NOT_ALLOWED,
    409: ErrorCode.CONFLICT,
    413: ErrorCode.REQUEST_TOO_LARGE,
    415: ErrorCode.UNSUPPORTED_MEDIA_TYPE,
    422: ErrorCode.VALIDATION_ERROR,
}


async def _handle_droutey_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DrouteyError)  # noqa: S101 - registered for this type only
    return admin_error_response(exc.code, exc.message, details=exc.details, retry_after=exc.retry_after)


async def _handle_validation_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)  # noqa: S101 - registered for this type only
    # Only location and message: the offending input may be a password or credential.
    details = [{"loc": list(err.get("loc", ())), "msg": str(err.get("msg", ""))} for err in exc.errors()]
    return admin_error_response(ErrorCode.VALIDATION_ERROR, "Request validation failed.", details=details)


async def _handle_http_exception(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)  # noqa: S101 - registered for this type only
    code = _HTTP_STATUS_CODES.get(exc.status_code, ErrorCode.INTERNAL_ERROR)
    message = exc.detail if isinstance(exc.detail, str) else code.value.replace("_", " ").capitalize()
    response = admin_error_response(code, message)
    response.status_code = exc.status_code
    return response


async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled exception", extra={"path": request.url.path})
    return admin_error_response(ErrorCode.INTERNAL_ERROR, "Internal error.")


def install_error_handlers(app: FastAPI) -> None:
    """Render every non-proxy error with the admin envelope."""
    app.add_exception_handler(DrouteyError, _handle_droutey_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_exception_handler(Exception, _handle_unexpected)
