"""Provider and model template errors."""

from droutey.errors.base import ApiError, ErrorCode

TEMPLATE_REFRESH_FAILED = ApiError(
    ErrorCode.UPSTREAM_UNREACHABLE, "Could not refresh model templates from OpenCode."
)
