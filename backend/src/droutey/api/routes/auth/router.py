"""Admin authentication routes (docs/API.md §3.2)."""

from fastapi import APIRouter, Request, Response

from droutey.api.deps import (
    SESSION_COOKIE_NAME,
    AdminDep,
    LoginThrottleDep,
    SessionDep,
)
from droutey.api.routes.auth import docs
from droutey.api.routes.auth.schemas import LoginRequest, PasswordChangeRequest, SessionOut
from droutey.db.models import AuditActor
from droutey.deps import SettingsDep
from droutey.errors.auth import INVALID_CREDENTIALS, TOO_MANY_LOGIN_ATTEMPTS, WRONG_CURRENT_PASSWORD
from droutey.services import auth as auth_service

# The only admin endpoint that works without a session.
public_router = APIRouter(prefix="/auth", tags=[docs.TAG.name])
router = APIRouter(prefix="/auth", tags=[docs.TAG.name])


@public_router.post("/login", status_code=204, **docs.LOGIN.options())
async def login(
    body: LoginRequest,
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    throttle: LoginThrottleDep,
) -> Response:
    client_ip = request.client.host if request.client is not None else "unknown"
    retry_after = throttle.retry_after(client_ip)
    if retry_after is not None:
        raise TOO_MANY_LOGIN_ATTEMPTS(retry_after=retry_after)

    if not await auth_service.verify_login(session, body.password, client_ip=client_ip):
        await session.commit()
        throttle.record_failure(client_ip)
        raise INVALID_CREDENTIALS()

    _, token = await auth_service.create_session(
        session,
        ttl_hours=settings.session_ttl_hours,
        user_agent=request.headers.get("user-agent"),
    )
    await session.commit()
    throttle.record_success(client_ip)

    response = Response(status_code=204)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=settings.session_ttl_hours * 3600,
        path="/api",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )
    return response


@router.post("/logout", status_code=204, **docs.LOGOUT.options())
async def logout(
    admin_session: AdminDep,
    session: SessionDep,
    settings: SettingsDep,
) -> Response:
    await auth_service.delete_session(session, admin_session.id)
    await session.commit()
    response = Response(status_code=204)
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/api",
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )
    return response


@router.get("/session", **docs.GET_SESSION.options())
async def get_session_info(admin_session: AdminDep) -> SessionOut:
    return SessionOut.from_model(admin_session)


@router.post("/password", status_code=204, **docs.CHANGE_PASSWORD.options())
async def change_password(
    body: PasswordChangeRequest,
    admin_session: AdminDep,
    session: SessionDep,
) -> Response:
    if not await auth_service.verify_current_password(session, body.current_password):
        raise WRONG_CURRENT_PASSWORD()

    await auth_service.set_password(session, body.new_password, actor=AuditActor.ADMIN)
    await auth_service.delete_other_sessions(session, admin_session.id)
    await session.commit()
    return Response(status_code=204)
