"""Admin password hashing with argon2id (SECURITY §4, ADR-008).

Pure helpers: no I/O and no logging of inputs.
"""

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_hasher = PasswordHasher()


def hash_password(pw: str) -> str:
    """Return an argon2id encoded hash of ``pw`` using argon2-cffi defaults."""
    return _hasher.hash(pw)


def verify_password(hash: str, pw: str) -> bool:
    """Return whether ``pw`` matches ``hash``; malformed hashes and mismatches yield ``False``."""
    try:
        return _hasher.verify(hash, pw)
    except (InvalidHashError, VerificationError):
        return False


def needs_rehash(hash: str) -> bool:
    """Return whether ``hash`` was produced with different parameters; unparseable hashes need one."""
    try:
        return _hasher.check_needs_rehash(hash)
    except InvalidHashError:
        return True
