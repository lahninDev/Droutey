"""Proxy JSON-body parsing rejects malformed and deeply nested bodies as 400, not 500."""

import pytest

from droutey.errors import DrouteyError, ErrorCode
from droutey.proxy.routes import _parse_json_object


@pytest.mark.parametrize(
    "raw",
    [
        b"not json",
        b"[1, 2, 3]",
        b'"a string"',
        b"",
        b"\xff\xfe",  # invalid UTF-8
    ],
)
def test_non_object_or_malformed_bodies_raise_invalid_request(raw: bytes) -> None:
    with pytest.raises(DrouteyError) as exc_info:
        _parse_json_object(raw)
    assert exc_info.value.code is ErrorCode.INVALID_REQUEST


def test_deeply_nested_json_raises_invalid_request_not_recursionerror() -> None:
    # CPython's JSON decoder recurses per array level; a very deep body would raise RecursionError,
    # which (before the fix) escaped as an unhandled 500. It must be a clean invalid_request.
    raw = b"[" * 20000 + b"]" * 20000
    with pytest.raises(DrouteyError) as exc_info:
        _parse_json_object(raw)
    assert exc_info.value.code is ErrorCode.INVALID_REQUEST
