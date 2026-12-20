import json
from pathlib import Path

import pytest

from droutey import __version__
from droutey.errors import ErrorCode
from droutey.providers.anthropic import (
    COUNT_TOKENS,
    MESSAGES,
    MODELS,
    AnthropicAdapter,
    AnthropicStreamObserver,
)
from droutey.providers.base import EndpointSpec, PreparedRequest, SSEEvent, Usage
from droutey.providers.registry import get_adapter
from droutey.providers.sse import SSEParser

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "anthropic"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def parse_events(stream: bytes) -> list[SSEEvent]:
    parser = SSEParser()
    events = parser.feed(stream)
    assert parser.flush() == b""
    return events


@pytest.fixture
def adapter() -> AnthropicAdapter:
    return AnthropicAdapter()


def test_endpoint_table_matches_architecture(adapter: AnthropicAdapter) -> None:
    assert adapter.kind == "anthropic"
    assert adapter.endpoints == (
        EndpointSpec(
            name="anthropic.messages",
            method="POST",
            path="/v1/messages",
            upstream_path="/v1/messages",
            requires_model=True,
            billable=True,
            streamable=True,
            is_model_list=False,
        ),
        EndpointSpec(
            name="anthropic.count_tokens",
            method="POST",
            path="/v1/messages/count_tokens",
            upstream_path="/v1/messages/count_tokens",
            requires_model=True,
            billable=False,
            streamable=False,
            is_model_list=False,
        ),
        EndpointSpec(
            name="anthropic.models",
            method="GET",
            path="/v1/models",
            upstream_path="/v1/models",
            requires_model=False,
            billable=False,
            streamable=False,
            is_model_list=True,
        ),
    )
    assert adapter.test_endpoint == MODELS


@pytest.mark.parametrize(
    ("method", "path", "expected_name"),
    [
        ("POST", "/v1/messages", "anthropic.messages"),
        ("POST", "/v1/messages/count_tokens", "anthropic.count_tokens"),
        ("GET", "/v1/models", "anthropic.models"),
    ],
)
def test_resolve_endpoint(adapter: AnthropicAdapter, method: str, path: str, expected_name: str) -> None:
    endpoint = adapter.resolve_endpoint(method, path)
    assert endpoint is not None
    assert endpoint.name == expected_name


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/v1/messages"),
        ("GET", "/v1/messages/count_tokens"),
        ("POST", "/v1/models"),
        ("POST", "/v1/chat/completions"),
        ("POST", "/v1/messages/"),
        ("GET", "/v1/unknown"),
    ],
)
def test_resolve_endpoint_returns_none_for_unsupported_combinations(
    adapter: AnthropicAdapter, method: str, path: str
) -> None:
    assert adapter.resolve_endpoint(method, path) is None


@pytest.mark.parametrize(
    ("path", "exists"),
    [
        ("/v1/messages", True),
        ("/v1/messages/count_tokens", True),
        ("/v1/models", True),
        ("/v1/responses", False),
        ("/v1/models/", False),
    ],
)
def test_path_exists(adapter: AnthropicAdapter, path: str, exists: bool) -> None:
    assert adapter.path_exists(path) is exists


@pytest.mark.parametrize(
    ("base_url", "endpoint", "query_string", "expected"),
    [
        (
            "https://api.anthropic.com",
            MESSAGES,
            "",
            "https://api.anthropic.com/v1/messages",
        ),
        (
            "https://api.anthropic.com/",
            MESSAGES,
            "",
            "https://api.anthropic.com/v1/messages",
        ),
        (
            "https://api.deepseek.com/anthropic",
            MESSAGES,
            "",
            "https://api.deepseek.com/anthropic/v1/messages",
        ),
        (
            "https://api.deepseek.com/anthropic/",
            COUNT_TOKENS,
            "",
            "https://api.deepseek.com/anthropic/v1/messages/count_tokens",
        ),
        (
            "https://api.anthropic.com",
            MODELS,
            "",
            "https://api.anthropic.com/v1/models",
        ),
        (
            "https://api.anthropic.com",
            MODELS,
            "limit=20&after_id=claude-sonnet-4-5",
            "https://api.anthropic.com/v1/models?limit=20&after_id=claude-sonnet-4-5",
        ),
        (
            "https://api.anthropic.com/",
            MODELS,
            "?limit=5&before_id=claude-haiku-4-5",
            "https://api.anthropic.com/v1/models?limit=5&before_id=claude-haiku-4-5",
        ),
    ],
)
def test_upstream_url(
    adapter: AnthropicAdapter,
    base_url: str,
    endpoint: EndpointSpec,
    query_string: str,
    expected: str,
) -> None:
    assert adapter.upstream_url(base_url, endpoint, query_string) == expected


