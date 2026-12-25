import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from droutey.config import Settings, get_settings
from tests.conftest import make_settings


def test_defaults_match_architecture_doc() -> None:
    s = make_settings(cookie_secure=True, log_level="INFO")
    assert s.cookie_secure is True
    assert s.session_ttl_hours == 12
    assert s.max_request_bytes == 20 * 1024 * 1024
    assert s.admin_max_request_bytes == 65_536
    assert s.upstream_connect_timeout == 10
    assert s.upstream_read_timeout == 300
    assert s.max_request_seconds == 900
    assert s.log_retention_days == 30
    assert s.enable_api_docs is False
    assert s.admin_password is None
    assert str(s.static_dir) == "/app/static"


def test_required_settings_missing() -> None:
    with pytest.raises(ValidationError) as exc_info:
        Settings()  # type: ignore[call-arg]
    missing = {e["loc"][0] for e in exc_info.value.errors()}
    assert missing == {"database_url", "encryption_key"}


def test_reads_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("DROUTEY_DATABASE_URL", "postgresql+asyncpg://u:p@db:5432/droutey")
    monkeypatch.setenv("DROUTEY_ENCRYPTION_KEY", key)
    monkeypatch.setenv("DROUTEY_MAX_REQUEST_SECONDS", "60")
    s = get_settings()
    assert s.max_request_seconds == 60
    assert s.encryption_key.get_secret_value() == key
    assert get_settings() is s  # cached


def test_invalid_encryption_key_is_not_echoed() -> None:
    secret_garbage = "not-a-fernet-key-but-maybe-a-secret"
    with pytest.raises(ValidationError) as exc_info:
        make_settings(encryption_key=secret_garbage)
    assert secret_garbage not in str(exc_info.value)
    assert "generate-encryption-key" in str(exc_info.value)


def test_database_url_must_use_asyncpg_and_is_not_echoed() -> None:
    url = "postgresql://user:hunter2@db/droutey"
    with pytest.raises(ValidationError) as exc_info:
        make_settings(database_url=url)
    assert "hunter2" not in str(exc_info.value)


@pytest.mark.parametrize("path", ["/data/droutey.db", "droutey.db", "/data/with space.db"])
def test_sqlite_file_urls_are_accepted(path: str) -> None:
    url = f"sqlite+aiosqlite:///{path}"
    assert make_settings(database_url=url).database_url.get_secret_value() == url


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("sqlite+aiosqlite://", "three slashes"),
        ("sqlite+aiosqlite://data/droutey.db", "three slashes"),
        ("sqlite+aiosqlite:///", "in-memory"),
        ("sqlite+aiosqlite:///:memory:", "in-memory"),
        ("sqlite+aiosqlite:///file::memory:?cache=shared&uri=true", "in-memory"),
        ("sqlite+aiosqlite:///file:/data/droutey.db", "file: URIs"),
        ("sqlite+aiosqlite:////data/droutey.db?mode=memory&uri=true", "query parameters"),
        ("sqlite:////data/droutey.db", "must start with"),
        ("sqlite+pysqlite:////data/droutey.db", "must start with"),
    ],
)
def test_unsupported_sqlite_urls_are_rejected(url: str, message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        make_settings(database_url=url)


def test_secrets_hidden_in_repr() -> None:
    s = make_settings(admin_password="correct-horse-battery")
    text = repr(s)
    assert "correct-horse-battery" not in text
    assert s.encryption_key.get_secret_value() not in text
    assert "droutey:droutey@" not in text


def test_public_base_url_trailing_slash_stripped() -> None:
    assert make_settings(public_base_url="http://droutey:8000/").public_base_url == "http://droutey:8000"


@pytest.mark.parametrize("field", ["session_ttl_hours", "max_request_bytes", "max_request_seconds"])
def test_positive_limits(field: str) -> None:
    with pytest.raises(ValidationError):
        make_settings(**{field: 0})
