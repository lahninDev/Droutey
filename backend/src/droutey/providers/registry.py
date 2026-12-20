"""Adapter registry keyed by provider kind; T-105/T-106 register implementations here."""

from droutey.providers.anthropic import AnthropicAdapter
from droutey.providers.base import ProviderAdapter, ProviderKind
from droutey.providers.openai import OpenAIAdapter

_ADAPTERS: dict[ProviderKind, ProviderAdapter] = {
    "openai": OpenAIAdapter(),
    "anthropic": AnthropicAdapter(),
}


def get_adapter(kind: ProviderKind) -> ProviderAdapter:
    return _ADAPTERS[kind]
