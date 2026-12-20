"""Provider adapter contract (docs/ARCHITECTURE.md §6.1 and §6.5).

Adapters are pure: no database, no network, no logging of payloads. Provider-specific field
names live only in ``providers/<kind>.py`` (ADR-005).
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final, Literal, Protocol

from droutey.errors import ErrorCode

ProviderKind = Literal["openai", "anthropic"]


@dataclass(frozen=True, slots=True)
class EndpointSpec:
    name: str
    method: Literal["GET", "POST"]
    path: str
    upstream_path: str
    requires_model: bool
    billable: bool
    streamable: bool
    is_model_list: bool


@dataclass(slots=True)
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    complete: bool = False


@dataclass(frozen=True, slots=True)
class SSEEvent:
    raw: bytes
    event: str | None
    data: str


class StreamObserver(Protocol):
    def on_event(self, event: SSEEvent) -> bytes | None:
        """Inspect one upstream event.

        Return the bytes to forward (normally event.raw), or None to drop it.
        """
        ...

    def usage(self) -> Usage: ...

    def finished(self) -> bool:
        """True once the provider's terminal event was seen ([DONE] / message_stop)."""
        ...


@dataclass(frozen=True, slots=True)
class PreparedRequest:
    content: bytes
    client_wants_usage: bool


class ProviderAdapter(Protocol):
    kind: ProviderKind
    endpoints: tuple[EndpointSpec, ...]
    test_endpoint: EndpointSpec

    def resolve_endpoint(self, method: str, path: str) -> EndpointSpec | None: ...

    def path_exists(self, path: str) -> bool: ...

    def upstream_url(self, base_url: str, endpoint: EndpointSpec, query_string: str) -> str: ...

    def upstream_headers(self, credential: str, client_headers: Mapping[str, str]) -> dict[str, str]: ...

    def prepare_request(
        self, endpoint: EndpointSpec, body: dict[str, Any] | None, raw: bytes
    ) -> PreparedRequest: ...

    def usage_from_body(self, endpoint: EndpointSpec, body: bytes) -> Usage: ...

    def stream_observer(self, endpoint: EndpointSpec, prepared: PreparedRequest) -> StreamObserver: ...

    def filter_model_list(self, body: bytes, is_allowed: Callable[[str], bool]) -> bytes: ...

    def error_body(self, code: ErrorCode, message: str) -> dict[str, Any]: ...

    def stream_error_event(self, code: ErrorCode, message: str) -> bytes: ...


FORWARDED_RESPONSE_HEADERS: frozenset[str] = frozenset(
    {
        "content-type",
        "retry-after",
        "x-request-id",
        "request-id",
        "openai-processing-ms",
    }
)

_FORWARDED_RESPONSE_HEADER_PREFIXES: Final[tuple[str, ...]] = (
    "x-ratelimit-",
    "anthropic-ratelimit-",
)


def filter_response_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Return only the response headers Droutey forwards to clients (ARCHITECTURE §6.5)."""
    forwarded: dict[str, str] = {}
    for name, value in headers.items():
        lowered = name.lower()
        if lowered in FORWARDED_RESPONSE_HEADERS or lowered.startswith(_FORWARDED_RESPONSE_HEADER_PREFIXES):
            forwarded[lowered] = value
    return forwarded