def test_upstream_headers_forward_allowlist_and_drop_everything_else(
    adapter: AnthropicAdapter,
) -> None:
    credential = "sk-ant-api03-upstream-secret"
    client_headers = {
        "Authorization": "Bearer drt_client_secret",
        "x-api-key": "drt_client_secret",
        "Anthropic-Version": "2024-06-01",
        "anthropic-beta": "prompt-caching-2024-07-31,pdfs-2024-09-25",
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "Cookie": "session=secret",
        "Host": "droutey:8000",
        "X-Forwarded-For": "203.0.113.9",
        "OpenAI-Organization": "org-secret",
        "User-Agent": "claude-cli/2.0.1",
        "Accept-Encoding": "gzip, deflate, br",
        "x-stainless-retry-count": "1",
    }
    headers = adapter.upstream_headers(credential, client_headers)
    assert headers == {
        "x-api-key": credential,
        "anthropic-version": "2024-06-01",
        "anthropic-beta": "prompt-caching-2024-07-31,pdfs-2024-09-25",
        "content-type": "application/json; charset=utf-8",
        "accept": "application/json",
        "user-agent": f"droutey/{__version__}",
        "accept-encoding": "identity",
    }
    assert "drt_client_secret" not in json.dumps(headers)
    assert all(key == "x-api-key" or value != credential for key, value in headers.items())


def test_upstream_headers_apply_defaults_when_client_headers_are_absent(
    adapter: AnthropicAdapter,
) -> None:
    headers = adapter.upstream_headers("sk-ant-upstream", {})
    assert headers == {
        "x-api-key": "sk-ant-upstream",
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
        "user-agent": f"droutey/{__version__}",
        "accept-encoding": "identity",
    }


def test_upstream_headers_lookup_is_case_insensitive(adapter: AnthropicAdapter) -> None:
    headers = adapter.upstream_headers(
        "credential",
        {
            "ANTHROPIC-VERSION": "2025-01-01",
            "Anthropic-Beta": "beta-one",
            "CONTENT-TYPE": "application/json",
            "ACCEPT": "text/event-stream",
        },
    )
    assert headers["anthropic-version"] == "2025-01-01"
    assert headers["anthropic-beta"] == "beta-one"
    assert headers["content-type"] == "application/json"
    assert headers["accept"] == "text/event-stream"


@pytest.mark.parametrize(
    "raw",
    [
        b'{"model":"claude-sonnet-4-5","max_tokens":16,"messages":[{"role":"user","content":"hi"}]}',
        b'{"model": "claude-sonnet-4-5", "stream": true, "stream_options": {"include_usage": true}}',
        b'{\n  "model" : "claude-sonnet-4-5"\n}',
        b"",
    ],
)
def test_prepare_request_forwards_body_unchanged(adapter: AnthropicAdapter, raw: bytes) -> None:
    body = {"model": "claude-sonnet-4-5", "stream": True}
    prepared = adapter.prepare_request(MESSAGES, body, raw)
    assert prepared.content == raw
    assert prepared.client_wants_usage is False


def test_usage_from_non_stream_body_including_cache_fields(adapter: AnthropicAdapter) -> None:
    usage = adapter.usage_from_body(MESSAGES, fixture_bytes("non_stream.json"))
    assert usage == Usage(
        input_tokens=12,
        output_tokens=7,
        cache_read_tokens=56,
        cache_write_tokens=34,
        complete=True,
    )


def test_usage_from_body_missing_fields_are_none(adapter: AnthropicAdapter) -> None:
    usage = adapter.usage_from_body(MESSAGES, b'{"usage":{"input_tokens":5}}')
    assert usage == Usage(input_tokens=5, complete=True)


