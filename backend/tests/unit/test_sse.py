import pytest

from droutey.providers.base import SSEEvent
from droutey.providers.sse import SSEParser


def parse(*chunks: bytes) -> tuple[list[SSEEvent], bytes]:
    parser = SSEParser()
    events: list[SSEEvent] = []
    for chunk in chunks:
        events.extend(parser.feed(chunk))
    return events, parser.flush()


@pytest.mark.parametrize(
    ("stream", "expected"),
    [
        (
            b"data: hello\n\n",
            [SSEEvent(raw=b"data: hello\n\n", event=None, data="hello")],
        ),
        (
            b"data: hello\r\n\r\n",
            [SSEEvent(raw=b"data: hello\r\n\r\n", event=None, data="hello")],
        ),
        (
            b"event: message\ndata: hello\n\n",
            [SSEEvent(raw=b"event: message\ndata: hello\n\n", event="message", data="hello")],
        ),
        (
            b"event: message\r\ndata: hello\r\n\r\n",
            [SSEEvent(raw=b"event: message\r\ndata: hello\r\n\r\n", event="message", data="hello")],
        ),
        (
            b"data: one\ndata: two\ndata: three\n\n",
            [SSEEvent(raw=b"data: one\ndata: two\ndata: three\n\n", event=None, data="one\ntwo\nthree")],
        ),
        (
            b"data: one\r\ndata: two\r\ndata: three\r\n\r\n",
            [
                SSEEvent(
                    raw=b"data: one\r\ndata: two\r\ndata: three\r\n\r\n",
                    event=None,
                    data="one\ntwo\nthree",
                )
            ],
        ),
        (
            b"data:no-space\ndata: one-space\ndata:  two-spaces\n\n",
            [
                SSEEvent(
                    raw=b"data:no-space\ndata: one-space\ndata:  two-spaces\n\n",
                    event=None,
                    data="no-space\none-space\n two-spaces",
                )
            ],
        ),
        (
            b"data:\ndata\n\n",
            [SSEEvent(raw=b"data:\ndata\n\n", event=None, data="\n")],
        ),
        (
            b": keepalive\n\n",
            [SSEEvent(raw=b": keepalive\n\n", event=None, data="")],
        ),
        (
            b": comment\nevent: ping\ndata: payload\n\n",
            [
                SSEEvent(
                    raw=b": comment\nevent: ping\ndata: payload\n\n",
                    event="ping",
                    data="payload",
                )
            ],
        ),
        (
            b'id: 42\nretry: 1000\nevent: custom\ndata: {"a": 1}\n\n',
            [
                SSEEvent(
                    raw=b'id: 42\nretry: 1000\nevent: custom\ndata: {"a": 1}\n\n',
                    event="custom",
                    data='{"a": 1}',
                )
            ],
        ),
        (
            b"data: first\nevent: first-event\n\ndata: second\n\n",
            [
                SSEEvent(raw=b"data: first\nevent: first-event\n\n", event="first-event", data="first"),
                SSEEvent(raw=b"data: second\n\n", event=None, data="second"),
            ],
        ),
        (
            b"event: one\nevent: two\ndata: x\n\n",
            [SSEEvent(raw=b"event: one\nevent: two\ndata: x\n\n", event="two", data="x")],
        ),
        (
            b"data: mixed\r\ndata: endings\n\n",
            [SSEEvent(raw=b"data: mixed\r\ndata: endings\n\n", event=None, data="mixed\nendings")],
        ),
        (
            b"data: unicode caf\xc3\xa9 \xe2\x9c\x93\n\n",
            [
                SSEEvent(
                    raw=b"data: unicode caf\xc3\xa9 \xe2\x9c\x93\n\n",
                    event=None,
                    data="unicode café ✓",
                )
            ],
        ),
    ],
)
def test_parse_events(stream: bytes, expected: list[SSEEvent]) -> None:
    events, remainder = parse(stream)
    assert events == expected
    assert remainder == b""


def test_lf_and_crlf_streams_have_identical_events() -> None:
    lf = (
        b": keepalive\n\n"
        b'event: message_start\ndata: {"type":"message_start"}\n\n'
        b"event: content_block_delta\n"
        b'data: {"type":"content_block_delta",\n'
        b'data:  "delta":{"text":"hi"}}\n\n'
        b'event: message_stop\ndata: {"type":"message_stop"}\n\n'
    )
    crlf = lf.replace(b"\n", b"\r\n")
    lf_events, lf_rest = parse(lf)
    crlf_events, crlf_rest = parse(crlf)
    assert lf_rest == crlf_rest == b""
    assert [(e.event, e.data) for e in lf_events] == [(e.event, e.data) for e in crlf_events]
    assert all(e.raw.endswith(b"\n\n") and b"\r" not in e.raw for e in lf_events)
    assert all(e.raw.endswith(b"\r\n\r\n") for e in crlf_events)


def test_mixed_line_endings_and_raw_exactness() -> None:
    stream = b"event: ping\r\ndata: pong\n\r\n"
    events, remainder = parse(stream)
    assert events == [SSEEvent(raw=b"event: ping\r\ndata: pong\n\r\n", event="ping", data="pong")]
    assert remainder == b""


