"""API docs for settings."""

from typing import Annotated

from fastapi import Query

from droutey.api.docs import RouteDocs, Tag
from droutey.api.pagination import MAX_LIMIT
from droutey.errors.common import INVALID_CURSOR
from droutey.errors.settings import SETTINGS_NOT_INITIALIZED

TAG = Tag("Settings", "The kill switch that stops the whole proxy, and the audit log of changes.")

PageLimit = Annotated[int, Query(ge=1, le=MAX_LIMIT, description="Most events to return in one page.")]
PageCursor = Annotated[
    str | None, Query(description="The `next_cursor` of the previous page. Leave out for the first page.")
]

GET = RouteDocs(
    summary="Get the settings",
    description="Returns whether the proxy is on.",
    returns="The settings.",
    errors=(SETTINGS_NOT_INITIALIZED,),
)
UPDATE = RouteDocs(
    summary="Turn the proxy on or off",
    description=(
        "This is the kill switch. While the proxy is off, it forwards no requests.\n\n"
        "**Turning it off also stops all running requests.** Sending the current value changes nothing."
    ),
    returns="The settings after the change.",
    errors=(SETTINGS_NOT_INITIALIZED,),
)
AUDIT_EVENTS = RouteDocs(
    summary="List audit events",
    description=(
        "Returns the audit log, newest first. It records actions such as changes to keys, providers, "
        "the password and the kill switch, and failed logins."
    ),
    returns="One page of events.",
    errors=(INVALID_CURSOR,),
)
