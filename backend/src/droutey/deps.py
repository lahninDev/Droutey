"""Shared FastAPI dependencies (docs/ARCHITECTURE.md §2, §11.1)."""

from typing import Annotated

import httpx
from fastapi import Depends, Request

from droutey.config import Settings
from droutey.proxy.registry import ActiveRequestRegistry

# --- core deps (T-107) ---


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_http_client(request: Request) -> httpx.AsyncClient:
    client: httpx.AsyncClient = request.app.state.http_client
    return client


def get_registry(request: Request) -> ActiveRequestRegistry:
    registry: ActiveRequestRegistry = request.app.state.registry
    return registry


SettingsDep = Annotated[Settings, Depends(get_settings)]
HttpClientDep = Annotated[httpx.AsyncClient, Depends(get_http_client)]
RegistryDep = Annotated[ActiveRequestRegistry, Depends(get_registry)]
