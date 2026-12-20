import json
import logging

import pytest

from droutey.logging import REDACTED, JsonFormatter, RedactingFilter, configure_logging, redact

LOCAL_KEY = "drt_" + "A" * 43
SAMPLES = [
    LOCAL_KEY,
    "sk-proj-abcdefghijklmnop",
    "sk-ant-api03-abcdefghijklmnop",
    "Bearer abc.def-ghi_jkl",
]


@pytest.mark.parametrize("secret", SAMPLES)
def test_redact_patterns(secret: str) -> None:
    out = redact(f"before {secret} after")
    assert secret not in out
    assert out == f"before {REDACTED} after"


def test_short_prefix_not_redacted() -> None:
    # A 12-char display prefix like "drt_8kQ2xYz1" is fine to log.
    assert redact("key drt_8kQ2") == "key drt_8kQ2"


def _record(msg: str, *args: object, **extra: object) -> logging.LogRecord:
    record = logging.LogRecord("droutey.test", logging.INFO, __file__, 1, msg, args, None)
    for k, v in extra.items():
        setattr(record, k, v)
    return record


def test_json_formatter_redacts_message_args_and_extras() -> None:
    record = _record("key %s used", LOCAL_KEY, key_name="hermes", header="Bearer sk-proj-abcdefghijk")
    line = JsonFormatter().format(record)
    payload = json.loads(line)
    assert payload["message"] == f"key {REDACTED} used"
    assert payload["key_name"] == "hermes"
    assert payload["header"] == REDACTED
    assert payload["level"] == "INFO"
    assert payload["logger"] == "droutey.test"
    assert LOCAL_KEY not in line


def test_json_formatter_redacts_exceptions() -> None:
    try:
        raise ValueError(f"bad key {LOCAL_KEY}")
    except ValueError:
        import sys

        record = logging.LogRecord("x", logging.ERROR, __file__, 1, "failed", None, sys.exc_info())
    line = JsonFormatter().format(record)
    assert LOCAL_KEY not in line
    assert "ValueError" in json.loads(line)["exc"]


def test_redacting_filter_rewrites_record() -> None:
    record = _record("token %s", LOCAL_KEY)
    assert RedactingFilter().filter(record) is True
    assert record.getMessage() == f"token {REDACTED}"


def test_configure_logging_is_idempotent_and_quiets_httpx() -> None:
    root = logging.getLogger()
    configure_logging("INFO")
    count = len(root.handlers)
    configure_logging("DEBUG")
    assert len(root.handlers) == count
    assert root.level == logging.DEBUG
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING
