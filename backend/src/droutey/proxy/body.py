"""Limited proxy request body reading (docs/ARCHITECTURE.md §4.2 step 1, SECURITY §8)."""

from contextlib import aclosing

from fastapi import Request

from droutey.errors import DrouteyError, ErrorCode


async def read_limited_body(request: Request, max_bytes: int) -> bytes:
    """Read the request body, rejecting it when ``Content-Length`` or the stream exceeds ``max_bytes``."""
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared = int(content_length)
        except ValueError:
            declared = 0
        if declared > max_bytes:
            raise DrouteyError(ErrorCode.REQUEST_TOO_LARGE, "Request body too large.")

    chunks: list[bytes] = []
    total = 0
    async with aclosing(request.stream()) as stream:
        async for chunk in stream:
            total += len(chunk)
            if total > max_bytes:
                raise DrouteyError(ErrorCode.REQUEST_TOO_LARGE, "Request body too large.")
            chunks.append(chunk)
    return b"".join(chunks)