CAPTURED_STREAM = (
    b": stream comment\n\n"
    b'data: {"id":"1","choices":[{"delta":{"content":"Hel"}}]}\n\n'
    b"event: content_block_delta\n"
    b'data: {"type":"content_block_delta",\n'
    b'data:  "delta":{"text":"lo"}}\n\n'
    b": keepalive\n\n"
    b"data: [DONE]\n\n"
)


@pytest.mark.parametrize(
    "stream",
    [CAPTURED_STREAM, CAPTURED_STREAM.replace(b"\n", b"\r\n")],
    ids=["lf", "crlf"],
)
def test_every_byte_offset_split_yields_identical_events(stream: bytes) -> None:
    expected, expected_remainder = parse(stream)
    assert expected_remainder == b""
    for offset in range(len(stream) + 1):
        events, remainder = parse(stream[:offset], stream[offset:])
        assert events == expected, f"split at {offset}"
        assert remainder == expected_remainder, f"split at {offset}"


@pytest.mark.parametrize(
    "stream",
    [CAPTURED_STREAM + b"data: trailing", CAPTURED_STREAM.replace(b"\n", b"\r\n") + b"data: trailing"],
    ids=["lf", "crlf"],
)
def test_every_byte_offset_split_with_trailing_remainder(stream: bytes) -> None:
    expected, expected_remainder = parse(stream)
    assert expected_remainder == b"data: trailing"
    for offset in range(len(stream) + 1):
        events, remainder = parse(stream[:offset], stream[offset:])
        assert events == expected, f"split at {offset}"
        assert remainder == expected_remainder, f"split at {offset}"


@pytest.mark.parametrize(
    "stream",
    [CAPTURED_STREAM, CAPTURED_STREAM.replace(b"\n", b"\r\n")],
    ids=["lf", "crlf"],
)
def test_one_byte_at_a_time_yields_identical_events(stream: bytes) -> None:
    expected, _ = parse(stream)
    parser = SSEParser()
    events: list[SSEEvent] = []
    for index in range(len(stream)):
        events.extend(parser.feed(stream[index : index + 1]))
    assert events == expected
    assert parser.flush() == b""


def test_empty_chunk_is_a_noop() -> None:
    parser = SSEParser()
    assert parser.feed(b"") == []
    assert parser.feed(b"data: x\n") == []
    assert parser.feed(b"") == []
    assert parser.feed(b"\n") == [SSEEvent(raw=b"data: x\n\n", event=None, data="x")]


def test_leading_and_repeated_blank_lines_are_ignored() -> None:
    events, remainder = parse(b"\n\n\r\ndata: x\n\n\n\n")
    assert events == [SSEEvent(raw=b"data: x\n\n", event=None, data="x")]
    assert remainder == b""


@pytest.mark.parametrize(
    ("prefix", "expected_remainder"),
    [
        (b"data: partial", b"data: partial"),
        (b"data: partial\n", b"data: partial\n"),
        (b"event: ping\ndata: partial", b"event: ping\ndata: partial"),
        (b"event: ping\r\n", b"event: ping\r\n"),
        (b": comment", b": comment"),
        (b"data: partial\r", b"data: partial\r"),
    ],
)
def test_flush_returns_incomplete_remainder_without_emitting(
    prefix: bytes, expected_remainder: bytes
) -> None:
    parser = SSEParser()
    assert parser.feed(prefix) == []
    assert parser.flush() == expected_remainder
    assert parser.flush() == b""


def test_flush_after_complete_event_returns_only_partial_event() -> None:
    parser = SSEParser()
    events = parser.feed(b"data: complete\n\ndata: next\npartial")
    assert events == [SSEEvent(raw=b"data: complete\n\n", event=None, data="complete")]
    assert parser.flush() == b"data: next\npartial"


def test_flush_split_invariance() -> None:
    stream = b"data: complete\n\ndata: next\npartial"
    expected_events, expected_remainder = parse(stream)
    for offset in range(len(stream) + 1):
        events, remainder = parse(stream[:offset], stream[offset:])
        assert events == expected_events, f"split at {offset}"
        assert remainder == expected_remainder, f"split at {offset}"


def test_malformed_utf8_is_replaced_and_never_crashes() -> None:
    raw = b"event: \xff\ndata: ok\xfe\xff\n\n"
    events, remainder = parse(raw)
    assert events == [
        SSEEvent(raw=raw, event="\ufffd", data="ok\ufffd\ufffd"),
    ]
    assert remainder == b""


def test_arbitrary_bytes_never_crash() -> None:
    payload = bytes(range(256)) + b"\r\n\n" + bytes(range(255, -1, -1))
    parser = SSEParser()
    events: list[SSEEvent] = []
    for index in range(0, len(payload), 7):
        events.extend(parser.feed(payload[index : index + 7]))
    remainder = parser.flush()
    assert isinstance(events, list)
    assert isinstance(remainder, bytes)


def test_sse_event_is_frozen() -> None:
    event = SSEEvent(raw=b"data: x\n\n", event=None, data="x")
    with pytest.raises(AttributeError):
        event.data = "y"  # type: ignore[misc]
