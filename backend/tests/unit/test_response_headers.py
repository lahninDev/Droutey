from collections.abc import Mapping
from typing import cast

import httpx
import pytest

from droutey.providers.base import (
    FORWARDED_RESPONSE_HEADERS,
    ProviderKind,
    filter_response_headers,
)
from droutey.providers.registry import get_adapter


def test_forwarded_response_headers_is_the_exact_allowlist() -> None:
    assert (
        frozenset(
            {
                "content-type",
                "retry-after",
                "x-request-id",
                "request-id",
                "openai-processing-ms",
            }
        )
        == FORWARDED_RESPONSE_HEADERS
    )


@pytest.mark.parametrize(
    ("headers", "expected"),
    [
        ({}, {}),
        (
            {"Content-Type": "application/json"},
            {"content-type": "application/json"},
        ),
        (
            {"RETRY-AFTER": "30"},
            {"retry-after": "30"},
        ),
        (
            {"X-Request-Id": "req_1", "Request-Id": "req_2"},
            {"x-request-id": "req_1", "request-id": "req_2"},
        ),
        (
            {"OpenAI-Processing-Ms": "123"},
            {"openai-processing-ms": "123"},
        ),
        (
            {
                "X-RateLimit-Remaining-Requests": "9",
                "x-ratelimit-reset-tokens": "1s",
                "Anthropic-RateLimit-Requests-Remaining": "5",
                "anthropic-ratelimit-input-tokens-remaining": "1000",
            },
            {
                "x-ratelimit-remaining-requests": "9",
                "x-ratelimit-reset-tokens": "1s",
                "anthropic-ratelimit-requests-remaining": "5",
                "anthropic-ratelimit-input-tokens-remaining": "1000",
            },
        ),
        (
            {
                "Content-Length": "12",
                "Content-Encoding": "gzip",
                "Transfer-Encoding": "chunked",
                "Connection": "keep-alive",
                "Set-Cookie": "session=secret",
                "Authorization": "Bearer secret",
                "X-Custom": "value",
                "X-RateLimit": "not-allowlisted",
                "Anthropic-Beta": "prompt-caching",
                "Content-Type": "text/event-stream",
            },
            {"content-type": "text/event-stream"},
        ),
        (
            {
                "content-type": "text/plain; charset=utf-8",
                "x-request-id": "abc, def",
            },
            {
                "content-type": "text/plain; charset=utf-8",
                "x-request-id": "abc, def",
            },
        ),
    ],
)
def test_filter_response_headers_keeps_only_allowlist(
    headers: Mapping[str, str], expected: dict[str, str]
) -> None:
    assert filter_response_headers(headers) == expected


def test_filter_response_headers_accepts_httpx_headers() -> None:
    headers = httpx.Headers(
        {
            "Content-Type": "application/json",
            "X-Request-Id": "req_1",
            "X-RateLimit-Remaining-Requests": "9",
            "Anthropic-RateLimit-Tokens-Remaining": "42",
            "Set-Cookie": "session=secret",
            "Content-Length": "100",
            "Connection": "close",
            "X-Secret": "nope",
        }
    )
    filtered = filter_response_headers(headers)
    assert filtered == {
        "content-type": "application/json",
        "x-request-id": "req_1",
        "x-ratelimit-remaining-requests": "9",
        "anthropic-ratelimit-tokens-remaining": "42",
    }
    assert set(filtered) <= FORWARDED_RESPONSE_HEADERS | {
        "x-ratelimit-remaining-requests",
        "anthropic-ratelimit-tokens-remaining",
    }


def test_filter_response_headers_never_forwards_forbidden_headers() -> None:
    forbidden = [
        "content-length",
        "content-encoding",
        "transfer-encoding",
        "connection",
        "set-cookie",
    ]
    headers = {name: "x" for name in forbidden}
    assert filter_response_headers(headers) == {}


def test_registry_raises_key_error_for_unregistered_kind() -> None:
    with pytest.raises(KeyError):
        get_adapter(cast(ProviderKind, "unknown"))
