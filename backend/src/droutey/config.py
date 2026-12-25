"""All Droutey settings (docs/ARCHITECTURE.md §9).

Every setting the application will ever read is defined here. Do not add settings without coordinator
approval. Read settings through ``get_settings()`` or ``app.state.settings``, never a module-level global.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


def _check_sqlite_url(url: str) -> None:
    """Accept only a plain file path: the instance lock and WAL mode both need a real file (ADR-034)."""
    prefix = "sqlite+aiosqlite:///"
    path = url.removeprefix(prefix)
    if not url.startswith(prefix):
        raise ValueError(
            "SQLite URLs need three slashes plus the path: sqlite+aiosqlite:////absolute/path.db"
        )
    if path in ("", ":memory:") or path.startswith("file:"):
        raise ValueError(
            "SQLite needs a database file path; in-memory databases and file: URIs are unsupported"
        )
    if "?" in path:
        raise ValueError("SQLite URLs must not have query parameters")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DROUTEY_",
        extra="ignore",
        frozen=True,
        # Never echo raw values (database password, encryption key) in validation errors.
        hide_input_in_errors=True,
    )

    # Required
    database_url: SecretStr = Field(
        description="postgresql+asyncpg://user:pass@host:5432/db or sqlite+aiosqlite:////absolute/path.db"
    )
    encryption_key: SecretStr = Field(description="Fernet key used to encrypt upstream credentials")

    # Admin
    admin_password: SecretStr | None = None
    cookie_secure: bool = True
    session_ttl_hours: int = Field(default=12, gt=0)
    admin_max_request_bytes: int = Field(default=65_536, gt=0)

    # Proxy
    max_request_bytes: int = Field(default=20 * 1024 * 1024, gt=0)
    upstream_connect_timeout: float = Field(default=10.0, gt=0)
    upstream_read_timeout: float = Field(default=300.0, gt=0)
    max_request_seconds: int = Field(default=900, gt=0)

    # Operations
    log_retention_days: int = Field(default=30, gt=0)
    # Revoked keys are deleted this many days after revocation (0 = keep forever). ADR-030.
    revoked_key_retention_days: int = Field(default=30, ge=0)
    log_level: LogLevel = "INFO"
    public_base_url: str | None = None
    enable_api_docs: bool = False
    static_dir: Path = Path("/app/static")

    @field_validator("database_url")
    @classmethod
    def _check_database_url(cls, value: SecretStr) -> SecretStr:
        url = value.get_secret_value()
        if url.startswith("sqlite+aiosqlite:"):
            _check_sqlite_url(url)
        elif not url.startswith("postgresql+asyncpg://"):
            raise ValueError("must start with postgresql+asyncpg:// or sqlite+aiosqlite:///")
        return value

    @field_validator("encryption_key")
    @classmethod
    def _check_encryption_key(cls, value: SecretStr) -> SecretStr:
        try:
            Fernet(value.get_secret_value().encode())
        except (ValueError, TypeError):
            raise ValueError(
                "must be a Fernet key (32 url-safe base64-encoded bytes); "
                "generate one with 'droutey generate-encryption-key'"
            ) from None
        return value

    @field_validator("public_base_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str | None) -> str | None:
        return value.rstrip("/") if value else value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Settings loaded from the environment, cached for the process lifetime."""
    return Settings()  # required fields come from the environment
