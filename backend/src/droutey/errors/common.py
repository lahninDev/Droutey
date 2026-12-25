"""Errors that any admin endpoint can return."""

from droutey.errors.base import ApiError, ErrorCode

UNAUTHORIZED = ApiError(ErrorCode.UNAUTHORIZED, "Authentication required.")
FORBIDDEN_ORIGIN = ApiError(ErrorCode.FORBIDDEN_ORIGIN, "Origin does not match request host.")
UNSUPPORTED_MEDIA_TYPE = ApiError(
    ErrorCode.UNSUPPORTED_MEDIA_TYPE, "Admin request bodies must use Content-Type: application/json."
)
BODY_TOO_LARGE = ApiError(ErrorCode.REQUEST_TOO_LARGE, "Request body too large.")
VALIDATION_FAILED = ApiError(ErrorCode.VALIDATION_ERROR, "Request validation failed.")
INVALID_CURSOR = ApiError(ErrorCode.VALIDATION_ERROR, "Invalid cursor.")
INTERNAL_ERROR = ApiError(ErrorCode.INTERNAL_ERROR, "Internal error.")
