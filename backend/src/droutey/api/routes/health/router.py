"""Liveness and readiness, outside ``/api/v1`` and without a session (docs/API.md §4)."""

import asyncio
import logging

from fastapi import APIRouter, Request, Response

from droutey.api.routes.health import docs
from droutey.api.routes.health.schemas import HealthOut
from droutey.db import check_connection

logger = logging.getLogger(__name__)

router = APIRouter(tags=[docs.TAG.name])


@router.get("/healthz", **docs.LIVE.options())
async def healthz() -> HealthOut:
    return HealthOut(status="ok")


@router.get(
    "/readyz",
    summary=docs.READY.summary,
    description=docs.READY.description,
    response_description=docs.READY.returns,
    responses={503: {"model": HealthOut, "description": "The database does not answer."}},
)
async def readyz(request: Request, response: Response) -> HealthOut:
    engine = getattr(request.app.state, "engine", None)
    if engine is None:
        response.status_code = 503
        return HealthOut(status="unavailable")
    try:
        async with asyncio.timeout(2):
            await check_connection(engine)
    except Exception:
        logger.warning("readiness check failed")
        response.status_code = 503
        return HealthOut(status="unavailable")
    return HealthOut(status="ok")