@pytest.mark.parametrize("body", [b"", b"not json", b"{", b"[]", b"null", b'"text"', b"123"])
def test_usage_from_body_malformed_returns_empty_usage(adapter: AnthropicAdapter, body: bytes) -> None:
    assert adapter.usage_from_body(MESSAGES, body) == Usage()


@pytest.mark.parametrize("raw_usage", [[], "bad", None, 5])
def test_usage_from_body_invalid_usage_shape_keeps_complete(
    adapter: AnthropicAdapter, raw_usage: object
) -> None:
    body = json.dumps({"type": "message", "usage": raw_usage}).encode()
    assert adapter.usage_from_body(MESSAGES, body) == Usage(complete=True)


def test_usage_from_body_ignores_non_integer_fields(adapter: AnthropicAdapter) -> None:
    body = json.dumps(
        {
            "usage": {
                "input_tokens": "12",
                "output_tokens": True,
                "cache_read_input_tokens": 1.5,
                "cache_creation_input_tokens": None,
            }
        }
    ).encode()
    assert adapter.usage_from_body(MESSAGES, body) == Usage(complete=True)


def test_usage_from_body_ignores_non_billable_endpoint(adapter: AnthropicAdapter) -> None:
    body = fixture_bytes("count_tokens.json")
    assert adapter.usage_from_body(COUNT_TOKENS, body) == Usage()


def test_stream_observer_captures_usage_and_forwards_every_event(
    adapter: AnthropicAdapter,
) -> None:
    stream = fixture_bytes("stream.txt")
    observer = adapter.stream_observer(MESSAGES, PreparedRequest(content=stream, client_wants_usage=False))
    events = parse_events(stream)
    assert [event.event for event in events].count("ping") == 1
    for event in events:
        assert observer.on_event(event) == event.raw
    assert observer.finished() is True
    assert observer.usage() == Usage(
        input_tokens=10,
        output_tokens=15,
        cache_read_tokens=20,
        cache_write_tokens=5,
        complete=True,
    )


def test_stream_observer_message_delta_overrides_every_usage_field(
    adapter: AnthropicAdapter,
) -> None:
    stream = (
        b"event: message_start\n"
        b'data: {"type":"message_start","message":{"usage":{"input_tokens":10,"output_tokens":1,'
        b'"cache_read_input_tokens":20,"cache_creation_input_tokens":5}}}\n\n'
        b"event: message_delta\n"
        b'data: {"type":"message_delta","usage":{"input_tokens":11,"output_tokens":42,'
        b'"cache_read_input_tokens":21,"cache_creation_input_tokens":6}}\n\n'
        b"event: message_stop\n"
        b'data: {"type":"message_stop"}\n\n'
    )
    observer = adapter.stream_observer(MESSAGES, PreparedRequest(content=stream, client_wants_usage=False))
    for event in parse_events(stream):
        assert observer.on_event(event) == event.raw
    assert observer.finished() is True
    assert observer.usage() == Usage(
        input_tokens=11,
        output_tokens=42,
        cache_read_tokens=21,
        cache_write_tokens=6,
        complete=True,
    )


def test_stream_observer_missing_message_stop_retains_tokens_but_incomplete(
    adapter: AnthropicAdapter,
) -> None:
    stream = fixture_bytes("stream_no_stop.txt")
    observer = adapter.stream_observer(MESSAGES, PreparedRequest(content=stream, client_wants_usage=False))
    for event in parse_events(stream):
        assert observer.on_event(event) == event.raw
    assert observer.finished() is False
    assert observer.usage() == Usage(
        input_tokens=10,
        output_tokens=15,
        cache_read_tokens=20,
        cache_write_tokens=5,
        complete=False,
    )


def test_stream_observer_forwards_ping_and_comments_unchanged(
    adapter: AnthropicAdapter,
) -> None:
    stream = (
        b": keepalive\n\n"
        b'event: ping\ndata: {"type":"ping"}\n\n'
        b"event: content_block_delta\n"
        b'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"hi"}}\n\n'
    )
    observer = adapter.stream_observer(MESSAGES, PreparedRequest(content=stream, client_wants_usage=False))
    for event in parse_events(stream):
        assert observer.on_event(event) == event.raw
    assert observer.finished() is False
    assert observer.usage() == Usage()


