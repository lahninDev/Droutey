import fnmatch
import json
from collections.abc import Callable
from pathlib import Path

import pytest

from droutey import __version__
from droutey.errors import ErrorCode
from droutey.providers.base import PreparedRequest, SSEEvent, StreamObserver, Usage
from droutey.providers.openai import CHAT_COMPLETIONS, MODELS, OpenAIAdapter
from droutey.providers.registry import get_adapter
from droutey.providers.sse import SSEParser

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "openai"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def adapter() -> OpenAIAdapter:
    instance = get_adapter("openai")
    assert isinstance(instance, OpenAIAdapter)
    return instance


def parse_stream(stream: bytes) -> list[SSEEvent]:
    parser = SSEParser()
    events = parser.feed(stream)
    assert parser.flush() == b""
    return events


def make_observer(*, client_wants_usage: bool) -> StreamObserver:
    prepared = PreparedRequest(content=b"", client_wants_usage=client_wants_usage)
    return adapter().stream_observer(CHAT_COMPLETIONS, prepared)


def observe(stream: bytes, *, client_wants_usage: bool) -> tuple[list[bytes], Usage, bool]:
    observer = make_observer(client_wants_usage=client_wants_usage)
    forwarded: list[bytes] = []
    for event in parse_stream(stream):
        chunk = observer.on_event(event)
        if chunk is not None:
            forwarded.append(chunk)
    return forwarded, observer.usage(), observer.finished()


def allows(*patterns: str) -> Callable[[str], bool]:
    return lambda model: any(fnmatch.fnmatchcase(model, pattern) for pattern in patterns)


def test_registry_returns_openai_adapter() -> None:
    instance = get_adapter("openai")
    assert isinstance(instance, OpenAIAdapter)
    assert instance.kind == "openai"


def test_endpoint_table() -> None:
    endpoints = adapter().endpoints
    assert [
        (
            endpoint.name,
            endpoint.method,
            endpoint.path,
            endpoint.upstream_path,
            endpoint.requires_model,
            endpoint.billable,
            endpoint.streamable,
            endpoint.is_model_list,
        )
        for endpoint in endpoints
    ] == [
        (
            "openai.chat_completions",
            "POST",
            "/v1/chat/completions",
            "/chat/completions",
            True,
            True,
            True,
            False,
        ),
        ("openai.models", "GET", "/v1/models", "/models", False, False, False, True),
    ]
    assert adapter().test_endpoint == MODELS


def test_resolve_endpoint_and_path_exists() -> None:
    instance = adapter()
    assert instance.resolve_endpoint("POST", "/v1/chat/completions") == CHAT_COMPLETIONS
    assert instance.resolve_endpoint("GET", "/v1/models") == MODELS
    assert instance.resolve_endpoint("GET", "/v1/chat/completions") is None
    assert instance.resolve_endpoint("POST", "/v1/models") is None
    assert instance.resolve_endpoint("POST", "/v1/responses") is None
    assert instance.path_exists("/v1/chat/completions") is True
    assert instance.path_exists("/v1/models") is True
    assert instance.path_exists("/v1/messages") is False


@pytest.mark.parametrize("base_url", ["https://api.openai.com/v1", "https://api.openai.com/v1/"])
def test_upstream_url_joins_with_and_without_trailing_slash(base_url: str) -> None:
    assert (
        adapter().upstream_url(base_url, CHAT_COMPLETIONS, "") == "https://api.openai.com/v1/chat/completions"
    )


@pytest.mark.parametrize("query_string", ["after=model_1&limit=10", "?after=model_1&limit=10"])
def test_upstream_url_forwards_query_string(query_string: str) -> None:
    assert (
        adapter().upstream_url("https://api.openai.com/v1/", MODELS, query_string)
        == "https://api.openai.com/v1/models?after=model_1&limit=10"
    )


