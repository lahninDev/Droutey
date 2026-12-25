"""Router settings errors."""

from droutey.errors.base import ApiError, ErrorCode

SETTINGS_NOT_INITIALIZED = ApiError(ErrorCode.INTERNAL_ERROR, "Router settings are not initialized.")
