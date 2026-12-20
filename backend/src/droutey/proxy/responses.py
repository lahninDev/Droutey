"""Droutey-generated proxy error responses in the provider's native shape (docs/API.md §2.4, §6.4)."""

from fastapi.responses import JSONResponse

from droutey.errors import ERROR_STATUS, ErrorCode
from droutey.providers.base import ProviderAdapter, ProviderKind
from droutey.providers.registry import get_adapter


def _resolve_adapter(adapter_or_path: ProviderAdapter | str) -> ProviderAdapter:
    if isinstance(adapter_or_path, str):
        kind: ProviderKind = "anthropic" if adapter_or_path.startswith("/v1/messages") else "openai"
        return get_adapter(kind)
    return adapter_or_path


def droutey_error_response(
    adapter_or_path: ProviderAdapter | str,
    code: ErrorCode,
    message: str,
    retry_after: int | None = None,
) -> JSONResponse:
    """Render a Droutey error in native JSON with ``x-droutey-error`` (and optional ``Retry-After``).

    When the key is missing or unknown, pass the request path so the shape is chosen by path:
    ``/v1/messages*`` → anthropic, otherwise → openai.
    """
    adapter = _resolve_adapter(adapter_or_path)
    headers: dict[str, str] = {"x-droutey-error": code.value}
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return JSONResponse(
        content=adapter.error_body(code, message),
        status_code=ERROR_STATUS[code],
        headers=headers,
    )
