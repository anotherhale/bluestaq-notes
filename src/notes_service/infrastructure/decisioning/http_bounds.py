"""Bounded reading of an HTTP judgment response, shared by every HTTP transport.

Every adapter that reads a vendor answer over HTTP must bound what it *holds*,
not merely what it parses. Duplicating that logic per adapter is how one of them
quietly ends up without a cap, so it lives here once and both the generic HTTP
adapter and the System One adapter read through it.

Two limits are enforced:

* a declared ``Content-Length`` larger than the cap is refused **before** a byte
  of body is read, and
* a streamed body is abandoned the moment it passes the cap, so the accumulator
  never exceeds the cap by more than one chunk.

The cap bounds size, not duration: ``httpx`` timeouts are per socket operation,
so a peer that drips one byte inside each timeout can hold a call open longer
than ``timeout_seconds``. Bounding wall-clock needs a deadline propagated from
the caller, which is a larger change than these adapters.
"""

from __future__ import annotations

import httpx

from notes_service.infrastructure.decisioning.decision_wire import (
    MAX_RESPONSE_BYTES,
    READ_CHUNK_BYTES,
)


def declared_length(response: httpx.Response) -> int | None:
    """The ``Content-Length`` the peer announced, if it announced a usable one.

    Returns ``None`` when the header is absent, unparseable or negative, so the
    caller falls back to enforcing the cap while reading. A declared length is a
    hint, not a guarantee — a peer can lie low and stream more — which is why it
    is only ever used to refuse early, never to size a read.
    """
    raw = response.headers.get("content-length")
    if raw is None:
        return None
    try:
        declared = int(raw.strip())
    except ValueError:
        return None
    return declared if declared >= 0 else None


def read_bounded(response: httpx.Response) -> bytes | None:
    """Consume the body, or ``None`` the moment it passes the cap.

    Reading in chunks is what makes this a bound on *memory* rather than on what
    is parsed afterwards: a body of a gigabyte is refused after roughly
    ``MAX_RESPONSE_BYTES + READ_CHUNK_BYTES`` have been held, and the stream is
    abandoned rather than drained.
    """
    buffer = bytearray()
    for chunk in response.iter_bytes(READ_CHUNK_BYTES):
        buffer.extend(chunk)
        if len(buffer) > MAX_RESPONSE_BYTES:
            return None
    return bytes(buffer)


__all__ = ["declared_length", "read_bounded"]
