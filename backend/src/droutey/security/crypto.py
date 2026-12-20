"""Upstream credential encryption at rest (SECURITY §2, ADR-007).

Pure helpers: no I/O, no logging, and error messages never contain the key, the token or the plaintext.
"""

from cryptography.fernet import Fernet, InvalidToken


class CredentialDecryptionError(Exception):
    """Raised when a credential token cannot be decrypted with the configured key."""


class CredentialCipher:
    """Encrypts and decrypts upstream credentials with Fernet."""

    def __init__(self, key: str) -> None:
        self._fernet = Fernet(key.encode())

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except (InvalidToken, UnicodeError):
            raise CredentialDecryptionError("credential decryption failed") from None


def credential_hint(plaintext: str) -> str:
    """Return the clear-text hint stored for a credential: ``…`` plus its last four characters."""
    if len(plaintext) < 12:
        return "…"
    return "…" + plaintext[-4:]
