"""SQL and database checks stay inside ``droutey/db`` (ADR-035).

ruff's TID251 rule bans importing SQLAlchemy's statement builders elsewhere. These tests cover what an
import check cannot see: running SQL through a session, building it from a model's table, and dialect checks.
"""

import ast
from pathlib import Path

import pytest

import droutey

SOURCE = Path(droutey.__file__).parent
DB = SOURCE / "db"

# Methods of a session, connection or engine that send SQL. add, delete, flush, commit and rollback are the
# unit of work, which belongs to the caller.
SQL_METHODS = {
    "exec_driver_sql",
    "execute",
    "get_one",
    "merge",
    "refresh",
    "scalar",
    "scalars",
    "stream_scalars",
}
DATABASE_ATTRIBUTES = {"__table__", "dialect", "get_backend_name", "get_bind"}


def _violations(source: str) -> list[str]:
    tree = ast.parse(source)
    models = {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "droutey.db.models"
        for alias in node.names
    }
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in DATABASE_ATTRIBUTES:
            found.append(f"line {node.lineno}: {node.attr}")
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        method = node.func.attr
        receiver = ast.unparse(node.func.value)
        first = node.args[0] if node.args else None
        # session.get(Model, id) is a SELECT; dict.get() and httpx's get() are not.
        loads_by_id = method in {"get", "stream"} and (
            "session" in receiver or (isinstance(first, ast.Name) and first.id in models)
        )
        if method in SQL_METHODS or loads_by_id:
            found.append(f"line {node.lineno}: {receiver}.{method}()")
    return found


def _modules(root: Path) -> list[Path]:
    return sorted(root.rglob("*.py"))


def test_only_db_runs_sql_or_checks_the_dialect() -> None:
    violations = [
        f"{path.relative_to(SOURCE)} {violation}"
        for path in _modules(SOURCE)
        if not path.is_relative_to(DB)
        for violation in _violations(path.read_text())
    ]
    assert violations == []


@pytest.mark.parametrize(
    "line",
    [
        "await session.execute(statement)",
        "await db_session.scalars(statement)",
        "await session.get(anything, 1)",
        "await db.get(Provider, provider_id)",
        "connection.exec_driver_sql('SELECT 1')",
        "statement = Provider.__table__.delete()",
        "sqlite = session.get_bind().dialect.name == 'sqlite'",
    ],
)
def test_the_check_catches_sql_outside_db(line: str) -> None:
    source = f"from droutey.db.models import Provider\n\nasync def f():\n    {line}\n"
    assert _violations(source)


def test_the_check_allows_the_unit_of_work_and_other_getters() -> None:
    source = "async def f():\n    session.add(row)\n    await session.flush()\n    await http.get(url)\n"
    assert _violations(source) == []


def test_db_does_not_commit_or_import_the_layers_above_it() -> None:
    problems: list[str] = []
    for path in _modules(DB):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Attribute) and node.attr in {"commit", "begin", "begin_nested"}:
                problems.append(f"{path.name}:{node.lineno} {node.attr}")
            names: list[str] = []
            if isinstance(node, ast.ImportFrom):
                names = [f"{node.module}.{alias.name}" for alias in node.names]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            problems += [
                f"{path.name}:{node.lineno} imports {name}"
                for name in names
                if name.startswith(("droutey.services", "droutey.proxy", "droutey.api"))
            ]
    assert problems == []
