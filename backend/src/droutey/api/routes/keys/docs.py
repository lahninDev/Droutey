"""API docs for local keys."""

from typing import Annotated
from uuid import UUID

from fastapi import Path, Query

from droutey.api.docs import RouteDocs, Tag
from droutey.db.models import KeyStatus
from droutey.errors.keys import KEY_NAME_TAKEN, KEY_NOT_FOUND, KEY_NOT_REVOKED, KEY_REVOKED
from droutey.errors.providers import PROVIDER_NOT_FOUND

TAG = Tag("Keys", "Local keys that agents use to call the proxy, with their limits and budgets.")

KeyId = Annotated[UUID, Path(description="The key's id.")]
ProviderFilter = Annotated[UUID | None, Query(description="Only keys of this provider.")]
StatusFilter = Annotated[KeyStatus | None, Query(description="Only keys with this status.")]
IncludeRevoked = Annotated[bool, Query(description="Also return revoked keys.")]

LIST = RouteDocs(
    summary="List keys",
    description="Returns every key, sorted by name. Revoked keys are left out unless you ask for them.",
    returns="The matching keys.",
)
CREATE = RouteDocs(
    summary="Create a key",
    description=(
        "Creates an active key for one provider.\n\n"
        "**The response is the only time the full secret is shown.** Droutey stores only a hash of it."
    ),
    returns="The new key and its secret.",
    errors=(PROVIDER_NOT_FOUND, KEY_NAME_TAKEN),
)
PURGE_REVOKED = RouteDocs(
    summary="Delete all revoked keys",
    description=(
        "Permanently deletes every revoked key and its usage totals. Request logs are kept, without the key."
    ),
    returns="How many keys were deleted.",
)
GET = RouteDocs(
    summary="Get a key",
    description="Returns one key, including a revoked one. The secret is never included.",
    returns="The key.",
    errors=(KEY_NOT_FOUND,),
)
UPDATE = RouteDocs(
    summary="Update a key",
    description=(
        "Changes the fields you send. Disabling a key also stops its running requests.\n\n"
        "A revoked key cannot be changed."
    ),
    returns="The updated key.",
    errors=(KEY_NOT_FOUND, KEY_NAME_TAKEN, KEY_REVOKED),
)
REVOKE = RouteDocs(
    summary="Revoke a key",
    description=(
        "Permanently blocks the key and stops its running requests. This cannot be undone.\n\n"
        "Revoking a key again changes nothing."
    ),
    returns="The revoked key.",
    errors=(KEY_NOT_FOUND,),
)
DELETE = RouteDocs(
    summary="Delete a revoked key",
    description=(
        "Permanently deletes a revoked key and its usage totals. Request logs are kept, without the key.\n\n"
        "Revoke an active or disabled key first."
    ),
    returns="The key was deleted.",
    errors=(KEY_NOT_FOUND, KEY_NOT_REVOKED),
)
