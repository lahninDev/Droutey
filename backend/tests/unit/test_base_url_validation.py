"""normalize_base_url: format rules plus the link-local / cloud-metadata guard (pentest P-4)."""

import pytest

from droutey.errors import DrouteyError, ErrorCode
from droutey.services.providers import normalize_base_url


@pytest.mark.parametrize(
    "url",
    [
        "https://api.openai.com/v1",
        "http://127.0.0.1:11434/v1",  # local Ollama (loopback) stays allowed
        "http://192.168.1.50:1234/v1",  # private LAN LLM server stays allowed
        "http://10.0.0.5/v1",
        "http://[::1]:8000/v1",  # IPv6 loopback
        "https://host.internal:8443/openai",
    ],
)
def test_allowed_urls(url: str) -> None:
    assert normalize_base_url(url) == url.rstrip("/")


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data/",  # cloud metadata
        "http://169.254.169.254",
        "https://169.254.0.1/v1",
        "http://[fe80::1]/v1",  # IPv6 link-local
    ],
)
def test_link_local_addresses_are_rejected(url: str) -> None:
    with pytest.raises(DrouteyError) as exc_info:
        normalize_base_url(url)
    assert exc_info.value.code is ErrorCode.VALIDATION_ERROR


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "gopher://127.0.0.1:11211/_",
        "http://user:pass@example.com/v1",
        "ftp://example.com/v1",
        "http://exa mple.com/v1",
        "https://example.com/v1?x=1",
    ],
)
def test_malformed_or_unsafe_urls_are_rejected(url: str) -> None:
    with pytest.raises(DrouteyError) as exc_info:
        normalize_base_url(url)
    assert exc_info.value.code is ErrorCode.VALIDATION_ERROR
