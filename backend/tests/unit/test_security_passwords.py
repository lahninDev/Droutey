"""Tests for droutey.security.passwords."""

import logging

import pytest
from argon2 import PasswordHasher

from droutey.security.passwords import hash_password, needs_rehash, verify_password

PASSWORD = "correct horse battery staple"


@pytest.fixture(scope="module")
def password_hash() -> str:
    return hash_password(PASSWORD)


def test_hash_format(password_hash: str) -> None:
    assert password_hash.startswith("$argon2id$")
    parts = password_hash.split("$")
    assert len(parts) == 6
    assert parts[1] == "argon2id"
    assert parts[2] == "v=19"
    assert parts[3] == "m=65536,t=3,p=4"
    assert PASSWORD not in password_hash


def test_verify_correct_password(password_hash: str) -> None:
    assert verify_password(password_hash, PASSWORD)


def test_verify_wrong_password(password_hash: str) -> None:
    assert not verify_password(password_hash, PASSWORD + "!")


@pytest.mark.parametrize(
    "malformed",
    [
        "",
        "not-a-hash",
        "$argon2id$",
        "$argon2id$v=19$m=65536,t=3,p=4$not-base64$not-base64",
        "$2b$12$abcdefghijklmnopqrstuv",
        "$argon2id$v=19$m=65536,t=3,p=4$c2FsdA$",
    ],
)
def test_verify_malformed_hash_returns_false(malformed: str) -> None:
    assert verify_password(malformed, PASSWORD) is False


def test_verify_truncated_hash_returns_false(password_hash: str) -> None:
    assert verify_password(password_hash[:-5], PASSWORD) is False


def test_hashes_are_salted() -> None:
    first = hash_password(PASSWORD)
    second = hash_password(PASSWORD)
    assert first != second
    assert verify_password(first, PASSWORD)
    assert verify_password(second, PASSWORD)


def test_needs_rehash_is_false_for_current_parameters(password_hash: str) -> None:
    assert needs_rehash(password_hash) is False


def test_needs_rehash_is_true_for_weaker_parameters() -> None:
    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    old_hash = weak.hash(PASSWORD)
    assert verify_password(old_hash, PASSWORD)
    assert needs_rehash(old_hash) is True


def test_needs_rehash_is_true_for_malformed_hash() -> None:
    assert needs_rehash("not-a-hash") is True


def test_password_is_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    password_hash = hash_password(PASSWORD)
    verify_password(password_hash, PASSWORD)
    assert PASSWORD not in caplog.text
