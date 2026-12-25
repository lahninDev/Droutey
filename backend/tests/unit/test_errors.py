import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel

from droutey.api.error_handlers import install_error_handlers
from droutey.errors import ERROR_STATUS, DrouteyError, ErrorCode


def test_every_code_has_a_status() -> None:
    assert set(ERROR_STATUS) == set(ErrorCode)


@pytest.mark.parametrize(
    ("code", "status"),
    [
        (ErrorCode.INVALID_API_KEY, 401),
        (ErrorCode.ROUTER_SUSPENDED, 403),
        (ErrorCode.BUDGET_EXCEEDED, 403),
        (ErrorCode.RATE_LIMITED, 429),
        (ErrorCode.REQUEST_TOO_LARGE, 413),
        (ErrorCode.UPSTREAM_UNREACHABLE, 502),
        (ErrorCode.DEADLINE_EXCEEDED, 504),
        (ErrorCode.SERVICE_UNAVAILABLE, 503),
        (ErrorCode.CONFLICT, 409),
        (ErrorCode.VALIDATION_ERROR, 422),
    ],
)
def test_status_mapping(code: ErrorCode, status: int) -> None:
    assert DrouteyError(code, "x").status == status


class _Body(BaseModel):
    password: str
    count: int


def _app() -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/api/conflict")
    async def conflict() -> None:
        raise DrouteyError(ErrorCode.CONFLICT, "Name already in use.")

    @app.get("/api/throttled")
    async def throttled() -> None:
        raise DrouteyError(ErrorCode.TOO_MANY_LOGIN_ATTEMPTS, "Slow down.", retry_after=42)

    @app.post("/api/validate")
    async def validate(body: _Body) -> None:
        return None

    @app.get("/api/boom")
    async def boom() -> None:
        raise RuntimeError("database password is hunter2")

    return app


@pytest.fixture
async def http() -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=_app(), raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://testserver")


async def test_droutey_error_envelope(http: httpx.AsyncClient) -> None:
    r = await http.get("/api/conflict")
    assert r.status_code == 409
    assert r.json() == {"error": {"code": "conflict", "message": "Name already in use."}}


async def test_retry_after_header(http: httpx.AsyncClient) -> None:
    r = await http.get("/api/throttled")
    assert r.status_code == 429
    assert r.headers["retry-after"] == "42"


async def test_validation_error_does_not_echo_input(http: httpx.AsyncClient) -> None:
    r = await http.post("/api/validate", json={"password": "s3cret-value", "count": "many"})
    assert r.status_code == 422
    body = r.json()
    assert body["error"]["code"] == "validation_error"
    assert body["error"]["details"][0]["loc"] == ["body", "count"]
    assert "s3cret-value" not in r.text
    assert "many" not in r.text


async def test_unknown_route_and_method(http: httpx.AsyncClient) -> None:
    r = await http.get("/api/nope")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"
    r = await http.post("/api/conflict")
    assert r.status_code == 405
    assert r.json()["error"]["code"] == "method_not_allowed"


async def test_unexpected_exception_is_generic(http: httpx.AsyncClient) -> None:
    r = await http.get("/api/boom")
    assert r.status_code == 500
    assert r.json() == {"error": {"code": "internal_error", "message": "Internal error."}}
    assert "hunter2" not in r.text
