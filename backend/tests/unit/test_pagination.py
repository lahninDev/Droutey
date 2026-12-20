"""Unit tests for admin cursor pagination helpers (T-202, API §3.1)."""

import base64
import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest

from droutey.admin.pagination import decode_cursor, encode_cursor
from droutey.errors import DrouteyError, ErrorCode


def _raw_cursor(payload: bytes) -> str:
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def test_cursor_round_trip_preserves_timestamp_and_id() -> None:
    timestamp = datetime(2026, 1, 15, 12, 0, 0, 123456, tzinfo=UTC)
    item_id = uuid.UUID("12345678-1234-5678-1234-567812345678")

    cursor = encode_cursor(timestamp, item_id)

    assert "|" not in cursor
    assert "=" not in cursor
    decoded_at, decoded_id = decode_cursor(cursor)
    assert decoded_at == timestamp
    assert decoded_at.tzinfo is UTC
    assert decoded_id == item_id


def test_cursor_is_opaque_and_normalizes_to_utc() -> None:
    local = datetime(2026, 1, 15, 14, 0, 0, tzinfo=timezone(timedelta(hours=2)))
    item_id = uuid.UUID(int=7)

    cursor = encode_cursor(local, item_id)
    decoded_at, decoded_id = decode_cursor(cursor)

    assert decoded_at == datetime(2026, 1, 15, 12, 0, 0, tzinfo=UTC)
    assert decoded_at.utcoffset() == timedelta(0)
    assert decoded_id == item_id
    assert "2026-01-15" not in cursor


@pytest.mark.parametrize(
    "cursor",
    [
        "",
        "not base64!",
        "!!!!",
        _raw_cursor(b"no-separator"),
        _raw_cursor(b"|12345678-1234-5678-1234-567812345678"),
        _raw_cursor(b"2026-01-15T12:00:00+00:00|"),
        _raw_cursor(b"not-a-date|12345678-1234-5678-1234-567812345678"),
        _raw_cursor(b"2026-01-15T12:00:00+00:00|not-a-uuid"),
        _raw_cursor(b"2026-01-15T12:00:00|12345678-1234-5678-1234-567812345678"),
        _raw_cursor(b"\xff\xfe|12345678-1234-5678-1234-567812345678"),
    ],
)
def test_malformed_cursor_raises_validation_error(cursor: str) -> None:
    with pytest.raises(DrouteyError) as exc_info:
        decode_cursor(cursor)
    assert exc_info.value.code is ErrorCode.VALIDATION_ERROR
    assert exc_info.value.status == 422
