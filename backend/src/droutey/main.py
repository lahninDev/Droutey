"""Application factory.

Run with:  uvicorn droutey.main:create_app --factory --host 0.0.0.0 --port 8000 --workers 1

There is deliberately no module-level ``app``: importing this module must not require configuration.
"""

import httpx
from fastapi import FastAPI

from droutey import __version__
from droutey.api.deps import AdminBodyLimitMiddleware
from droutey.api.error_handlers import install_error_handlers
from droutey.api.openapi import install_openapi, operation_id
from droutey.api.router import api_router
from droutey.api.routes.health.router import router as health_router
from droutey.config import Settings, get_settings
from droutey.lifespan import lifespan
from droutey.logging import configure_logging
from droutey.proxy.routes import router as proxy_router
from droutey.static import SPAStaticFiles


def create_app(settings: Settings | None = None, *, http_client: httpx.AsyncClient | None = None) -> FastAPI:
    """Build the Droutey ASGI app.

    ``settings`` defaults to the environment. ``http_client`` lets tests inject an ``httpx.AsyncClient``
    with a fake upstream transport.
    """
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    docs_enabled = settings.enable_api_docs
    app = FastAPI(
        title="Droutey",
        version=__version__,
        lifespan=lifespan,
        generate_unique_id_function=operation_id,
        docs_url="/api/docs" if docs_enabled else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if docs_enabled else None,
    )
    app.state.settings = settings
    app.state.http_client = http_client  # created by the lifespan when not injected

    app.add_middleware(AdminBodyLimitMiddleware, max_bytes=settings.admin_max_request_bytes)
    install_error_handlers(app)
    install_openapi(app)

    app.include_router(health_router)
    app.include_router(api_router)
    app.include_router(proxy_router)
    # Last, because it answers every path that no route above matches.
    if settings.static_dir.is_dir():
        app.mount("/", SPAStaticFiles(directory=settings.static_dir, html=True), name="frontend")

    return app
