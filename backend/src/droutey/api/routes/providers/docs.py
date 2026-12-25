"""API docs for providers."""

from typing import Annotated
from uuid import UUID

from fastapi import Path

from droutey.api.docs import RouteDocs, Tag
from droutey.errors.providers import PROVIDER_HAS_KEYS, PROVIDER_NAME_TAKEN, PROVIDER_NOT_FOUND

TAG = Tag(
    "Providers",
    "Upstream LLM services that Droutey forwards requests to, with their credentials and budgets.",
)

ProviderId = Annotated[UUID, Path(description="The provider's id.")]

LIST = RouteDocs(
    summary="List providers",
    description="Returns every provider, sorted by name. Disabled providers are included.",
    returns="All providers.",
)
CREATE = RouteDocs(
    summary="Create a provider",
    description=(
        "Adds an upstream service. The credential is stored encrypted and is never returned.\n\n"
        "Droutey does not contact the provider here. Use the test endpoint to check the connection.\n\n"
        "`base_url` must be an `http` or `https` URL with a host. It cannot contain spaces, a user name, "
        "a password, a query or a fragment. Link-local IP addresses are rejected, but local and private "
        "addresses are allowed. Trailing slashes are removed.\n\n"
        "These rules are the same for every kind, but the paths added to `base_url` differ. For `openai`, "
        "Droutey adds paths such as `/models`, so the URL usually ends in `/v1`. For `anthropic`, it adds "
        "paths such as `/v1/models`, so leave `/v1` out."
    ),
    returns="The new provider.",
    errors=(PROVIDER_NAME_TAKEN,),
)
GET = RouteDocs(
    summary="Get a provider",
    description="Returns one provider. The credential is never included, only a short hint.",
    returns="The provider.",
    errors=(PROVIDER_NOT_FOUND,),
)
UPDATE = RouteDocs(
    summary="Update a provider",
    description=(
        "Changes the fields you send. Send `null` to remove a cost limit. `name`, `base_url` and "
        "`enabled` cannot be `null`. The kind cannot be changed.\n\n"
        "Disabling a provider stops its running requests. New requests from its keys are refused until "
        "you enable it again. The keys themselves are not changed."
    ),
    returns="The updated provider.",
    errors=(PROVIDER_NOT_FOUND, PROVIDER_NAME_TAKEN),
)
REPLACE_CREDENTIAL = RouteDocs(
    summary="Replace a provider's credential",
    description=(
        "Stores a new upstream credential in place of the old one. It is stored encrypted and is never "
        "returned.\n\n"
        "The new credential is not checked here. Use the test endpoint to check it."
    ),
    returns="The updated provider.",
    errors=(PROVIDER_NOT_FOUND,),
)
TEST = RouteDocs(
    summary="Test a provider's connection",
    description=(
        "Sends one request for the provider's model list, using the stored credential. It waits up to "
        "10 seconds and does not retry. It also works for a disabled provider.\n\n"
        "A failed test is not an API error. The response has status 200 and `ok` set to `false`."
    ),
    returns="The result of the test.",
    errors=(PROVIDER_NOT_FOUND,),
)
DELETE = RouteDocs(
    summary="Delete a provider",
    description=(
        "Permanently deletes a provider and its model prices. "
        "Request logs are kept, without the provider.\n\n"
        "A provider that still has keys cannot be deleted. Revoked keys count too, so delete them first."
    ),
    returns="The provider was deleted.",
    errors=(PROVIDER_NOT_FOUND, PROVIDER_HAS_KEYS),
)