def test_stream_observer_tolerates_malformed_events(adapter: AnthropicAdapter) -> None:
    events = [
        SSEEvent(raw=b"data: not json\n\n", event=None, data="not json"),
        SSEEvent(raw=b"data: []\n\n", event=None, data="[]"),
        SSEEvent(
            raw=b'data: {"type":"message_start","message":null}\n\n',
            event="message_start",
            data='{"type":"message_start","message":null}',
        ),
        SSEEvent(
            raw=b'data: {"type":"message_start","message":{"usage":"bad"}}\n\n',
            event="message_start",
            data='{"type":"message_start","message":{"usage":"bad"}}',
        ),
        SSEEvent(
            raw=b'data: {"type":"message_delta","usage":[1]}\n\n',
            event="message_delta",
            data='{"type":"message_delta","usage":[1]}',
        ),
    ]
    observer: AnthropicStreamObserver = adapter.stream_observer(
        MESSAGES, PreparedRequest(content=b"", client_wants_usage=False)
    )
    for event in events:
        assert observer.on_event(event) == event.raw
    assert observer.finished() is False
    assert observer.usage() == Usage()


def test_stream_observer_recognizes_message_stop_from_event_field(
    adapter: AnthropicAdapter,
) -> None:
    observer = adapter.stream_observer(MESSAGES, PreparedRequest(content=b"", client_wants_usage=False))
    event = SSEEvent(raw=b"event: message_stop\n\n", event="message_stop", data="")
    assert observer.on_event(event) == event.raw
    assert observer.finished() is True
    assert observer.usage() == Usage(complete=True)


def test_filter_model_list_keeps_allowed_models_and_other_fields(
    adapter: AnthropicAdapter,
) -> None:
    body = fixture_bytes("models.json")
    filtered = adapter.filter_model_list(body, lambda model_id: model_id == "claude-sonnet-4-5")
    parsed = json.loads(filtered)
    original = json.loads(body)
    assert [entry["id"] for entry in parsed["data"]] == ["claude-sonnet-4-5"]
    assert parsed["data"][0] == original["data"][0]
    assert parsed["has_more"] is False
    assert parsed["first_id"] == "claude-sonnet-4-5"
    assert parsed["last_id"] == "claude-haiku-4-5"


def test_filter_model_list_returns_input_when_everything_is_allowed(
    adapter: AnthropicAdapter,
) -> None:
    body = fixture_bytes("models.json")
    filtered = adapter.filter_model_list(body, lambda _: True)
    assert filtered is body


def test_filter_model_list_removes_all_models_when_none_are_allowed(
    adapter: AnthropicAdapter,
) -> None:
    body = fixture_bytes("models.json")
    filtered = adapter.filter_model_list(body, lambda _: False)
    parsed = json.loads(filtered)
    assert parsed["data"] == []
    assert parsed["has_more"] is False
    assert parsed["first_id"] == "claude-sonnet-4-5"
    assert parsed["last_id"] == "claude-haiku-4-5"


def test_filter_model_list_removes_entries_without_string_ids(
    adapter: AnthropicAdapter,
) -> None:
    body = json.dumps(
        {
            "data": [
                {"id": "keep"},
                {"type": "model"},
                {"id": 123},
                "not-a-dict",
                {"id": "drop"},
            ],
            "has_more": True,
        }
    ).encode()
    filtered = adapter.filter_model_list(body, lambda model_id: model_id == "keep")
    assert json.loads(filtered) == {"data": [{"id": "keep"}], "has_more": True}


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"not json",
        b"[]",
        b"null",
        b'{"data": {}}',
        b'{"data": "x"}',
        b'{"other": []}',
    ],
)
def test_filter_model_list_returns_input_on_unusable_bodies(adapter: AnthropicAdapter, body: bytes) -> None:
    assert adapter.filter_model_list(body, lambda _: False) is body


