"""Building blocks for the API docs. Each area's texts are in ``routes/<area>/docs.py`` (ADR-037)."""

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, TypedDict

from pydantic import BaseModel, Field

from droutey.errors import ApiError, ErrorCode


class ErrorDetail(BaseModel):
    loc: list[str | int] = Field(description="Where the problem is.", examples=[["body", "name"]])
    msg: str = Field(description="What is wrong with it.", examples=["Field required"])


class ErrorBody(BaseModel):
    code: ErrorCode = Field(description="Stable, machine-readable code.")
    message: str = Field(description="Explanation for a person. The wording may change.")
    details: list[ErrorDetail] | None = Field(
        default=None, description="One entry per invalid field. Only on validation errors."
    )


class ErrorResponse(BaseModel):
    """The body of every admin API error."""

    error: ErrorBody = Field(description="What went wrong.")


@dataclass(frozen=True, slots=True)
class Tag:
    """A group of endpoints in the docs."""

    name: str
    description: str


class RouteOptions(TypedDict):
    summary: str
    description: str
    response_description: str
    responses: dict[int | str, dict[str, Any]]


def error_responses(errors: Iterable[ApiError]) -> dict[int | str, dict[str, Any]]:
    """OpenAPI responses for ``errors``, with one named example for each error."""
    responses: dict[int | str, dict[str, Any]] = {}
    for error in errors:
        response = responses.setdefault(
            error.status, {"model": ErrorResponse, "content": {"application/json": {"examples": {}}}}
        )
        response["content"]["application/json"]["examples"][error.message.rstrip(".")] = {
            "value": {"error": {"code": error.code.value, "message": error.message}}
        }
        messages = [*filter(None, [response.get("description")]), error.message]
        response["description"] = " ".join(messages)
    return responses


@dataclass(frozen=True, kw_only=True, slots=True)
class RouteDocs:
    """What the docs say about one endpoint. Use as ``@router.get("/x", **DOCS.options())``.

    ``errors`` lists only what is specific to the endpoint. ``api/openapi.py`` adds the shared ones, such as
    a missing session or an invalid body.
    """

    summary: str
    description: str
    returns: str
    errors: tuple[ApiError, ...] = ()

    def options(self) -> RouteOptions:
        return {
            "summary": self.summary,
            "description": self.description,
            "response_description": self.returns,
            "responses": error_responses(self.errors),
        }
