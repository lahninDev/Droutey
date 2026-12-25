"""Usage and activity admin routes (docs/API.md §3.7)."""

from dataclasses import asdict

from fastapi import APIRouter

from droutey import __version__, clock
from droutey.api.deps import SessionDep
from droutey.api.pagination import DEFAULT_LIMIT, decode_cursor, encode_cursor
from droutey.api.routes.usage import docs
from droutey.api.routes.usage.schemas import (
    ActiveRequestOut,
    MetaOut,
    RequestLogOut,
    UsageByKeyOut,
    UsageByProviderOut,
    UsageSummary,
    UsageTimeseries,
    UsageTimeseriesPoint,
    UsageTimeseriesTotals,
    UsageTotalsOut,
)
from droutey.api.schemas import Page
from droutey.db.models import UsagePeriod
from droutey.db.queries.usage import TimeseriesTotals
from droutey.deps import RegistryDep, SettingsDep, UsageRecorderDep
from droutey.services import settings as settings_service
from droutey.services import usage as usage_service

router = APIRouter(tags=[docs.TAG.name])


def _totals_out(totals: usage_service.UsageTotals) -> UsageTotalsOut:
    return UsageTotalsOut(
        requests=totals.requests,
        input_tokens=totals.input_tokens,
        output_tokens=totals.output_tokens,
        cache_read_tokens=totals.cache_read_tokens,
        cache_write_tokens=totals.cache_write_tokens,
        estimated_cost=totals.estimated_cost,
    )


@router.get("/usage/summary", **docs.SUMMARY.options())
async def get_usage_summary(
    session: SessionDep,
    period: docs.SummaryPeriod = UsagePeriod.DAY,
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


def _timeseries_totals_out(totals: TimeseriesTotals) -> UsageTimeseriesTotals:
    return UsageTimeseriesTotals(**asdict(totals))


@router.get("/usage/timeseries", **docs.TIMESERIES.options())
async def get_usage_timeseries(
    session: SessionDep,
    settings: SettingsDep,
    range: docs.TimeseriesRange = usage_service.UsageRange.DAY,
    key_id: docs.KeyFilter = None,
    provider_id: docs.ProviderFilter = None,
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


@router.get("/requests", **docs.REQUESTS.options())
async def list_requests(
    session: SessionDep,
    limit: docs.PageLimit = DEFAULT_LIMIT,
    cursor: docs.PageCursor = None,
    key_id: docs.KeyFilter = None,
    provider_id: docs.ProviderFilter = None,
    outcome: docs.OutcomeFilter = None,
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


@router.get("/active-requests", **docs.ACTIVE_REQUESTS.options())
async def list_active_requests(
    session: SessionDep,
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


@router.get("/meta", **docs.META.options())
async def get_meta(
    session: SessionDep,
    settings: SettingsDep,
    recorder: UsageRecorderDep,
) -> MetaOut:
    row = await settings_service.get_settings_row(session)
    return MetaOut(
        version=__version__,
        public_base_url=settings.public_base_url,
        proxy_enabled=row.proxy_enabled,
        dropped_usage_records=recorder.dropped,
        log_retention_days=settings.log_retention_days,
        revoked_key_retention_days=settings.revoked_key_retention_days,
    )
