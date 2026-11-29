"""Shared stdio JSON-RPC framing for voice MCP servers.

Agent note: Cursor currently speaks newline-delimited JSON (one object + ``\\n``).
Older clients and our acceptance tests still use MCP Content-Length headers.
Detect the inbound framing from the first byte and answer in the same mode for
the rest of the process lifetime. Never write diagnostics to stdout.

Intended vs observed:
  * EOF is ``os.read`` returning ``b''``. A non-blocking fd with no data is not
    EOF: wait on ``select`` and retry. Observed-before-fix: ``BufferedReader.read``
    returned ``None`` on EAGAIN and ``read_message`` treated that as end-of-input,
    so the server exited mid-review when a child set ``O_NONBLOCK`` on the shared
    stdin pipe (the Cursor ``agent`` CLI does this).
  * A bad frame must raise ``FrameError`` so the server can reply with a
    JSON-RPC error and keep serving. Observed-before-fix: invalid JSON, invalid
    UTF-8, a leading newline before Content-Length, a bad Content-Length, or a
    batch starting with ``[`` crashed or hung the process.
"""

from __future__ import annotations

import json
import os
import select
import sys
from typing import Any, Literal

# Set on first successful (or attempted) read; drives matching write framing.
_Framing = Literal["ndjson", "content-length"]
_framing: _Framing | None = None

PARSE_ERROR = -32700
INVALID_REQUEST = -32600


class FrameError(Exception):
    """A stdio frame could not be turned into a JSON-RPC request object.

    Agent note: ``id`` is unknown at this layer, so the server must reply with
    JSON-RPC ``id: null``. ``code`` is ``PARSE_ERROR`` or ``INVALID_REQUEST``.
    """

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def framing() -> _Framing | None:
    """Return the negotiated framing mode after the first inbound message."""
    return _framing


def _read_bytes(n: int) -> bytes | None:
    """Read exactly ``n`` bytes from stdin. ``None`` means EOF.

    ``n`` must be > 0. A non-blocking fd with no data waits on ``select``
    instead of spinning or counting as EOF. Only ``os.read`` returning ``b''``
    is end-of-input.
    """
    if n <= 0:
        raise ValueError("n must be positive")
    fd = sys.stdin.fileno()
    buf = bytearray()
    while len(buf) < n:
        try:
            chunk = os.read(fd, n - len(buf))
        except BlockingIOError:
            _wait_readable(fd)
            continue
        except InterruptedError:
            continue
        if chunk == b"":
            return None
        buf += chunk
    return bytes(buf)


def _wait_readable(fd: int) -> None:
    """Block until ``fd`` is readable. No busy loop."""
    while True:
        try:
            select.select([fd], [], [])
            return
        except InterruptedError:
            continue


def _read_through(suffix: bytes) -> bytes | None:
    """Read byte-by-byte until ``buf`` ends with ``suffix``, or EOF.

    Returns the accumulated bytes including ``suffix``, or ``None`` on EOF
    before the suffix arrived.
    """
    buf = bytearray()
    while not bytes(buf).endswith(suffix):
        chunk = _read_bytes(1)
        if chunk is None:
            return None
        buf += chunk
    return bytes(buf)


def _decode_json(raw: bytes) -> Any:
    """Decode UTF-8 JSON. Raises ``FrameError`` (-32700) on parse failure."""
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FrameError(PARSE_ERROR, "Parse error") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise FrameError(PARSE_ERROR, "Parse error") from exc


def _as_request(value: Any) -> dict[str, Any]:
    """Accept a JSON-RPC request object. Arrays are batches (invalid here)."""
    if isinstance(value, list):
        raise FrameError(INVALID_REQUEST, "Invalid Request")
    if not isinstance(value, dict):
        raise FrameError(INVALID_REQUEST, "Invalid Request")
    return value


def _content_length_from_header(header: bytes) -> int:
    """Return Content-Length. Negative and non-numeric values are parse errors."""
    try:
        header_text = header.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FrameError(PARSE_ERROR, "Parse error") from exc
    length: int | None = None
    for line in header_text.split("\r\n"):
        if line.lower().startswith("content-length:"):
            raw = line.split(":", 1)[1].strip()
            try:
                length = int(raw)
            except ValueError as exc:
                raise FrameError(PARSE_ERROR, "Parse error") from exc
    if length is None:
        raise FrameError(PARSE_ERROR, "Parse error")
    return length


def _read_content_length(first: bytes) -> dict[str, Any] | None:
    """Read a Content-Length framed message starting with ``first`` already taken.

    A negative length cannot resync a binary stream: read nothing after the
    headers and raise ``FrameError``. EOF mid-headers or mid-body is ``None``.
    """
    rest = _read_through(b"\r\n\r\n")
    if rest is None:
        return None
    header = first + rest
    length = _content_length_from_header(header)
    if length < 0:
        raise FrameError(PARSE_ERROR, "Parse error")
    if length == 0:
        body = b""
    else:
        body = _read_bytes(length)
        if body is None:
            return None
    return _as_request(_decode_json(body))


def _read_ndjson(first: bytes) -> dict[str, Any] | None:
    """Read an NDJSON frame starting with ``first`` already taken.

    First-byte detection has already classified this as NDJSON (``{``, ``[``,
    or whitespace). A leading newline before ``Content-Length:`` is a parse
    error: consume that Content-Length frame if a header letter follows so
    the next request can be read, then raise.
    """
    buf = first
    while buf in b" \t\r\n":
        nxt = _read_bytes(1)
        if nxt is None:
            return None
        buf = nxt
    if buf == b"[":
        rest = _read_through(b"\n")
        raw = buf + (rest if rest is not None else b"")
        value = _decode_json(raw)
        return _as_request(value)
    if buf != b"{":
        # Committed to NDJSON by the first byte, but this is not an object.
        if buf.isalpha():
            msg = _read_content_length(buf)
            if msg is None:
                return None
        else:
            rest = _read_through(b"\n")
            if rest is None and not buf:
                return None
        raise FrameError(PARSE_ERROR, "Parse error")
    rest = _read_through(b"\n")
    raw = buf + (rest if rest is not None else b"")
    return _as_request(_decode_json(raw))


def read_message() -> dict[str, Any] | None:
    """Read one JSON-RPC message from stdin (NDJSON or Content-Length).

    Returns ``None`` only on EOF. Raises ``FrameError`` for a bad frame so the
    caller can send a JSON-RPC error and keep serving. A frame whose first
    non-skipped byte is ``[`` is a JSON-RPC batch: MCP clients do not send
    those, so this is ``Invalid Request`` rather than a hang on headers.
    """
    global _framing
    first = _read_bytes(1)
    if first is None:
        return None

    # Cursor / NDJSON: payload starts with '{' or '[' (or whitespace then that).
    # '[' is JSON, not a Content-Length header; treating it as headers hung.
    if first in b"{[ \t\r\n":
        _framing = "ndjson"
        return _read_ndjson(first)

    # Classic MCP: headers begin with a letter (Content-Length: ...).
    _framing = "content-length"
    return _read_content_length(first)


def write_message(msg: dict[str, Any]) -> None:
    """Write one JSON-RPC message using the framing negotiated on read."""
    data = json.dumps(msg, separators=(",", ":")).encode()
    mode = _framing or "content-length"
    if mode == "ndjson":
        sys.stdout.buffer.write(data + b"\n")
    elif mode == "content-length":
        sys.stdout.buffer.write(f"Content-Length: {len(data)}\r\n\r\n".encode() + data)
    else:
        raise RuntimeError(f"unknown framing {mode!r}")
    sys.stdout.buffer.flush()
