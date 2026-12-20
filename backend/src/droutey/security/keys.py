"""Local key generation and hashing (SECURITY §3, ADR-006).

Pure helpers: no I/O and no logging of key material.
"""

import hashlib
import re
import secrets

LOCAL_KEY_PREFIX = "drt_"
LOCAL_KEY_PREFIX_LENGTH = 12

_LOCAL_KEY_RE = re.compile(r"drt_[A-Za-z0-9_-]{43}")


def generate_local_key() -> str:
    """Return a new local key: ``drt_`` followed by 256 random bits."""
    return LOCAL_KEY_PREFIX + secrets.token_urlsafe(32)


def hash_secret(value: str) -> str:
    """Return the hex SHA-256 of a local key or session token."""
    return hashlib.sha256(value.encode()).hexdigest()


def key_prefix(key: str) -> str:
    """Return the first 12 characters of a local key, for display."""
    return key[:LOCAL_KEY_PREFIX_LENGTH]


def looks_like_local_key(value: str) -> bool:
    """Return whether ``value`` has the local key shape, before any database access."""
    return _LOCAL_KEY_RE.fullmatch(value) is not None
