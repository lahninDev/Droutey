"""The ``droutey`` command-line interface.

Subcommands are added by tasks: set-password (T-201), proxy suspend|resume|status (T-202).
"""

import argparse
import json
import sys
from collections.abc import Sequence

from cryptography.fernet import Fernet


def _generate_encryption_key(_: argparse.Namespace) -> int:
    print(Fernet.generate_key().decode())
    return 0


def _openapi(_: argparse.Namespace) -> int:
    # Schema generation needs no real database or key, so build the app with throwaway settings.
    from droutey.config import Settings
    from droutey.main import create_app

    settings = Settings(
        database_url="postgresql+asyncpg://openapi:openapi@localhost/openapi",  # type: ignore[arg-type]
        encryption_key=Fernet.generate_key().decode(),  # type: ignore[arg-type]
        log_level="WARNING",
    )
    print(json.dumps(create_app(settings).openapi(), indent=2, sort_keys=True))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="droutey", description="Droutey API router")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("generate-encryption-key", help="print a new value for DROUTEY_ENCRYPTION_KEY")
    p.set_defaults(func=_generate_encryption_key)

    p = sub.add_parser("openapi", help="print the admin API OpenAPI schema as JSON")
    p.set_defaults(func=_openapi)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
