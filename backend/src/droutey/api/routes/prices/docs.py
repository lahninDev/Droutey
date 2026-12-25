"""API docs for prices."""

from typing import Annotated
from uuid import UUID

from fastapi import Path, Query

from droutey.api.docs import RouteDocs, Tag
from droutey.errors.prices import PRICE_NOT_FOUND, PRICE_PATTERN_TAKEN
from droutey.errors.providers import PROVIDER_NOT_FOUND

TAG = Tag("Prices", "Prices per model for each provider, used to estimate what requests cost.")

ProviderId = Annotated[UUID, Path(description="The provider's id.")]
PriceId = Annotated[UUID, Path(description="The price's id.")]
ModelName = Annotated[str, Query(min_length=1, description="The model name to find a price for.")]

LIST = RouteDocs(
    summary="List a provider's prices",
    description="Returns every price of one provider, sorted by model pattern.",
    returns="The provider's prices.",
    errors=(PROVIDER_NOT_FOUND,),
)
CREATE = RouteDocs(
    summary="Create a price",
    description=(
        "Adds a price for one model, or for all models that match a pattern. Each provider can use a "
        "pattern only once.\n\n"
        "Amounts are in USD per million tokens. Send them as strings, not numbers. If a cache price is "
        "`null`, those cache tokens are charged at the input price."
    ),
    returns="The new price.",
    errors=(PROVIDER_NOT_FOUND, PRICE_PATTERN_TAKEN),
)
RESOLVE = RouteDocs(
    summary="Find the price for a model",
    description=(
        "Shows which of the provider's prices applies to a model name.\n\n"
        "A pattern equal to the model name wins. Otherwise Droutey looks at patterns that contain `*`, "
        "`?` or `[`. `*` matches any text, `?` matches one character and `[...]` matches one character "
        "from a set. Matching is case-sensitive. The longest matching pattern wins. If two are equally "
        "long, the one that sorts first wins."
    ),
    returns="The model name and its price, or `null` if no pattern matches.",
    errors=(PROVIDER_NOT_FOUND,),
)
UPDATE = RouteDocs(
    summary="Update a price",
    description=(
        "Changes the fields you send. Send `null` to remove a cache price. `model_pattern`, "
        "`input_per_mtok` and `output_per_mtok` cannot be `null`."
    ),
    returns="The updated price.",
    errors=(PRICE_NOT_FOUND, PRICE_PATTERN_TAKEN),
)
DELETE = RouteDocs(
    summary="Delete a price",
    description=(
        "Permanently deletes a price.\n\n"
        "If no other pattern matches a model, its cost is unknown. Billable requests for that model are "
        "then refused when the key or provider has a cost limit."
    ),
    returns="The price was deleted.",
    errors=(PRICE_NOT_FOUND,),
)