def test_upstream_headers_use_credential_only_in_authorization() -> None:
    client_headers = {
        "authorization": "Bearer drt_local_key",
        "x-api-key": "drt_local_key",
        "Cookie": "session=secret",
        "Host": "droutey.internal",
        "X-Forwarded-For": "10.0.0.1",
        "OpenAI-Organization": "org-secret",
        "Accept": "text/event-stream",
        "Content-Type": "text/plain",
        "User-Agent": "client-agent/1.0",
        "Accept-Encoding": "gzip",
    }
    headers = adapter().upstream_headers("sk-upstream-credential", client_headers)

    assert headers["Authorization"] == "Bearer sk-upstream-credential"
    assert headers["Content-Type"] == "application/json"
    assert headers["Accept"] == "text/event-stream"
    assert headers["User-Agent"] == f"droutey/{__version__}"
    assert headers["Accept-Encoding"] == "identity"
    assert all(
        "sk-upstream-credential" not in value
        for name, value in headers.items()
        if name.lower() != "authorization"
    )
    assert all("drt_local_key" not in value for value in headers.values())
    assert all("org-secret" not in value for value in headers.values())
    lowered = {name.lower() for name in headers}
    for forbidden in ("x-api-key", "cookie", "host", "x-forwarded-for", "openai-organization"):
        assert forbidden not in lowered


def test_upstream_headers_reads_accept_case_insensitively_and_optionally() -> None:
    assert adapter().upstream_headers("secret", {"ACCEPT": "application/json"})["Accept"] == (
        "application/json"
    )
    assert "Accept" not in adapter().upstream_headers("secret", {})


def test_prepare_request_injects_include_usage_when_streaming() -> None:
    body = {"model": "gpt-4o-mini", "messages": [], "stream": True}
    prepared = adapter().prepare_request(CHAT_COMPLETIONS, body, json.dumps(body).encode())

    assert prepared.client_wants_usage is False
    decoded = json.loads(prepared.content)
    assert decoded["model"] == "gpt-4o-mini"
    assert decoded["messages"] == []
    assert decoded["stream"] is True
    assert decoded["stream_options"] == {"include_usage": True}


def test_prepare_request_keeps_existing_stream_options_without_mutating_the_body() -> None:
    body = {"model": "m", "stream": True, "stream_options": {"foo": 1}}
    prepared = adapter().prepare_request(CHAT_COMPLETIONS, body, b"raw")

    assert json.loads(prepared.content)["stream_options"] == {"foo": 1, "include_usage": True}
    assert body["stream_options"] == {"foo": 1}


def test_prepare_request_returns_raw_when_client_already_asked_for_usage() -> None:
    body = {"model": "m", "stream": True, "stream_options": {"include_usage": True}}
    prepared = adapter().prepare_request(CHAT_COMPLETIONS, body, b"raw")

    assert prepared.content == b"raw"
    assert prepared.client_wants_usage is True


@pytest.mark.parametrize(
    ("body", "raw"),
    [
        ({"model": "m", "stream": False}, b'{"model": "m", "stream": false}'),
        ({"model": "m"}, b'{"model":"m"}'),
        (None, b"raw"),
        ({"model": "m", "stream": True, "stream_options": {"include_usage": True}}, b"already set"),
    ],
)
def test_prepare_request_returns_raw_when_no_change_is_needed(
    body: dict[str, object] | None, raw: bytes
) -> None:
    prepared = adapter().prepare_request(CHAT_COMPLETIONS, body, raw)
    assert prepared.content == raw


@pytest.mark.parametrize("stream", [False, None, 0, 1, "true", []])
def test_prepare_request_injects_only_when_stream_is_json_true(stream: object) -> None:
    body = {"model": "m", "stream": stream}
    prepared = adapter().prepare_request(CHAT_COMPLETIONS, body, b"raw")

    assert prepared.content == b"raw"
    assert prepared.client_wants_usage is False


@pytest.mark.parametrize("include_usage", [False, None, 1, "true", {}, []])
def test_prepare_request_treats_non_true_include_usage_as_not_requested(include_usage: object) -> None:
    body = {"model": "m", "stream": True, "stream_options": {"include_usage": include_usage}}
    prepared = adapter().prepare_request(CHAT_COMPLETIONS, body, b"raw")

    assert prepared.client_wants_usage is False
    assert json.loads(prepared.content)["stream_options"]["include_usage"] is True


