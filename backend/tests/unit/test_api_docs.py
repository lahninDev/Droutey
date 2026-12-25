"""Every endpoint, field and parameter of the admin API is documented (ADR-037)."""

import importlib
import pkgutil
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI

from droutey import errors
from droutey.errors import ApiError

ERROR_REF = {"$ref": "#/components/schemas/ErrorResponse"}


@pytest.fixture
def schema(app: FastAPI) -> dict[str, Any]:
    return app.openapi()


def _operations(schema: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            yield f"{method.upper()} {path}", operation


def test_every_endpoint_is_described(schema: dict[str, Any]) -> None:
    tags = {tag["name"] for tag in schema["tags"]}
    problems = []
    for name, operation in _operations(schema):
        if not operation.get("description"):
            problems.append(f"{name}: no description")
        if operation["summary"] == operation["operationId"].replace("_", " ").title():
            problems.append(f"{name}: no summary")
        if any(r["description"] == "Successful Response" for r in operation["responses"].values()):
            problems.append(f"{name}: no response description")
        if not set(operation["tags"]) <= tags:
            problems.append(f"{name}: undescribed tag")
        problems += [
            f"{name}: parameter {parameter['name']}"
            for parameter in operation.get("parameters", [])
            if not parameter.get("description")
        ]
    assert problems == []


def test_every_field_is_described(schema: dict[str, Any]) -> None:
    missing = [
        f"{model}.{field}"
        for model, definition in schema["components"]["schemas"].items()
        for field, value in definition.get("properties", {}).items()
        if not value.get("description")
    ]
    assert missing == []


def test_errors_use_the_format_the_api_returns(schema: dict[str, Any]) -> None:
    problems = []
    for name, operation in _operations(schema):
        if "/api/" not in name:
            continue
        responses = operation["responses"]
        for status, response in responses.items():
            if status >= "4" and response["content"]["application/json"]["schema"] != ERROR_REF:
                problems.append(f"{name}: {status} is not an ErrorResponse")
        if any(p["in"] == "path" for p in operation.get("parameters", [])) and "404" not in responses:
            problems.append(f"{name}: no 404")
        if "security" in operation and "401" not in responses:
            problems.append(f"{name}: no 401")
    assert problems == []


def test_every_defined_error_is_listed_somewhere(schema: dict[str, Any]) -> None:
    documented = {
        (example["value"]["error"]["code"], example["value"]["error"]["message"])
        for _, operation in _operations(schema)
        for response in operation["responses"].values()
        for example in response.get("content", {}).get("application/json", {}).get("examples", {}).values()
    }
    defined = {
        (value.code.value, value.message)
        for module in pkgutil.iter_modules(errors.__path__)
        for value in vars(importlib.import_module(f"droutey.errors.{module.name}")).values()
        if isinstance(value, ApiError)
    }
    assert defined - documented == set()


def test_operation_ids_are_unique(schema: dict[str, Any]) -> None:
    ids = [operation["operationId"] for _, operation in _operations(schema)]
    assert len(ids) == len(set(ids))
