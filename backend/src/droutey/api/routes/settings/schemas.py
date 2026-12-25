"""Router settings and audit log request and response models."""

from typing import Any, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    Field,
)

from droutey.api.schemas import RequestModel, UtcTimestamp
from droutey.db.models import (
    AuditEvent,
    RouterSettings,
)


class SettingsUpdate(RequestModel):
    proxy_enabled: bool = Field(
        description="`false` turns the proxy off and stops all running requests. `true` turns it on.",
        examples=[False],
    )


class SettingsOut(BaseModel):
    proxy_enabled: bool = Field(description="Whether the proxy is on.", examples=[True])
    updated_at: UtcTimestamp = Field(
        description="When the settings were last changed.", examples=["2026-12-17T10:30:00.000Z"]
    )
    aborted_requests: int = Field(
        default=0, description="Running requests that this call stopped. Always 0 when reading.", examples=[0]
    )

    @classmethod
    def from_model(cls, row: RouterSettings, *, aborted_requests: int = 0) -> Self:
        return cls(
            proxy_enabled=row.proxy_enabled,
            updated_at=row.updated_at,
            aborted_requests=aborted_requests,
        )


class AuditEventOut(BaseModel):
    id: UUID = Field(description="The event's id.")
    at: UtcTimestamp = Field(description="When it happened.", examples=["2026-12-17T10:30:00.000Z"])
    actor: str = Field(
        description=(
            "Who did it: `admin` (through this API), `cli` (command line) or `system` (Droutey itself, "
            "including failed logins)."
        ),
        examples=["admin"],
    )
    action: str = Field(description="What happened.", examples=["key.created"])
    target_type: str | None = Field(
        description="Kind of thing affected, such as `key`, `provider` or `router`. `null` if none.",
        examples=["key"],
    )
    target_id: UUID | None = Field(
        description="Id of the affected item. `null` when there is no single item."
    )
    details: dict[str, Any] = Field(
        description="Extra facts that depend on the action. Never holds secrets. Can be empty.",
        examples=[{"fields": ["rpm_limit"]}],
    )

    @classmethod
    def from_model(cls, event: AuditEvent) -> Self:
        return cls(
            id=event.id,
            at=event.at,
            actor=str(event.actor),
            action=event.action,
            target_type=event.target_type,
            target_id=event.target_id,
            details=event.details,
        )
