"""Adapter registry keyed by provider kind; T-105/T-106 register implementations here."""

from droutey.providers.base import ProviderAdapter, ProviderKind

_ADAPTERS: dict[ProviderKind, ProviderAdapter] = {}


def get_adapter(kind: ProviderKind) -> ProviderAdapter:
    return _ADAPTERS[kind]
