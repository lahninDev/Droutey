"""Login and password errors."""

from droutey.errors.base import ApiError, ErrorCode

INVALID_CREDENTIALS = ApiError(ErrorCode.INVALID_CREDENTIALS, "Invalid credentials.")
WRONG_CURRENT_PASSWORD = ApiError(ErrorCode.INVALID_CREDENTIALS, "Current password is incorrect.")
TOO_MANY_LOGIN_ATTEMPTS = ApiError(
    ErrorCode.TOO_MANY_LOGIN_ATTEMPTS, "Too many failed login attempts. Try again later."
)
