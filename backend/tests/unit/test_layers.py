"""Business and database code does not depend on the HTTP layer (ADR-036)."""

import ast
from pathlib import Path

import droutey

SOURCE = Path(droutey.__file__).parent
HTTP = ("fastapi", "starlette", "droutey.api", "droutey.deps", "droutey.main", "droutey.lifespan")
FORBIDDEN = {
    "services": HTTP,
    "db": HTTP,
    "security": HTTP,
    "providers": HTTP,
    "proxy": ("droutey.api",),
}
# get_session is a FastAPI dependency.
ALLOWED = {("db/engine.py", "fastapi.Request")}


def _imports(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom):
            names |= {f"{node.module}.{alias.name}" for alias in node.names}
        elif isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
    return names


def test_lower_layers_do_not_import_the_http_layer() -> None:
    found = {
        (str(path.relative_to(SOURCE)), name)
        for package, forbidden in FORBIDDEN.items()
        for path in (SOURCE / package).rglob("*.py")
        for name in _imports(path)
        if any(f"{name}.".startswith(f"{module}.") for module in forbidden)
    }
    assert found == ALLOWED