@pytest.mark.parametrize("stream_options", [None, [], "x", 5])
def test_prepare_request_replaces_malformed_stream_options(stream_options: object) -> None:
    body = {"model": "m", "stream": True, "stream_options": stream_options}
    prepared = adapter().prepare_request(CHAT_COMPLETIONS, body, b"raw")

    assert json.loads(prepared.content)["stream_options"] == {"include_usage": True}


def test_prepare_request_reserializes_compactly_without_ascii_escapes() -> None:
    body = {"model": "gpt-4o-mini", "stream": True, "messages": [{"role": "user", "content": "café"}]}
    prepared = adapter().prepare_request(CHAT_COMPLETIONS, body, b"raw")

    assert b"caf\xc3\xa9" in prepared.content
    assert b", " not in prepared.content
    assert b": " not in prepared.content


def test_prepare_request_ignores_non_streamable_endpoint() -> None:
    prepared = adapter().prepare_request(MODELS, {"stream": True}, b"raw")

    assert prepared.content == b"raw"
    assert prepared.client_wants_usage is False


def test_usage_from_body_normalizes_cached_tokens() -> None:
    usage = adapter().usage_from_body(CHAT_COMPLETIONS, fixture("non_stream.json"))

    assert usage == Usage(
        input_tokens=8,
        output_tokens=9,
        cache_read_tokens=4,
        cache_write_tokens=0,
        complete=True,
    )


def test_usage_from_body_prompt_without_details() -> None:
    body = b'{"usage": {"prompt_tokens": 10, "completion_tokens": 3}}'
    usage = adapter().usage_from_body(CHAT_COMPLETIONS, body)

    assert usage == Usage(
        input_tokens=10,
        output_tokens=3,
        cache_read_tokens=0,
        cache_write_tokens=0,
        complete=True,
    )


def test_usage_from_body_cached_tokens_null() -> None:
    body = (
        b'{"usage": {"prompt_tokens": 10, "completion_tokens": 1,'
        b' "prompt_tokens_details": {"cached_tokens": null}}}'
    )
    usage = adapter().usage_from_body(CHAT_COMPLETIONS, body)

    assert usage == Usage(
        input_tokens=10,
        output_tokens=1,
        cache_read_tokens=0,
        cache_write_tokens=0,
        complete=True,
    )


def test_usage_from_body_empty_usage_object_is_complete() -> None:
    usage = adapter().usage_from_body(CHAT_COMPLETIONS, b'{"usage": {}}')

    assert usage == Usage(cache_write_tokens=0, complete=True)


def test_usage_from_body_ignores_non_integer_token_counts() -> None:
    body = b'{"usage": {"prompt_tokens": true, "completion_tokens": "9"}}'
    usage = adapter().usage_from_body(CHAT_COMPLETIONS, body)

    assert usage == Usage(cache_write_tokens=0, complete=True)


def test_usage_from_body_ignores_upstream_error_body() -> None:
    assert adapter().usage_from_body(CHAT_COMPLETIONS, fixture("error.json")) == Usage()


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"{",
        b"[]",
        b"null",
        b'"text"',
        b'{"usage": null}',
        b'{"usage": []}',
        bytes(range(256)),
    ],
)
def test_usage_from_body_never_raises(body: bytes) -> None:
    assert adapter().usage_from_body(CHAT_COMPLETIONS, body) == Usage()


def test_stream_drops_usage_only_chunk_when_client_did_not_ask() -> None:
    stream = fixture("stream_with_usage.txt")
    events = parse_stream(stream)
    usage_only = [
        event for event in events if event.data != "[DONE]" and json.loads(event.data)["choices"] == []
    ]
    assert len(usage_only) == 1

    forwarded, usage, finished = observe(stream, client_wants_usage=False)

    assert forwarded == [event.raw for event in events if event is not usage_only[0]]
    assert usage_only[0].raw not in forwarded
    assert finished is True
    assert usage == Usage(
        input_tokens=8,
        output_tokens=9,
        cache_read_tokens=4,
        cache_write_tokens=0,
        complete=True,
    )


def test_stream_keeps_usage_only_chunk_when_client_asked() -> None:
    stream = fixture("stream_with_usage.txt")
    events = parse_stream(stream)

    forwarded, usage, finished = observe(stream, client_wants_usage=True)

    assert forwarded == [event.raw for event in events]
    assert finished is True
    assert usage.complete is True


