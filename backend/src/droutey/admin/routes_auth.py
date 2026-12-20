"""Admin authentication routes (docs/API.md §3.2)."""

from fastapi import APIRouter, Depends, Request, Response

from droutey.admin.deps import (
    SESSION_COOKIE_NAME,
    AdminDep,
    LoginThrottleDep,
    SessionDep,
    admin_guard,
)
from droutey.admin.schemas import LoginRequest, PasswordChangeRequest, SessionOut
from droutey.deps import SettingsDep
from droutey.errors import DrouteyError, ErrorCode
from droutey.models import AuditActor
from droutey.services import auth as auth_service

router = APIRouter(prefix="/api/auth", tags=["admin-auth"], dependencies=[Depends(admin_guard)])


@router.post("/login", status_code=204)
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
        raise DrouteyError(
            ErrorCode.TOO_MANY_LOGIN_ATTEMPTS,
            "Too many failed login attempts. Try again later.",
            retry_after=retry_after,
        )

    if not await auth_service.verify_login(session, body.password, client_ip=client_ip):
        await session.commit()
        throttle.record_failure(client_ip)
        raise DrouteyError(ErrorCode.INVALID_CREDENTIALS, "Invalid credentials.")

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


@router.post("/logout", status_code=204)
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


@router.get("/session", response_model=SessionOut)
async def get_session_info(admin_session: AdminDep) -> SessionOut:
    return SessionOut.from_model(admin_session)


@router.post("/password", status_code=204)
async def change_password(
    body: PasswordChangeRequest,
    admin_session: AdminDep,
    session: SessionDep,
) -> Response:
    if not await auth_service.verify_current_password(session, body.current_password):
        raise DrouteyError(ErrorCode.INVALID_CREDENTIALS, "Current password is incorrect.")

    await auth_service.set_password(session, body.new_password, actor=AuditActor.ADMIN)
    await auth_service.delete_other_sessions(session, admin_session.id)
    await session.commit()
    return Response(status_code=204)
