"""Error codes and the exception every layer raises (docs/API.md §2.4 and §3.1).

``ErrorCode`` is shared by the proxy and the admin API. The proxy renders errors in the provider's native
format (``proxy/responses.py``); everything else is rendered by ``api/error_handlers.py`` as::

    {"error": {"code": "...", "message": "...", "details": [...]}}

Rules: messages never contain secrets; validation details never echo input values.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final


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


@dataclass(frozen=True, slots=True)
class ApiError:
    """An error defined once: services raise it by calling it, and the API docs list it."""

    code: ErrorCode
    message: str

    @property
    def status(self) -> int:
        return ERROR_STATUS[self.code]

    def __call__(self, *, retry_after: int | None = None) -> DrouteyError:
        return DrouteyError(self.code, self.message, retry_after=retry_after)
