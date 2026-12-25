"""Model price errors."""

from droutey.errors.base import ApiError, ErrorCode

PRICE_NOT_FOUND = ApiError(ErrorCode.NOT_FOUND, "Price not found.")
PRICE_PATTERN_TAKEN = ApiError(
    ErrorCode.CONFLICT, "A price for this model pattern already exists for this provider."
)