def test_stream_without_usage_completes_without_tokens() -> None:
    forwarded, usage, finished = observe(fixture("stream_without_usage.txt"), client_wants_usage=False)

    assert forwarded[-1] == b"data: [DONE]\n\n"
    assert finished is True
    assert usage == Usage()


def test_stream_usage_on_last_content_chunk_is_captured_and_forwarded() -> None:
    stream = fixture("stream_usage_on_last_content_chunk.txt")
    events = parse_stream(stream)
    last_content = next(event for event in reversed(events) if event.data != "[DONE]")
    payload = json.loads(last_content.data)
    assert payload["choices"] != []
    assert payload["usage"] is not None

    forwarded, usage, finished = observe(stream, client_wants_usage=False)

    assert forwarded == [event.raw for event in events]
    assert finished is True
    assert usage == Usage(
        input_tokens=17,
        output_tokens=15,
        cache_read_tokens=8,
        cache_write_tokens=0,
        complete=True,
    )


def test_done_sets_finished() -> None:
    observer = make_observer(client_wants_usage=False)
    content = SSEEvent(
        raw=b'data: {"choices": [{"index": 0}]}\n\n',
        event=None,
        data='{"choices": [{"index": 0}]}',
    )
    done = SSEEvent(raw=b"data: [DONE]\n\n", event=None, data="[DONE]")

    assert observer.finished() is False
    assert observer.on_event(content) == content.raw
    assert observer.finished() is False
    assert observer.on_event(done) == done.raw
    assert observer.finished() is True


@pytest.mark.parametrize("data", ["", "not json", "{", "[]", '"text"', "[DONE] trailing"])
def test_observer_forwards_unparseable_events(data: str) -> None:
    observer = make_observer(client_wants_usage=False)
    event = SSEEvent(raw=f"data: {data}\n\n".encode(), event=None, data=data)

    assert observer.on_event(event) == event.raw


@pytest.mark.parametrize(
    ("data", "dropped"),
    [
        ('{"choices": [], "usage": {"prompt_tokens": 1}}', True),
        ('{"choices": [], "usage": {}}', True),
        ('{"choices": [], "usage": null}', False),
        ('{"choices": []}', False),
        ('{"choices": [{"index": 0}], "usage": {"prompt_tokens": 1}}', False),
        ('{"usage": {"prompt_tokens": 1}}', False),
    ],
)
def test_observer_drops_only_usage_only_chunks(data: str, dropped: bool) -> None:
    observer = make_observer(client_wants_usage=False)
    event = SSEEvent(raw=f"data: {data}\n\n".encode(), event=None, data=data)

    assert (observer.on_event(event) is None) is dropped


def test_observer_keeps_usage_only_chunk_when_client_wants_usage() -> None:
    observer = make_observer(client_wants_usage=True)
    event = SSEEvent(
        raw=b'data: {"choices": [], "usage": {}}\n\n',
        event=None,
        data='{"choices": [], "usage": {}}',
    )

    assert observer.on_event(event) == event.raw


def test_observer_last_usage_wins() -> None:
    observer = make_observer(client_wants_usage=False)
    first = SSEEvent(
        raw=b"first",
        event=None,
        data='{"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 1}}',
    )
    second = SSEEvent(
        raw=b"second",
        event=None,
        data='{"choices": [], "usage": {"prompt_tokens": 7, "completion_tokens": 2}}',
    )

    observer.on_event(first)
    observer.on_event(second)

    assert observer.usage() == Usage(
        input_tokens=7,
        output_tokens=2,
        cache_read_tokens=0,
        cache_write_tokens=0,
        complete=True,
    )


def test_filter_model_list_matches_globs() -> None:
    filtered = adapter().filter_model_list(fixture("models.json"), allows("gpt-4o*"))
    parsed = json.loads(filtered)

    assert [entry["id"] for entry in parsed["data"]] == [
        "gpt-4o",
        "gpt-4o-mini",
        "gpt-4o-2024-08-06",
    ]
    assert parsed["object"] == "list"
    assert parsed["has_more"] is False
    assert parsed["first_id"] == "gpt-4o"
    assert parsed["last_id"] == "whisper-1"


