"""Authentication request and response models."""

from typing import Self

from pydantic import (
    BaseModel,
    Field,
)

from droutey.api.schemas import RequestModel, UtcTimestamp
from droutey.db.models import (
    AdminSession,
)


class LoginRequest(RequestModel):
    password: str = Field(description="The admin password.")


class PasswordChangeRequest(RequestModel):
    current_password: str = Field(description="The password in use now.")
    new_password: str = Field(
        min_length=12, max_length=256, description="The new password, 12 to 256 characters."
    )


class SessionOut(BaseModel):
    expires_at: UtcTimestamp = Field(
        description="When the session ends.", examples=["2026-12-17T22:30:00.000Z"]
    )

    @classmethod
    def from_model(cls, admin_session: AdminSession) -> Self:
        return cls(expires_at=admin_session.expires_at)
