"""OpenAI-compatible provider adapter (docs/ARCHITECTURE.md §6.2 to §6.4).

Pure code only: no database, no network, no logging of payloads. Every parser tolerates malformed
input (returns an empty ``Usage()`` or the input unchanged) and never raises.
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
    StreamObserver,
    Usage,
)

CHAT_COMPLETIONS = EndpointSpec(
    name="openai.chat_completions",
    method="POST",
    path="/v1/chat/completions",
    upstream_path="/chat/completions",
    requires_model=True,
    billable=True,
    streamable=True,
    is_model_list=False,
)

MODELS = EndpointSpec(
    name="openai.models",
    method="GET",
    path="/v1/models",
    upstream_path="/models",
    requires_model=False,
    billable=False,
    streamable=False,
    is_model_list=True,
)

_DONE: Final[str] = "[DONE]"
_DEFAULT_ERROR_TYPE: Final[str] = "invalid_request_error"

# Mapping of Droutey codes to OpenAI error types (docs/API.md §2.4). Codes that never reach the
# proxy (admin codes) fall back to a generic client-error type; the function stays total.
_ERROR_TYPES: Final[Mapping[ErrorCode, str]] = {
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


def _client_header(headers: Mapping[str, str], name: str) -> str | None:
    lowered = name.lower()
    for key, value in headers.items():
        if key.lower() == lowered:
            return value
    return None


def _json_object(data: bytes | str) -> dict[str, Any] | None:
    try:
        parsed = json.loads(data)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _as_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _normalize_usage(usage: Mapping[str, Any]) -> Usage:
    """Normalize an OpenAI ``usage`` object (ARCHITECTURE §6.4)."""
    normalized = Usage(complete=True, cache_write_tokens=0)
    prompt_tokens = _as_int(usage.get("prompt_tokens"))
    details = usage.get("prompt_tokens_details")
    cached_tokens = _as_int(details.get("cached_tokens")) if isinstance(details, dict) else None
    if prompt_tokens is not None:
        normalized.input_tokens = prompt_tokens - (cached_tokens or 0)
        normalized.cache_read_tokens = cached_tokens or 0
    elif cached_tokens is not None:
        normalized.cache_read_tokens = cached_tokens
    normalized.output_tokens = _as_int(usage.get("completion_tokens"))
    return normalized


class _OpenAIStreamObserver:
    """Inspect OpenAI chat-completion SSE events; drop the injected usage-only chunk."""

    def __init__(self, *, client_wants_usage: bool) -> None:
        self._client_wants_usage = client_wants_usage
        self._usage = Usage()
        self._finished = False

    def on_event(self, event: SSEEvent) -> bytes | None:
        if event.data.strip() == _DONE:
            self._finished = True
            return event.raw
        parsed = _json_object(event.data)
        if parsed is None:
            return event.raw
        usage = parsed.get("usage")
        if isinstance(usage, dict):
            self._usage = _normalize_usage(usage)
        usage_only = usage is not None and parsed.get("choices") == []
        if usage_only and not self._client_wants_usage:
            return None
        return event.raw

    def usage(self) -> Usage:
        return self._usage

    def finished(self) -> bool:
        return self._finished


class OpenAIAdapter:
    kind: ProviderKind = "openai"
    endpoints: tuple[EndpointSpec, ...] = (CHAT_COMPLETIONS, MODELS)
    test_endpoint: EndpointSpec = MODELS

    def resolve_endpoint(self, method: str, path: str) -> EndpointSpec | None:
        wanted = method.upper()
        for endpoint in self.endpoints:
            if endpoint.method == wanted and endpoint.path == path:
                return endpoint
        return None

    def path_exists(self, path: str) -> bool:
        return any(endpoint.path == path for endpoint in self.endpoints)

    def upstream_url(self, base_url: str, endpoint: EndpointSpec, query_string: str) -> str:
        url = base_url.rstrip("/") + endpoint.upstream_path
        if query_string:
            separator = "" if query_string.startswith("?") else "?"
            url = f"{url}{separator}{query_string}"
        return url

    def upstream_headers(self, credential: str, client_headers: Mapping[str, str]) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {credential}",
            "Content-Type": "application/json",
            "User-Agent": f"droutey/{__version__}",
            "Accept-Encoding": "identity",
        }
        accept = _client_header(client_headers, "accept")
        if accept is not None:
            headers["Accept"] = accept
        return headers

    def prepare_request(
        self, endpoint: EndpointSpec, body: dict[str, Any] | None, raw: bytes
    ) -> PreparedRequest:
        if not endpoint.streamable or not isinstance(body, dict) or body.get("stream") is not True:
            return PreparedRequest(content=raw, client_wants_usage=False)
        stream_options = body.get("stream_options")
        if isinstance(stream_options, dict) and stream_options.get("include_usage") is True:
            return PreparedRequest(content=raw, client_wants_usage=True)
        updated = dict(body)
        if isinstance(stream_options, dict):
            updated["stream_options"] = {**stream_options, "include_usage": True}
        else:
            updated["stream_options"] = {"include_usage": True}
        content = json.dumps(updated, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        return PreparedRequest(content=content, client_wants_usage=False)

    def usage_from_body(self, endpoint: EndpointSpec, body: bytes) -> Usage:
        parsed = _json_object(body)
        if parsed is None:
            return Usage()
        usage = parsed.get("usage")
        if not isinstance(usage, dict):
            return Usage()
        return _normalize_usage(usage)

    def stream_observer(self, endpoint: EndpointSpec, prepared: PreparedRequest) -> StreamObserver:
        return _OpenAIStreamObserver(client_wants_usage=prepared.client_wants_usage)

    def filter_model_list(self, body: bytes, is_allowed: Callable[[str], bool]) -> bytes:
        parsed = _json_object(body)
        if parsed is None:
            return body
        data = parsed.get("data")
        if not isinstance(data, list):
            return body
        kept = [
            entry
            for entry in data
            if isinstance(entry, dict) and isinstance(entry.get("id"), str) and is_allowed(entry["id"])
        ]
        if len(kept) == len(data):
            return body
        updated = dict(parsed)
        updated["data"] = kept
        return json.dumps(updated, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    def error_body(self, code: ErrorCode, message: str) -> dict[str, Any]:
        return {
            "error": {
                "message": message,
                "type": _ERROR_TYPES.get(code, _DEFAULT_ERROR_TYPE),
                "param": None,
                "code": code.value,
            }
        }

    def stream_error_event(self, code: ErrorCode, message: str) -> bytes:
        payload = json.dumps(self.error_body(code, message), separators=(",", ":"), ensure_ascii=False)
        return f"data: {payload}\n\n".encode()
