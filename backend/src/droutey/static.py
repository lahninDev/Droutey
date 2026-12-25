"""Serves the built admin UI."""

from fastapi import Response
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from starlette.types import Scope

_SPA_EXCLUDED_SEGMENTS = frozenset({"api", "v1", "healthz", "readyz"})
_IMMUTABLE_CACHE = "public, max-age=31536000, immutable"


def _accepts_gzip(scope: Scope) -> bool:
    for name, value in scope.get("headers", []):
        if name != b"accept-encoding":
            continue
        for part in value.decode("latin-1").lower().split(","):
            token, _, params = part.strip().partition(";")
            if token.strip() in ("gzip", "*"):
                quality = params.strip()
                return not (quality.startswith("q=") and quality[2:].strip() in ("0", "0.0", "0.00", "0.000"))
    return False


class SPAStaticFiles(StaticFiles):
    """Serve built assets, falling back to index.html for client-side routes (ARCHITECTURE §11.2).

    Static files only (never ``/v1`` or ``/api``): a precompressed ``<file>.gz`` written at build time is
    served when the client accepts gzip; content-hashed ``assets/`` are cacheable for a year, everything
    else (index.html) must be revalidated.
    """

    async def get_response(self, path: str, scope: Scope) -> Response:
        first_segment = path.lstrip("/").split("/", 1)[0]
        if first_segment in _SPA_EXCLUDED_SEGMENTS:
            raise HTTPException(status_code=404)
        if scope["method"] not in ("GET", "HEAD"):
            return await super().get_response(path, scope)
        served = path
        try:
            response = await self._maybe_gzip(path, scope)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            served = "index.html"
            response = await self._maybe_gzip(served, scope)
        is_asset = served.lstrip("/").startswith("assets/")
        response.headers["cache-control"] = _IMMUTABLE_CACHE if is_asset else "no-cache"
        return response

    async def _maybe_gzip(self, path: str, scope: Scope) -> Response:
        original = await super().get_response(path, scope)
        if original.status_code != 200 or not _accepts_gzip(scope) or path.endswith(".gz"):
            if original.status_code == 200:
                original.headers.setdefault("vary", "Accept-Encoding")
            return original
        try:
            compressed = await super().get_response(path + ".gz", scope)
        except HTTPException:
            original.headers.setdefault("vary", "Accept-Encoding")
            return original
        if compressed.status_code != 200:
            return original
        compressed.headers["content-type"] = original.headers.get("content-type", "application/octet-stream")
        compressed.headers["content-encoding"] = "gzip"
        compressed.headers["vary"] = "Accept-Encoding"
        return compressed