EXPECTED_ANTHROPIC_ERROR_TYPES = {
    ErrorCode.MISSING_API_KEY: "authentication_error",
    ErrorCode.INVALID_API_KEY: "authentication_error",
    ErrorCode.KEY_REVOKED: "authentication_error",
    ErrorCode.KEY_EXPIRED: "authentication_error",
    ErrorCode.ROUTER_SUSPENDED: "permission_error",
    ErrorCode.PROVIDER_DISABLED: "permission_error",
    ErrorCode.KEY_DISABLED: "permission_error",
    ErrorCode.MODEL_NOT_ALLOWED: "permission_error",
    ErrorCode.BUDGET_EXCEEDED: "permission_error",
    ErrorCode.PRICE_UNKNOWN: "permission_error",
    ErrorCode.RATE_LIMITED: "rate_limit_error",
    ErrorCode.CONCURRENCY_LIMITED: "rate_limit_error",
    ErrorCode.INVALID_REQUEST: "invalid_request_error",
    ErrorCode.NOT_FOUND: "not_found_error",
    ErrorCode.METHOD_NOT_ALLOWED: "invalid_request_error",
    ErrorCode.REQUEST_TOO_LARGE: "request_too_large",
    ErrorCode.UPSTREAM_UNREACHABLE: "api_error",
    ErrorCode.UPSTREAM_TIMEOUT: "api_error",
    ErrorCode.DEADLINE_EXCEEDED: "api_error",
    ErrorCode.STREAM_INTERRUPTED: "api_error",
    ErrorCode.SERVICE_UNAVAILABLE: "api_error",
    ErrorCode.INTERNAL_ERROR: "api_error",
    ErrorCode.UNAUTHORIZED: "authentication_error",
    ErrorCode.INVALID_CREDENTIALS: "authentication_error",
    ErrorCode.TOO_MANY_LOGIN_ATTEMPTS: "rate_limit_error",
    ErrorCode.FORBIDDEN_ORIGIN: "permission_error",
    ErrorCode.CONFLICT: "invalid_request_error",
    ErrorCode.UNSUPPORTED_MEDIA_TYPE: "invalid_request_error",
    ErrorCode.VALIDATION_ERROR: "invalid_request_error",
}


def test_expected_error_types_cover_every_code() -> None:
    assert set(EXPECTED_ANTHROPIC_ERROR_TYPES) == set(ErrorCode)


@pytest.mark.parametrize("code", list(ErrorCode))
def test_error_body_uses_native_shape_for_every_code(adapter: AnthropicAdapter, code: ErrorCode) -> None:
    assert adapter.error_body(code, "Request failed.") == {
        "type": "error",
        "error": {
            "type": EXPECTED_ANTHROPIC_ERROR_TYPES[code],
            "message": f"Request failed. (droutey: {code.value})",
        },
    }


def test_error_body_matches_api_example(adapter: AnthropicAdapter) -> None:
    assert adapter.error_body(ErrorCode.KEY_DISABLED, "This key is disabled.") == {
        "type": "error",
        "error": {
            "type": "permission_error",
            "message": "This key is disabled. (droutey: key_disabled)",
        },
    }


def test_stream_error_event_is_native_anthropic_sse_error(adapter: AnthropicAdapter) -> None:
    event = adapter.stream_error_event(ErrorCode.ROUTER_SUSPENDED, "The proxy is suspended.")
    assert event == (
        b"event: error\n"
        b'data: {"type":"error","error":{"type":"permission_error",'
        b'"message":"The proxy is suspended. (droutey: router_suspended)"}}\n\n'
    )


@pytest.mark.parametrize("code", list(ErrorCode))
def test_stream_error_event_serializes_the_error_body(adapter: AnthropicAdapter, code: ErrorCode) -> None:
    event = adapter.stream_error_event(code, "Request failed.")
    prefix = b"event: error\ndata: "
    assert event.startswith(prefix)
    assert event.endswith(b"\n\n")
    assert json.loads(event[len(prefix) : -2]) == adapter.error_body(code, "Request failed.")


def test_error_messages_are_serialized_as_utf8(adapter: AnthropicAdapter) -> None:
    event = adapter.stream_error_event(ErrorCode.INVALID_REQUEST, "Café ☕")
    assert "Café ☕".encode() in event


def test_anthropic_adapter_is_registered() -> None:
    registered = get_adapter("anthropic")
    assert isinstance(registered, AnthropicAdapter)
    assert registered.kind == "anthropic"
