"""Every error the app raises. ``errors/<area>.py`` defines the ones the admin API documents (ADR-037)."""

from droutey.errors.base import ERROR_STATUS, ApiError, DrouteyError, ErrorCode

__all__ = ["ERROR_STATUS", "ApiError", "DrouteyError", "ErrorCode"]
