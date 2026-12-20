"""Tests for droutey.security.keys."""

import hashlib
import re

import pytest

from droutey.security.keys import (
    LOCAL_KEY_PREFIX,
    generate_local_key,
    hash_secret,
    key_prefix,
    looks_like_local_key,
)

LOCAL_KEY_RE = re.compile(r"^drt_[A-Za-z0-9_-]{43}$")


def test_generate_local_key_format() -> None:
    key = generate_local_key()
    assert len(key) == 47
    assert key.startswith(LOCAL_KEY_PREFIX)
    assert LOCAL_KEY_RE.fullmatch(key)


def test_thousand_generated_keys_are_unique_and_well_formed() -> None:
    keys = {generate_local_key() for _ in range(1000)}
    assert len(keys) == 1000
    assert all(LOCAL_KEY_RE.fullmatch(key) for key in keys)


def test_hash_secret_is_hex_sha256() -> None:
    value = "drt_test-value"
    digest = hash_secret(value)
    assert digest == hashlib.sha256(value.encode()).hexdigest()
    assert re.fullmatch(r"[0-9a-f]{64}", digest)


def test_hash_secret_is_deterministic_and_distinguishes_inputs() -> None:
    assert hash_secret("a") == hash_secret("a")
    assert hash_secret("a") != hash_secret("b")


def test_hash_secret_hides_the_secret() -> None:
    key = generate_local_key()
    assert key not in hash_secret(key)


def test_key_prefix_is_first_twelve_characters() -> None:
    key = generate_local_key()
    prefix = key_prefix(key)
    assert prefix == key[:12]
    assert len(prefix) == 12
    assert prefix.startswith(LOCAL_KEY_PREFIX)


def test_key_prefix_of_short_value_is_the_value() -> None:
    assert key_prefix("drt_abc") == "drt_abc"


def test_looks_like_local_key_accepts_generated_keys() -> None:
    assert looks_like_local_key(generate_local_key())


def test_looks_like_local_key_accepts_every_urlsafe_character() -> None:
    assert looks_like_local_key("drt_" + "A" * 43)
    assert looks_like_local_key("drt_" + "aA0_-" * 8 + "abc")


@pytest.mark.parametrize(
    "value",
    [
        "",
        "drt_",
        "drt_" + "a" * 42,
        "drt_" + "a" * 44,
        "drt_" + "!" * 43,
        "DRT_" + "a" * 43,
        "sk-" + "a" * 43,
        "a" * 47,
        " drt_" + "a" * 43,
        "drt_" + "a" * 43 + "\n",
        "drt_" + "a" * 42 + ".",
    ],
)
def test_looks_like_local_key_rejects_malformed_values(value: str) -> None:
    assert not looks_like_local_key(value)
