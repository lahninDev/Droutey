"""Renders errors outside the proxy with the admin envelope (docs/API.md §3.1)."""

import logging
from collections.abc import Mapping, Sequence
from typing import Any, Final

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from droutey.errors import ERROR_STATUS, DrouteyError, ErrorCode
from droutey.errors.common import INTERNAL_ERROR, VALIDATION_FAILED

logger = logging.getLogger(__name__)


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
    return admin_error_response(VALIDATION_FAILED.code, VALIDATION_FAILED.message, details=details)


async def _handle_http_exception(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)  # noqa: S101 - registered for this type only
    code = _HTTP_STATUS_CODES.get(exc.status_code, ErrorCode.INTERNAL_ERROR)
    message = exc.detail if isinstance(exc.detail, str) else code.value.replace("_", " ").capitalize()
    response = admin_error_response(code, message)
    response.status_code = exc.status_code
    return response


async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled exception", extra={"path": request.url.path})
    return admin_error_response(INTERNAL_ERROR.code, INTERNAL_ERROR.message)


def install_error_handlers(app: FastAPI) -> None:
    """Render every non-proxy error with the admin envelope."""
    app.add_exception_handler(DrouteyError, _handle_droutey_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_exception_handler(Exception, _handle_unexpected)
