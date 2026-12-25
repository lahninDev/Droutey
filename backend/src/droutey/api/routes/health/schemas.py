"""Health check response model."""

from typing import Literal

from pydantic import BaseModel, Field


class HealthOut(BaseModel):
    status: Literal["ok", "unavailable"] = Field(description="`unavailable` comes with status 503.")
