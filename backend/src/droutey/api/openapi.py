"""Builds the OpenAPI schema behind Swagger and the UI's generated types."""

from typing import Any, Final

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from fastapi.routing import APIRoute

from droutey.api.docs import error_responses
from droutey.api.routes.auth.docs import TAG as AUTH
from droutey.api.routes.health.docs import TAG as HEALTH
from droutey.api.routes.keys.docs import TAG as KEYS
from droutey.api.routes.prices.docs import TAG as PRICES
from droutey.api.routes.providers.docs import TAG as PROVIDERS
from droutey.api.routes.settings.docs import TAG as SETTINGS
from droutey.api.routes.templates.docs import TAG as TEMPLATES
from droutey.api.routes.usage.docs import TAG as USAGE
from droutey.errors import ApiError
from droutey.errors.common import (
    BODY_TOO_LARGE,
    FORBIDDEN_ORIGIN,
    INTERNAL_ERROR,
    UNAUTHORIZED,
    UNSUPPORTED_MEDIA_TYPE,
    VALIDATION_FAILED,
)

DESCRIPTION: Final = """\
Manage providers, local keys, prices and the kill switch, and read usage and activity.

**Login:** call `POST /api/v1/auth/login` first. It sets a session cookie, which every other endpoint needs.

**Conventions**
- Request bodies are JSON. Unknown fields are rejected.
- In `PATCH` requests, an omitted field stays unchanged. `null` clears a field that allows it.
- Money is a decimal string in USD, such as `"12.500000"`.
- Timestamps are UTC, such as `2026-12-17T10:30:00.000Z`.
- Lists with a `next_cursor` are paged, newest first. Pass it as `cursor` to get the next page.
- Every error has the same body: `{"error": {"code": "...", "message": "..."}}`.

The proxy under `/v1` follows the OpenAI and Anthropic APIs, so it is not described here.
"""
TAGS: Final = (AUTH, KEYS, PROVIDERS, PRICES, USAGE, SETTINGS, TEMPLATES, HEALTH)

_ERROR_REF = {"$ref": "#/components/schemas/ErrorResponse"}


def operation_id(route: APIRoute) -> str:
    """The handler's name, which is also the name in the UI's generated types."""
    return route.name


def _shared_errors(method: str, operation: dict[str, Any]) -> list[ApiError]:
    errors = [INTERNAL_ERROR]
    if "security" in operation:
        errors.append(UNAUTHORIZED)
    if method != "get":
        errors.append(FORBIDDEN_ORIGIN)
    if "requestBody" in operation:
        errors += [UNSUPPORTED_MEDIA_TYPE, BODY_TOO_LARGE]
    if "422" in operation["responses"]:
        errors.append(VALIDATION_FAILED)
    return errors


def _add_shared_errors(method: str, operation: dict[str, Any]) -> None:
    responses = operation["responses"]
    shared = error_responses(_shared_errors(method, operation))
    if "HTTPValidationError" in str(responses.get("422")):
        del responses["422"]  # FastAPI's default body, which this API never sends
    for status, response in shared.items():
        content = response["content"]["application/json"]
        existing = responses.get(str(status))
        if existing is None:
            responses[str(status)] = {
                "description": response["description"],
                "content": {"application/json": {"schema": _ERROR_REF, "examples": content["examples"]}},
            }
        else:
            existing["description"] = f"{response['description']} {existing['description']}"
            existing["content"]["application/json"]["examples"] |= content["examples"]
    operation["responses"] = dict(sorted(responses.items()))


def install_openapi(app: FastAPI) -> None:
    """Describe the API and add the errors that endpoints share."""

    def build() -> dict[str, Any]:
        if app.openapi_schema is None:
            schema = get_openapi(
                title=app.title,
                version=app.version,
                description=DESCRIPTION,
                routes=app.routes,
                tags=[{"name": tag.name, "description": tag.description} for tag in TAGS],
            )
            for path, operations in schema["paths"].items():
                if path.startswith("/api/"):
                    for method, operation in operations.items():
                        _add_shared_errors(method, operation)
            for unused in ("HTTPValidationError", "ValidationError"):
                schema["components"]["schemas"].pop(unused, None)
            app.openapi_schema = schema
        return app.openapi_schema

    app.openapi = build  # type: ignore[method-assign]
