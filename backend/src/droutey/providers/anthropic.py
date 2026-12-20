"""Anthropic adapter (docs/ARCHITECTURE.md §6.2-§6.4).

Pure protocol handling: no I/O and no logging of payloads.
"""

import json
from collections.abc import Callable, Mapping
from typing import Any, Final

from droutey import __version__
from droutey.errors import ErrorCode
from droutey.providers.base import (
    EndpointSpec,
    PreparedRequest,
    ProviderKind,
    SSEEvent,
    Usage,
)

MESSAGES: Final[EndpointSpec] = EndpointSpec(
    name="anthropic.messages",
    method="POST",
    path="/v1/messages",
    upstream_path="/v1/messages",
    requires_model=True,
    billable=True,
    streamable=True,
    is_model_list=False,
)
COUNT_TOKENS: Final[EndpointSpec] = EndpointSpec(
    name="anthropic.count_tokens",
    method="POST",
    path="/v1/messages/count_tokens",
    upstream_path="/v1/messages/count_tokens",
    requires_model=True,
    billable=False,
    streamable=False,
    is_model_list=False,
)
MODELS: Final[EndpointSpec] = EndpointSpec(
    name="anthropic.models",
    method="GET",
    path="/v1/models",
    upstream_path="/v1/models",
    requires_model=False,
    billable=False,
    streamable=False,
    is_model_list=True,
)

_ENDPOINTS: Final[tuple[EndpointSpec, ...]] = (MESSAGES, COUNT_TOKENS, MODELS)
_DEFAULT_ANTHROPIC_VERSION: Final[str] = "2023-06-01"

_ANTHROPIC_ERROR_TYPES: Final[Mapping[ErrorCode, str]] = {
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


def _header_value(headers: Mapping[str, str], name: str) -> str | None:
    lowered = name.lower()
    for key, value in headers.items():
        if key.lower() == lowered:
            return value
    return None


def _parse_json_object(payload: str | bytes) -> dict[str, Any] | None:
    try:
        parsed = json.loads(payload)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _apply_usage(target: Usage, raw: Mapping[str, Any]) -> None:
    if "input_tokens" in raw:
        target.input_tokens = _int_or_none(raw["input_tokens"])
    if "output_tokens" in raw:
        target.output_tokens = _int_or_none(raw["output_tokens"])
    if "cache_read_input_tokens" in raw:
        target.cache_read_tokens = _int_or_none(raw["cache_read_input_tokens"])
    if "cache_creation_input_tokens" in raw:
        target.cache_write_tokens = _int_or_none(raw["cache_creation_input_tokens"])


def _dump_json_bytes(value: Any) -> bytes:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


class AnthropicStreamObserver:
    """Capture Anthropic stream usage without altering the forwarded event stream."""

    def __init__(self) -> None:
        self._usage = Usage()
        self._finished = False

    def on_event(self, event: SSEEvent) -> bytes | None:
        payload = _parse_json_object(event.data) if event.data else None
        event_type: str | None = None
        if payload is not None:
            raw_type = payload.get("type")
            if isinstance(raw_type, str):
                event_type = raw_type
        if event_type is None:
            event_type = event.event

        if event_type == "message_start" and payload is not None:
            message = payload.get("message")
            if isinstance(message, dict):
                raw_usage = message.get("usage")
                if isinstance(raw_usage, dict):
                    _apply_usage(self._usage, raw_usage)
        elif event_type == "message_delta" and payload is not None:
            raw_usage = payload.get("usage")
            if isinstance(raw_usage, dict):
                _apply_usage(self._usage, raw_usage)
        elif event_type == "message_stop":
            self._finished = True
            self._usage.complete = True
        return event.raw

    def usage(self) -> Usage:
        return Usage(
            input_tokens=self._usage.input_tokens,
            output_tokens=self._usage.output_tokens,
            cache_read_tokens=self._usage.cache_read_tokens,
            cache_write_tokens=self._usage.cache_write_tokens,
            complete=self._usage.complete,
        )

    def finished(self) -> bool:
        return self._finished


class AnthropicAdapter:
    kind: ProviderKind = "anthropic"
    endpoints: tuple[EndpointSpec, ...] = _ENDPOINTS
    test_endpoint: EndpointSpec = MODELS

    def resolve_endpoint(self, method: str, path: str) -> EndpointSpec | None:
        normalized_method = method.upper()
        for endpoint in self.endpoints:
            if endpoint.method == normalized_method and endpoint.path == path:
                return endpoint
        return None

    def path_exists(self, path: str) -> bool:
        return any(endpoint.path == path for endpoint in self.endpoints)

    def upstream_url(self, base_url: str, endpoint: EndpointSpec, query_string: str) -> str:
        url = f"{base_url.rstrip('/')}{endpoint.upstream_path}"
        if query_string:
            separator = "" if query_string.startswith("?") else "?"
            url = f"{url}{separator}{query_string}"
        return url

    def upstream_headers(self, credential: str, client_headers: Mapping[str, str]) -> dict[str, str]:
        version = _header_value(client_headers, "anthropic-version")
        content_type = _header_value(client_headers, "content-type")
        headers: dict[str, str] = {
            "x-api-key": credential,
            "anthropic-version": version if version is not None else _DEFAULT_ANTHROPIC_VERSION,
            "content-type": content_type if content_type is not None else "application/json",
            "user-agent": f"droutey/{__version__}",
            "accept-encoding": "identity",
        }
        beta = _header_value(client_headers, "anthropic-beta")
        if beta is not None:
            headers["anthropic-beta"] = beta
        accept = _header_value(client_headers, "accept")
        if accept is not None:
            headers["accept"] = accept
        return headers

    def prepare_request(
        self, endpoint: EndpointSpec, body: dict[str, Any] | None, raw: bytes
    ) -> PreparedRequest:
        return PreparedRequest(content=raw, client_wants_usage=False)

    def usage_from_body(self, endpoint: EndpointSpec, body: bytes) -> Usage:
        usage = Usage()
        if not endpoint.billable:
            return usage
        parsed = _parse_json_object(body)
        if parsed is None:
            return usage
        usage.complete = True
        raw_usage = parsed.get("usage")
        if isinstance(raw_usage, dict):
            _apply_usage(usage, raw_usage)
        return usage

    def stream_observer(self, endpoint: EndpointSpec, prepared: PreparedRequest) -> AnthropicStreamObserver:
        return AnthropicStreamObserver()

    def filter_model_list(self, body: bytes, is_allowed: Callable[[str], bool]) -> bytes:
        parsed = _parse_json_object(body)
        if parsed is None:
            return body
        data = parsed.get("data")
        if not isinstance(data, list):
            return body
        kept: list[Any] = []
        changed = False
        for entry in data:
            entry_id = entry.get("id") if isinstance(entry, dict) else None
            if isinstance(entry_id, str) and is_allowed(entry_id):
                kept.append(entry)
            else:
                changed = True
        if not changed:
            return body
        parsed["data"] = kept
        return _dump_json_bytes(parsed)

    def error_body(self, code: ErrorCode, message: str) -> dict[str, Any]:
        return {
            "type": "error",
            "error": {
                "type": _ANTHROPIC_ERROR_TYPES.get(code, "api_error"),
                "message": f"{message} (droutey: {code.value})",
            },
        }

    def stream_error_event(self, code: ErrorCode, message: str) -> bytes:
        return b"event: error\ndata: " + _dump_json_bytes(self.error_body(code, message)) + b"\n\n"
