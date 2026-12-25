"""The admin API: every area under ``/api/v1``, with login required by default."""

from fastapi import APIRouter, Depends

from droutey.api.deps import admin_guard, require_admin
from droutey.api.routes.auth.router import public_router as login_router
from droutey.api.routes.auth.router import router as auth_router
from droutey.api.routes.keys.router import router as keys_router
from droutey.api.routes.prices.router import router as prices_router
from droutey.api.routes.providers.router import router as providers_router
from droutey.api.routes.settings.router import router as settings_router
from droutey.api.routes.templates.router import router as templates_router
from droutey.api.routes.usage.router import router as usage_router

# New areas go here, so their endpoints need a session without asking for one.
_protected = APIRouter(dependencies=[Depends(require_admin)])
_protected.include_router(auth_router)
_protected.include_router(settings_router)
_protected.include_router(providers_router)
_protected.include_router(keys_router)
_protected.include_router(prices_router)
_protected.include_router(usage_router)
_protected.include_router(templates_router)

api_router = APIRouter(prefix="/api/v1", dependencies=[Depends(admin_guard)])
api_router.include_router(login_router)
api_router.include_router(_protected)
