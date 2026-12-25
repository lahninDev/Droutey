"""API docs for templates."""

from droutey.api.docs import RouteDocs, Tag
from droutey.errors.templates import TEMPLATE_REFRESH_FAILED

TAG = Tag(
    "Templates",
    "Suggested providers, models and prices to start from. You can edit them, and they may differ from "
    "official provider pricing.",
)

GET = RouteDocs(
    summary="Get the templates",
    description=(
        "Returns the provider templates with their models and prices.\n\n"
        "This is the catalog saved by the last refresh. If none was saved, it is the copy that ships "
        "with Droutey. This request does not contact models.dev."
    ),
    returns="The current templates.",
)
REFRESH = RouteDocs(
    summary="Refresh the templates",
    description=(
        "Downloads the latest catalog from OpenCode's models.dev, saves it and returns it. "
        "For each provider, it keeps up to 6 of the newest suitable models.\n\n"
        "If the download fails or the data cannot be used, nothing changes. The templates you had "
        "are still returned by the get endpoint."
    ),
    returns="The new templates.",
    errors=(TEMPLATE_REFRESH_FAILED,),
)
