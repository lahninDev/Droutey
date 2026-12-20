"""Usage and activity admin routes (docs/API.md §3.7)."""

from dataclasses import asdict
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request

from droutey import __version__, clock
from droutey.admin.deps import AdminDep, SessionDep, admin_guard
from droutey.admin.pagination import DEFAULT_LIMIT, MAX_LIMIT, decode_cursor, encode_cursor
from droutey.admin.schemas import (
    ActiveRequestOut,
    MetaOut,
    Page,
    RequestLogOut,
    UsageByKeyOut,
    UsageByProviderOut,
    UsageSummary,
    UsageTimeseries,
    UsageTimeseriesPoint,
    UsageTimeseriesTotals,
    UsageTotalsOut,
)
from droutey.deps import RegistryDep, SettingsDep
from droutey.models import UsagePeriod
from droutey.proxy.accounting import Outcome
from droutey.services import settings as settings_service
from droutey.services import usage as usage_service

router = APIRouter(prefix="/api", tags=["admin-usage"], dependencies=[Depends(admin_guard)])


def _totals_out(totals: usage_service.UsageTotals) -> UsageTotalsOut:
    return UsageTotalsOut(
        requests=totals.requests,
        input_tokens=totals.input_tokens,
        output_tokens=totals.output_tokens,
        cache_read_tokens=totals.cache_read_tokens,
        cache_write_tokens=totals.cache_write_tokens,
        estimated_cost=totals.estimated_cost,
    )


@router.get("/usage/summary", response_model=UsageSummary)
async def get_usage_summary(
    session: SessionDep,
    _: AdminDep,
    period: UsagePeriod = UsagePeriod.DAY,
) -> UsageSummary:
    summary = await usage_service.get_usage_summary(session, period)
    return UsageSummary(
        period=summary.period,
        period_start=summary.period_start,
        totals=_totals_out(summary.totals),
        by_key=[
            UsageByKeyOut(
                key_id=item.key_id,
                key_name=item.key_name,
                provider_id=item.provider_id,
                status=item.status,
                requests=item.totals.requests,
                input_tokens=item.totals.input_tokens,
                output_tokens=item.totals.output_tokens,
                cache_read_tokens=item.totals.cache_read_tokens,
                cache_write_tokens=item.totals.cache_write_tokens,
                estimated_cost=item.totals.estimated_cost,
                daily_cost_limit=item.daily_cost_limit,
                monthly_cost_limit=item.monthly_cost_limit,
            )
            for item in summary.by_key
        ],
        by_provider=[
            UsageByProviderOut(
                provider_id=item.provider_id,
                provider_name=item.provider_name,
                requests=item.totals.requests,
                input_tokens=item.totals.input_tokens,
                output_tokens=item.totals.output_tokens,
                cache_read_tokens=item.totals.cache_read_tokens,
                cache_write_tokens=item.totals.cache_write_tokens,
                estimated_cost=item.totals.estimated_cost,
                daily_cost_limit=item.daily_cost_limit,
                monthly_cost_limit=item.monthly_cost_limit,
            )
            for item in summary.by_provider
        ],
        outcomes=summary.outcomes,
    )


def _timeseries_totals_out(totals: usage_service.TimeseriesTotals) -> UsageTimeseriesTotals:
    return UsageTimeseriesTotals(**asdict(totals))


@router.get("/usage/timeseries", response_model=UsageTimeseries)
async def get_usage_timeseries(
    session: SessionDep,
    _: AdminDep,
    settings: SettingsDep,
    range: usage_service.UsageRange = usage_service.UsageRange.DAY,
    key_id: UUID | None = None,
    provider_id: UUID | None = None,
) -> UsageTimeseries:
    data = await usage_service.get_usage_timeseries(
        session,
        range,
        key_id=key_id,
        provider_id=provider_id,
        now=clock.utcnow(),
        retention_days=settings.log_retention_days,
    )
    return UsageTimeseries(
        range=data.range,
        bucket="hour" if data.bucket == "hour" else "day",
        start=data.start,
        end=data.end,
        points=[UsageTimeseriesPoint(start=point.start, **asdict(point.totals)) for point in data.points],
        previous=_timeseries_totals_out(data.previous),
        previous_complete=data.previous_complete,
    )


@router.get("/requests", response_model=Page[RequestLogOut])
async def list_requests(
    session: SessionDep,
    _: AdminDep,
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    cursor: str | None = None,
    key_id: UUID | None = None,
    provider_id: UUID | None = None,
    outcome: Outcome | None = None,
) -> Page[RequestLogOut]:
    before = decode_cursor(cursor) if cursor is not None else None
    page_data = await usage_service.list_request_logs(
        session,
        limit=limit,
        before=before,
        key_id=key_id,
        provider_id=provider_id,
        outcome=outcome,
    )
    next_cursor = encode_cursor(*page_data.next_cursor) if page_data.next_cursor is not None else None
    return Page[RequestLogOut](
        items=[
            RequestLogOut.from_model(view.log, view.key_name, view.provider_name) for view in page_data.items
        ],
        next_cursor=next_cursor,
    )


@router.get("/active-requests", response_model=list[ActiveRequestOut])
async def list_active_requests(
    session: SessionDep,
    _: AdminDep,
    registry: RegistryDep,
) -> list[ActiveRequestOut]:
    views = await usage_service.list_active_requests(session, registry)
    return [
        ActiveRequestOut(
            request_id=view.request_id,
            key_id=view.key_id,
            key_name=view.key_name,
            provider_id=view.provider_id,
            model=view.model,
            stream=view.stream,
            started_at=view.started_at,
            age_ms=view.age_ms,
        )
        for view in views
    ]


@router.get("/meta", response_model=MetaOut)
async def get_meta(
    request: Request,
    session: SessionDep,
    _: AdminDep,
    settings: SettingsDep,
) -> MetaOut:
    row = await settings_service.get_settings_row(session)
    recorder = getattr(request.app.state, "usage_recorder", None)
    raw_dropped = getattr(recorder, "dropped", 0)
    dropped_usage_records = raw_dropped if isinstance(raw_dropped, int) else 0
    return MetaOut(
        version=__version__,
        public_base_url=settings.public_base_url,
        proxy_enabled=row.proxy_enabled,
        dropped_usage_records=dropped_usage_records,
        log_retention_days=settings.log_retention_days,
        revoked_key_retention_days=settings.revoked_key_retention_days,
    )
