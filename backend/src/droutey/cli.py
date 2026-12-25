"""The ``droutey`` command-line interface.

Subcommands are added by tasks: set-password (T-201), proxy suspend|resume|status (T-202), update-templates.
"""

import argparse
import asyncio
import getpass
import json
import sys
from collections.abc import Sequence

import httpx
from cryptography.fernet import Fernet

from droutey.config import get_settings
from droutey.db import create_engine_from_settings, session_factory
from droutey.db.models import AuditActor
from droutey.errors import DrouteyError
from droutey.services import auth as auth_service
from droutey.services import settings as settings_service
from droutey.services import template_catalog


def _generate_encryption_key(_: argparse.Namespace) -> int:
    print(Fernet.generate_key().decode())
    return 0


def _read_new_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass("New admin password: ")
    second = getpass.getpass("Repeat password: ")
    if first != second:
        raise ValueError("passwords do not match")
    return first


async def _apply_password(password: str) -> None:
    settings = get_settings()
    engine = create_engine_from_settings(settings)
    try:
        factory = session_factory(engine)
        async with factory() as session:
            await auth_service.set_password(session, password, actor=AuditActor.CLI)
            await auth_service.delete_other_sessions(session)
            await session.commit()
    finally:
        await engine.dispose()


def _set_password(args: argparse.Namespace) -> int:
    try:
        password = _read_new_password(bool(args.stdin))
        asyncio.run(_apply_password(password))
    except (DrouteyError, ValueError) as exc:
        message = exc.message if isinstance(exc, DrouteyError) else str(exc)
        print(f"error: {message}", file=sys.stderr)
        return 1
    return 0


async def _apply_proxy_enabled(enabled: bool) -> None:
    settings = get_settings()
    engine = create_engine_from_settings(settings)
    try:
        factory = session_factory(engine)
        async with factory() as session:
            await settings_service.set_proxy_enabled(session, enabled, actor=AuditActor.CLI)
            await session.commit()
    finally:
        await engine.dispose()


async def _read_proxy_enabled() -> bool:
    settings = get_settings()
    engine = create_engine_from_settings(settings)
    try:
        factory = session_factory(engine)
        async with factory() as session:
            row = await settings_service.get_settings_row(session)
            return row.proxy_enabled
    finally:
        await engine.dispose()


def _change_proxy(enabled: bool) -> int:
    try:
        asyncio.run(_apply_proxy_enabled(enabled))
    except DrouteyError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 1
    return 0


def _proxy_suspend(_: argparse.Namespace) -> int:
    return _change_proxy(False)


def _proxy_resume(_: argparse.Namespace) -> int:
    return _change_proxy(True)


def _proxy_status(_: argparse.Namespace) -> int:
    try:
        enabled = asyncio.run(_read_proxy_enabled())
    except DrouteyError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 1
    print("enabled" if enabled else "suspended")
    return 0


async def _apply_update_templates() -> template_catalog.CatalogData:
    settings = get_settings()
    engine = create_engine_from_settings(settings)
    try:
        async with httpx.AsyncClient() as client:
            catalog = await template_catalog.fetch_catalog(client)
        factory = session_factory(engine)
        async with factory() as session:
            await template_catalog.save_catalog(session, catalog, actor=AuditActor.CLI)
            await session.commit()
        return catalog
    finally:
        await engine.dispose()


def _update_templates(_: argparse.Namespace) -> int:
    try:
        catalog = asyncio.run(_apply_update_templates())
    except DrouteyError as exc:
        print(f"error: {exc.message}", file=sys.stderr)
        return 1
    model_count = sum(len(provider.models) for provider in catalog.providers)
    print(
        f"updated {len(catalog.providers)} provider templates / {model_count} models "
        f"(snapshot {catalog.snapshot_date})"
    )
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

    p = sub.add_parser("set-password", help="set the admin password")
    p.add_argument("--stdin", action="store_true", help="read the password from standard input")
    p.set_defaults(func=_set_password)

    p = sub.add_parser(
        "update-templates", help="refresh provider/model templates from OpenCode's models.dev catalog"
    )
    p.set_defaults(func=_update_templates)

    p = sub.add_parser("proxy", help="inspect or change the global kill switch")
    proxy_sub = p.add_subparsers(dest="proxy_command", required=True)
    p_suspend = proxy_sub.add_parser("suspend", help="reject all proxy requests")
    p_suspend.set_defaults(func=_proxy_suspend)
    p_resume = proxy_sub.add_parser("resume", help="allow proxy requests again")
    p_resume.set_defaults(func=_proxy_resume)
    p_status = proxy_sub.add_parser("status", help="print whether the proxy is enabled")
    p_status.set_defaults(func=_proxy_status)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    sys.exit(main())
