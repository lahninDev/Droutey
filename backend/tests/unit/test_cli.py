import json

import pytest
from cryptography.fernet import Fernet

from droutey.cli import main


def test_generate_encryption_key(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["generate-encryption-key"]) == 0
    key = capsys.readouterr().out.strip()
    Fernet(key.encode())  # raises if invalid


def test_openapi_needs_no_environment(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["openapi"]) == 0
    schema = json.loads(capsys.readouterr().out)
    assert schema["info"]["title"] == "Droutey"
    assert "/healthz" in schema["paths"]


def test_unknown_command_exits() -> None:
    with pytest.raises(SystemExit):
        main(["nope"])