def test_filter_model_list_is_case_sensitive_and_supports_exact_matches() -> None:
    body = fixture("models.json")

    assert json.loads(adapter().filter_model_list(body, allows("GPT-4O*")))["data"] == []
    exact = json.loads(adapter().filter_model_list(body, allows("whisper-1")))
    assert [entry["id"] for entry in exact["data"]] == ["whisper-1"]


def test_filter_model_list_returns_input_when_nothing_is_removed() -> None:
    body = fixture("models.json")

    assert adapter().filter_model_list(body, allows("*")) == body


def test_filter_model_list_can_remove_everything() -> None:
    filtered = adapter().filter_model_list(fixture("models.json"), allows("claude-*"))
    parsed = json.loads(filtered)

    assert parsed["data"] == []
    assert parsed["object"] == "list"


def test_filter_model_list_removes_entries_without_a_string_id() -> None:
    body = b'{"object":"list","data":[{"id":"a"},{"object":"model"},{"id":5},{"id":"b"}]}'
    filtered = adapter().filter_model_list(body, allows("*"))

    assert [entry["id"] for entry in json.loads(filtered)["data"]] == ["a", "b"]


def test_filter_model_list_passes_ids_to_the_predicate() -> None:
    seen: list[str] = []

    def is_allowed(model: str) -> bool:
        seen.append(model)
        return True

    adapter().filter_model_list(fixture("models.json"), is_allowed)

    assert seen == [
        "gpt-4o",
        "gpt-4o-mini",
        "gpt-4o-2024-08-06",
        "text-embedding-3-small",
        "whisper-1",
    ]


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"{",
        b"[]",
        b"null",
        b'"text"',
        b'{"data": null}',
        b'{"data": {}}',
        b'{"data": "x"}',
        bytes(range(256)),
    ],
)
def test_filter_model_list_returns_input_on_unparseable_or_unexpected_body(body: bytes) -> None:
    assert adapter().filter_model_list(body, allows("*")) == body


DOCUMENTED_ERROR_TYPES = {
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
    ErrorCode.NOT_FOUND: "invalid_request_error",
    ErrorCode.METHOD_NOT_ALLOWED: "invalid_request_error",
    ErrorCode.REQUEST_TOO_LARGE: "invalid_request_error",
    ErrorCode.UPSTREAM_UNREACHABLE: "server_error",
    ErrorCode.UPSTREAM_TIMEOUT: "server_error",
    ErrorCode.DEADLINE_EXCEEDED: "server_error",
    ErrorCode.STREAM_INTERRUPTED: "server_error",
    ErrorCode.SERVICE_UNAVAILABLE: "server_error",
    ErrorCode.INTERNAL_ERROR: "server_error",
}


def test_error_body_has_openai_shape_for_every_code() -> None:
    for code in ErrorCode:
        message = f"message for {code.value}"
        error = adapter().error_body(code, message)["error"]

        assert set(error) == {"message", "type", "param", "code"}
        assert error["message"] == message
        assert error["param"] is None
        assert error["code"] == code.value
        assert isinstance(error["type"], str)
        assert error["type"]


@pytest.mark.parametrize(
    ("code", "expected_type"),
    sorted(DOCUMENTED_ERROR_TYPES.items(), key=lambda item: item[0].value),
)
def test_error_body_maps_documented_types(code: ErrorCode, expected_type: str) -> None:
    assert adapter().error_body(code, "m")["error"]["type"] == expected_type


def test_stream_error_event_is_native_openai_sse() -> None:
    event = adapter().stream_error_event(ErrorCode.ROUTER_SUSPENDED, "Proxy is suspended.")

    assert event.startswith(b"data: ")
    assert event.endswith(b"\n\n")
    assert b"event:" not in event
    payload = json.loads(event[len(b"data: ") :])
    assert payload == adapter().error_body(ErrorCode.ROUTER_SUSPENDED, "Proxy is suspended.")


def test_stream_error_event_is_valid_for_every_code() -> None:
    for code in ErrorCode:
        event = adapter().stream_error_event(code, "m")

        assert event.startswith(b"data: ")
        assert event.endswith(b"\n\n")
        payload = json.loads(event[len(b"data: ") :])
        assert payload["error"]["code"] == code.value
