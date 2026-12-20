"""Opaque cursor helpers for newest-first admin list endpoints (API §3.1)."""

import base64
import binascii
import uuid
from datetime import UTC, datetime

from droutey.errors import DrouteyError, ErrorCode

DEFAULT_LIMIT = 50
MAX_LIMIT = 200

Cursor = tuple[datetime, uuid.UUID]


def _invalid_cursor() -> DrouteyError:
    return DrouteyError(ErrorCode.VALIDATION_ERROR, "Invalid cursor.")


def encode_cursor(timestamp: datetime, item_id: uuid.UUID) -> str:
    """Encode a ``(timestamp, id)`` keyset position as an opaque base64url string."""
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=UTC)
    payload = f"{timestamp.astimezone(UTC).isoformat()}|{item_id}"
    return base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> Cursor:
    """Decode a cursor produced by :func:`encode_cursor`; malformed values raise ``validation_error``."""
    if not cursor:
        raise _invalid_cursor()
    padding = "=" * (-len(cursor) % 4)
    try:
        payload = base64.b64decode(cursor + padding, altchars=b"-_", validate=True).decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise _invalid_cursor() from None
    timestamp_text, separator, item_id_text = payload.partition("|")
    if not separator or not timestamp_text or not item_id_text:
        raise _invalid_cursor()
    try:
        timestamp = datetime.fromisoformat(timestamp_text)
        item_id = uuid.UUID(item_id_text)
    except ValueError:
        raise _invalid_cursor() from None
    if timestamp.tzinfo is None:
        raise _invalid_cursor()
    return timestamp.astimezone(UTC), item_id
