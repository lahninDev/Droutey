"""Tests for droutey.security.crypto."""

import pytest
from cryptography.fernet import Fernet

from droutey.security.crypto import CredentialCipher, CredentialDecryptionError, credential_hint

SECRET = "sk-test-0123456789abcdef"


def make_cipher() -> CredentialCipher:
    return CredentialCipher(Fernet.generate_key().decode())


def test_encrypt_decrypt_round_trip() -> None:
    cipher = make_cipher()
    token = cipher.encrypt(SECRET)
    assert token != SECRET
    assert cipher.decrypt(token) == SECRET


def test_encryption_is_randomized() -> None:
    cipher = make_cipher()
    assert cipher.encrypt(SECRET) != cipher.encrypt(SECRET)


@pytest.mark.parametrize("plaintext", ["", "x", "ключ-🔑", SECRET])
def test_round_trip_various_plaintexts(plaintext: str) -> None:
    cipher = make_cipher()
    assert cipher.decrypt(cipher.encrypt(plaintext)) == plaintext


def test_wrong_key_raises_credential_decryption_error() -> None:
    token = make_cipher().encrypt(SECRET)
    with pytest.raises(CredentialDecryptionError):
        make_cipher().decrypt(token)


def test_tampered_token_fails() -> None:
    cipher = make_cipher()
    token = cipher.encrypt(SECRET)
    index = len(token) // 2
    replacement = "A" if token[index] != "A" else "B"
    tampered = token[:index] + replacement + token[index + 1 :]
    assert tampered != token
    with pytest.raises(CredentialDecryptionError):
        cipher.decrypt(tampered)


@pytest.mark.parametrize("token", ["", "not-a-token", "gAAAAA", "é" * 32, "\ud800"])
def test_malformed_token_fails(token: str) -> None:
    with pytest.raises(CredentialDecryptionError):
        make_cipher().decrypt(token)


def test_error_does_not_leak_secrets() -> None:
    key = Fernet.generate_key().decode()
    token = CredentialCipher(key).encrypt(SECRET)
    with pytest.raises(CredentialDecryptionError) as excinfo:
        CredentialCipher(Fernet.generate_key().decode()).decrypt(token)
    message = str(excinfo.value)
    assert SECRET not in message
    assert token not in message
    assert key not in message
    assert excinfo.value.__cause__ is None


@pytest.mark.parametrize("plaintext", ["", "short", "12345678901"])
def test_short_credentials_have_no_suffix_hint(plaintext: str) -> None:
    assert credential_hint(plaintext) == "…"


@pytest.mark.parametrize(
    ("plaintext", "expected"),
    [
        ("123456789012", "…9012"),
        ("sk-abcdefghijklmnop", "…mnop"),
        (SECRET, "…" + SECRET[-4:]),
    ],
)
def test_long_credentials_hint_has_last_four(plaintext: str, expected: str) -> None:
    assert credential_hint(plaintext) == expected


def test_hint_never_contains_the_full_secret() -> None:
    hint = credential_hint(SECRET)
    assert SECRET not in hint
    assert len(hint) == 5
