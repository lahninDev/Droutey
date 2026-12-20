"""Admin API dependencies: request guards and session authentication (SECURITY §4, API §3.1)."""

from contextlib import aclosing
from datetime import timedelta
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from droutey import clock
from droutey.db import get_session
from droutey.deps import SettingsDep
from droutey.errors import DrouteyError, ErrorCode
from droutey.models import AdminSession
from droutey.services import auth as auth_service

SESSION_COOKIE_NAME = "droutey_session"
LAST_SEEN_UPDATE_INTERVAL = timedelta(minutes=1)

_STATE_CHANGING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

SessionDep = Annotated[AsyncSession, Depends(get_session)]

_BODY_TOO_LARGE_ENVELOPE = {
    "error": {"code": ErrorCode.REQUEST_TOO_LARGE.value, "message": "Request body too large."}
}


class AdminBodyLimitMiddleware:
    """Reject oversized /api bodies before FastAPI reads or validates them."""

    def __init__(self, app: ASGIApp, *, max_bytes: int) -> None:
        self.app = app
        self._max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not self._is_admin_path(scope.get("path", "")):
            await self.app(scope, receive, send)
            return

        header_map = {
            key.decode("latin-1").lower(): value.decode("latin-1") for key, value in scope.get("headers", [])
        }
        content_length = header_map.get("content-length")
        if content_length is not None:
            try:
                declared = int(content_length)
            except ValueError:
                declared = 0
            if declared > self._max_bytes:
                await self._reject(scope, receive, send)
                return

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            if message["type"] != "http.request":
                continue
            chunk = message.get("body", b"")
            body.extend(chunk)
            if len(body) > self._max_bytes:
                await self._reject(scope, receive, send)
                return
            if not message.get("more_body", False):
                break

        body_bytes = bytes(body)
        sent_body = False

        async def replay_receive() -> Message:
            nonlocal sent_body
            if not sent_body:
                sent_body = True
                return {"type": "http.request", "body": body_bytes, "more_body": False}
            return await receive()

        await self.app(scope, replay_receive, send)

    @staticmethod
    def _is_admin_path(path: str) -> bool:
        return path == "/api" or path.startswith("/api/")

    async def _reject(self, scope: Scope, receive: Receive, send: Send) -> None:
        response = JSONResponse(status_code=413, content=_BODY_TOO_LARGE_ENVELOPE)
        await response(scope, receive, send)


def _check_origin(request: Request) -> None:
    if request.method not in _STATE_CHANGING_METHODS:
        return
    origin = request.headers.get("origin")
    if origin is None:
        return
    host = (request.headers.get("host") or request.url.netloc).strip()
    parsed = urlsplit(origin.strip())
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or not host
        or parsed.netloc.lower() != host.lower()
    ):
        raise DrouteyError(ErrorCode.FORBIDDEN_ORIGIN, "Origin does not match request host.")


async def _read_limited_body(request: Request, max_bytes: int) -> bytes:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared = int(content_length)
        except ValueError:
            declared = 0
        if declared > max_bytes:
            raise DrouteyError(ErrorCode.REQUEST_TOO_LARGE, "Request body too large.")

    if hasattr(request, "_body"):
        cached = request._body
        if len(cached) > max_bytes:
            raise DrouteyError(ErrorCode.REQUEST_TOO_LARGE, "Request body too large.")
        return bytes(cached)

    chunks: list[bytes] = []
    total = 0
    async with aclosing(request.stream()) as stream:
        async for chunk in stream:
            total += len(chunk)
            if total > max_bytes:
                raise DrouteyError(ErrorCode.REQUEST_TOO_LARGE, "Request body too large.")
            chunks.append(chunk)
    body = b"".join(chunks)
    request._body = body
    return body


async def admin_guard(request: Request, settings: SettingsDep) -> None:
    """Enforce Origin, JSON content-type and the admin body limit for an admin request."""
    _check_origin(request)

    content_type = request.headers.get("content-type")
    media_type: str | None = None
    if content_type is not None:
        media_type = content_type.split(";", 1)[0].strip().lower()
        if media_type != "application/json":
            raise DrouteyError(
                ErrorCode.UNSUPPORTED_MEDIA_TYPE,
                "Admin request bodies must use Content-Type: application/json.",
            )

    body = await _read_limited_body(request, settings.admin_max_request_bytes)
    if body and media_type is None:
        raise DrouteyError(
            ErrorCode.UNSUPPORTED_MEDIA_TYPE,
            "Admin request bodies must use Content-Type: application/json.",
        )


async def require_admin(request: Request, session: SessionDep) -> AdminSession:
    """Return the valid admin session named by the cookie, updating ``last_seen_at`` at most once a minute."""
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        raise DrouteyError(ErrorCode.UNAUTHORIZED, "Authentication required.")
    admin_session = await auth_service.get_valid_session(session, token)
    if admin_session is None:
        raise DrouteyError(ErrorCode.UNAUTHORIZED, "Authentication required.")

    now = clock.utcnow()
    if now - admin_session.last_seen_at >= LAST_SEEN_UPDATE_INTERVAL:
        admin_session.last_seen_at = now
        await session.commit()
    return admin_session


AdminDep = Annotated[AdminSession, Depends(require_admin)]


def get_login_throttle(request: Request) -> auth_service.LoginThrottle:
    throttle: auth_service.LoginThrottle = request.app.state.login_throttle
    return throttle


LoginThrottleDep = Annotated[auth_service.LoginThrottle, Depends(get_login_throttle)]
