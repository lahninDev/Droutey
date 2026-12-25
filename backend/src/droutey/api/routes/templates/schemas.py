"""Provider and model template request and response models."""

from pydantic import (
    BaseModel,
    Field,
)

from droutey.api.schemas import MoneyOut
from droutey.db.models import (
    ProviderKind,
)


class ModelTemplateOut(BaseModel):
    id: str = Field(description="The model's id in the catalog.", examples=["claude-sonnet-5-6"])
    name: str = Field(description="Display name of the model.", examples=["Claude Sonnet 5.6"])
    input_per_mtok: MoneyOut = Field(description="USD per million input tokens.", examples=["3.000000"])
    output_per_mtok: MoneyOut = Field(description="USD per million output tokens.", examples=["15.000000"])
    cache_read_per_mtok: MoneyOut | None = Field(
        description="USD per million tokens read from cache. `null` means the catalog gives none.",
        examples=["0.300000"],
    )
    cache_write_per_mtok: MoneyOut | None = Field(
        description="USD per million tokens written to cache. `null` means the catalog gives none.",
        examples=["3.750000"],
    )
    context_window: int | None = Field(
        description="Context size in tokens. `null` means the catalog gives none.", examples=[200000]
    )
    max_output_tokens: int | None = Field(
        description="Most tokens in one response. `null` means the catalog gives none.", examples=[64000]
    )


class ProviderTemplateOut(BaseModel):
    id: str = Field(description="The template's id.", examples=["anthropic"])
    name: str = Field(description="Display name of the provider.", examples=["Anthropic"])
    kind: ProviderKind = Field(description="Which API style the provider speaks.", examples=["anthropic"])
    base_url: str = Field(
        description="Address of the provider's API.", examples=["https://api.anthropic.com"]
    )
    docs_url: str = Field(
        description="The provider's documentation page.",
        examples=["https://docs.anthropic.com/en/docs/about-claude/models"],
    )
    models: list[ModelTemplateOut] = Field(description="Suggested models for this provider.")


class TemplatesOut(BaseModel):
    source: str = Field(
        description="Name of the catalog the templates come from.", examples=["OpenCode models.dev catalog"]
    )
    source_url: str = Field(description="Address of that catalog.", examples=["https://models.dev/api.json"])
    snapshot_date: str = Field(description="Date of this copy of the catalog.", examples=["2026-12-20"])
    stale_notice: str = Field(
        description="Warning to show with the templates: prices may be out of date or unofficial."
    )
    providers: list[ProviderTemplateOut] = Field(description="The provider templates.")
