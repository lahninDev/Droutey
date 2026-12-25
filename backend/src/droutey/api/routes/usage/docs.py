"""API docs for usage."""

from typing import Annotated
from uuid import UUID

from fastapi import Query

from droutey.api.docs import RouteDocs, Tag
from droutey.api.pagination import MAX_LIMIT
from droutey.db.models import UsagePeriod
from droutey.errors.common import INVALID_CURSOR
from droutey.errors.settings import SETTINGS_NOT_INITIALIZED
from droutey.proxy.accounting import Outcome
from droutey.services.usage import UsageRange

TAG = Tag("Usage", "Usage totals, request logs, running requests and facts about this server.")

SummaryPeriod = Annotated[
    UsagePeriod, Query(description="`day` is the current UTC day. `month` is the current UTC calendar month.")
]
TimeseriesRange = Annotated[
    UsageRange,
    Query(description="How far back to go. `24h` gives hourly points. `7d` and `30d` give daily points."),
]
KeyFilter = Annotated[UUID | None, Query(description="Only requests of this key.")]
ProviderFilter = Annotated[UUID | None, Query(description="Only requests of this provider.")]
OutcomeFilter = Annotated[Outcome | None, Query(description="Only requests that ended this way.")]
PageLimit = Annotated[int, Query(ge=1, le=MAX_LIMIT, description="Most requests to return in one page.")]
PageCursor = Annotated[
    str | None, Query(description="The `next_cursor` of the previous page. Leave out for the first page.")
]

SUMMARY = RouteDocs(
    summary="Get the usage summary",
    description=(
        "Shows usage for the current UTC day or month, in total, per key and per provider.\n\n"
        "`totals`, `by_key` and `by_provider` count only billable requests (chat completions and "
        "messages) that were sent to a provider, including ones that then failed. "
        "`outcomes` counts every logged request, including "
        "rejected ones, so the numbers can differ.\n\n"
        "`outcomes` comes from request logs, which are only kept for a limited number of days."
    ),
    returns="The summary.",
)
TIMESERIES = RouteDocs(
    summary="Get usage over time",
    description=(
        "Returns usage in hourly or daily buckets, aligned to UTC. The last bucket is the current hour "
        "or day, which is not over yet.\n\n"
        "It is built from request logs, so it counts every logged request, including rejected ones. "
        "Its `requests` can therefore be higher than in the usage summary.\n\n"
        "It also returns totals for the period of the same length just before, to compare with. "
        "A key or provider id that does not exist gives zeros, not an error."
    ),
    returns="The buckets and the totals of the period before.",
)
REQUESTS = RouteDocs(
    summary="List requests",
    description=(
        "Returns logged proxy requests, newest first, including rejected and failed ones. Filters can be "
        "combined.\n\n"
        "A request is logged after it ends, so it can take a moment to appear. Old logs are deleted "
        "after `log_retention_days` (see the server information)."
    ),
    returns="One page of requests.",
    errors=(INVALID_CURSOR,),
)
ACTIVE_REQUESTS = RouteDocs(
    summary="List running requests",
    description="Returns the requests that Droutey is forwarding to a provider right now.",
    returns="The running requests.",
)
META = RouteDocs(
    summary="Get server information",
    description="Returns the version, some settings of this server and the state of the kill switch.",
    returns="The server information.",
    errors=(SETTINGS_NOT_INITIALIZED,),
)
