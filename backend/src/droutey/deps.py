"""Shared FastAPI dependencies (docs/ARCHITECTURE.md §2, §11.1)."""

from typing import Annotated

import httpx
from fastapi import Depends, Request

from droutey.config import Settings
from droutey.proxy.accounting import UsageRecorder
from droutey.proxy.limits import ConcurrencyLimiter, RateLimiter
from droutey.proxy.registry import ActiveRequestRegistry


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


def get_rate_limiter(request: Request) -> RateLimiter:
    limiter: RateLimiter = request.app.state.rate_limiter
    return limiter


def get_concurrency_limiter(request: Request) -> ConcurrencyLimiter:
    limiter: ConcurrencyLimiter = request.app.state.concurrency_limiter
    return limiter


RateLimiterDep = Annotated[RateLimiter, Depends(get_rate_limiter)]
ConcurrencyLimiterDep = Annotated[ConcurrencyLimiter, Depends(get_concurrency_limiter)]


def get_usage_recorder(request: Request) -> UsageRecorder:
    recorder: UsageRecorder = request.app.state.usage_recorder
    return recorder


UsageRecorderDep = Annotated[UsageRecorder, Depends(get_usage_recorder)]
