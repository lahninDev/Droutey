"""Incremental Server-Sent Events parser (docs/ARCHITECTURE.md §7.3)."""

from droutey.providers.base import SSEEvent


class SSEParser:
    """Split an SSE byte stream into events without buffering beyond a single event."""

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._raw = bytearray()
        self._event: str | None = None
        self._data_lines: list[str] = []
        self._has_lines = False

    def feed(self, chunk: bytes) -> list[SSEEvent]:
        events: list[SSEEvent] = []
        if chunk:
            self._buffer.extend(chunk)
        start = 0
        while True:
            newline = self._buffer.find(b"\n", start)
            if newline == -1:
                break
            raw_line = bytes(self._buffer[start : newline + 1])
            start = newline + 1
            content = raw_line[:-1]
            if content.endswith(b"\r"):
                content = content[:-1]
            if not content:
                if self._has_lines:
                    events.append(
                        SSEEvent(
                            raw=bytes(self._raw) + raw_line,
                            event=self._event,
                            data="\n".join(self._data_lines),
                        )
                    )
                self._reset()
            else:
                self._has_lines = True
                self._raw.extend(raw_line)
                self._handle_line(content)
        if start:
            del self._buffer[:start]
        return events

    def flush(self) -> bytes:
        remainder = bytes(self._raw) + bytes(self._buffer)
        self._buffer.clear()
        self._reset()
        return remainder

    def _handle_line(self, content: bytes) -> None:
        if content.startswith(b":"):
            return
        field, separator, value = content.partition(b":")
        if not separator:
            value = b""
        if value.startswith(b" "):
            value = value[1:]
        if field == b"data":
            self._data_lines.append(value.decode("utf-8", errors="replace"))
        elif field == b"event":
            self._event = value.decode("utf-8", errors="replace")

    def _reset(self) -> None:
        self._raw.clear()
        self._event = None
        self._data_lines.clear()
        self._has_lines = False
