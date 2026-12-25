"""Local key errors."""

from droutey.errors.base import ApiError, ErrorCode

KEY_NOT_FOUND = ApiError(ErrorCode.NOT_FOUND, "Key not found.")
KEY_NAME_TAKEN = ApiError(ErrorCode.CONFLICT, "A key with this name already exists.")
KEY_REVOKED = ApiError(ErrorCode.CONFLICT, "Revoked keys cannot be modified.")
KEY_NOT_REVOKED = ApiError(ErrorCode.CONFLICT, "Only revoked keys can be deleted. Revoke the key first.")
