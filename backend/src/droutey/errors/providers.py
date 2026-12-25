"""Provider errors."""

from droutey.errors.base import ApiError, ErrorCode

PROVIDER_NOT_FOUND = ApiError(ErrorCode.NOT_FOUND, "Provider not found.")
PROVIDER_NAME_TAKEN = ApiError(ErrorCode.CONFLICT, "A provider with this name already exists.")
PROVIDER_HAS_KEYS = ApiError(ErrorCode.CONFLICT, "Provider has local keys and cannot be deleted.")
