"""A decision provider over the Model Context Protocol (MCP).

The Jev / System One integration path this repository could actually *verify* is
MCP: a vendor exposes its judgment as a **tool** with a typed schema, and the
platform calls that tool through the standard JSON-RPC ``tools/call`` method. The
HTTP adapter (:mod:`.http_provider`) covers a vendor that speaks a bare REST
endpoint; this adapter covers a vendor that speaks MCP. Both sit behind the same
one-method :class:`~notes_service.application.ports.decisioning.DecisionProvider`
port and share one definition of a legal answer (:mod:`.decision_wire`), so
selecting a transport cannot change what a valid judgment *is*.

Why MCP and not a bespoke protocol
----------------------------------
MCP is a published, versioned wire protocol: JSON-RPC 2.0 messages over a
transport, with a ``tools/list`` discovery call and a ``tools/call`` invocation
call. An adapter written against *that* contract is verifiable from the
specification alone. A bespoke vendor endpoint is not — writing one against an
invented shape is exactly what issue #7 forbids. So the honest, verifiable slice
is: *implement the MCP transport correctly, and let the vendor's tool name and
arguments be configuration.* The live Jev endpoint remains blocked until an
authoritative contract is available; this adapter is the transport that contract
will be spoken over.

What stays true of every decision provider, regardless of transport
------------------------------------------------------------------
Four properties are structural here, not conventional:

* **A decision grants nothing.** The request is ``kind`` + ``candidates``; the
  answer is a bounded choice or score. No field can name a permission, so MCP
  cannot become an authority channel.
* **The request carries no context.** Only the question leaves the process; the
  context hash, excluded field names and correlation id do not. (See
  :func:`.decision_wire.request_body`.)
* **A bad answer is an abstention, never an exception.** A transport failure, a
  JSON-RPC ``error`` object, a missing result, a tool that reports ``isError``, a
  result that is not the structured payload we expect, an out-of-contract field —
  every one returns ``PROVIDER_ERROR`` or ``MALFORMED_OUTPUT``. The use case still
  guards the call, because an adapter is third-party code.
* **The body is read under a hard byte cap.** The response is streamed and the
  read stops the instant the cap is passed, so the bound applies to what is
  *held*, not only to what is parsed — a peer cannot make us buffer an unbounded
  answer by lying about ``Content-Length`` or omitting it.

MCP-specific failure modes this adapter handles explicitly
----------------------------------------------------------
An MCP server can fail in ways a plain REST endpoint cannot, and folding them
into one generic "error" would make an operator unable to tell a protocol
problem from a network one:

* a JSON-RPC response whose ``jsonrpc`` is not ``"2.0"``;
* a response whose ``id`` does not match the request ``id`` (a server that
  answers the wrong call, or a multiplexed stream);
* a JSON-RPC ``error`` member (a protocol-level failure) versus a successful
  ``result`` that nevertheless carries ``isError: true`` (a tool-level failure) —
  both are provider-side failures and become ``PROVIDER_ERROR``, distinct from a
  structurally unrecognisable result, which is ``MALFORMED_OUTPUT``;
* a ``result`` that is neither a ``structuredContent`` object nor a JSON
  ``content`` text block — MCP allows both shapes, and a server is free to use
  either, so both are accepted and normalised, and anything else is malformed.

Two honest limits, recorded rather than papered over:

* This adapter speaks **streamable-HTTP MCP** (a single POST carrying one
  JSON-RPC request, response possibly as ``application/json`` or as an SSE
  stream). It does not implement the ``initialize`` handshake or server-initiated
  notifications; it assumes a stateless tool-call server, which is the shape a
  judgment service has. A stateful server that requires a negotiated session is a
  larger change and is out of scope for this slice.
* The byte cap bounds size, not duration. ``httpx`` timeouts are per socket
  operation, so a peer that drips one byte inside each timeout can hold the call
  open longer than ``timeout_seconds``. Bounding wall-clock needs a deadline
  propagated from the caller — the same limit the HTTP adapter records.
"""

from __future__ import annotations

import json
import math
from typing import Any

import httpx

from notes_service.domain.agent.decisioning import (
    AbstentionReason,
    Decision,
    DecisionRequest,
    validate_provider_name,
)
from notes_service.domain.errors import ValidationError
from notes_service.infrastructure.decisioning.decision_wire import (
    MAX_RESPONSE_BYTES,
    READ_CHUNK_BYTES,
    decision_from_payload,
    request_body,
)

_DEFAULT_TIMEOUT_SECONDS = 5.0

#: The MCP protocol version this adapter emits. Pinned so a server can reject an
#: incompatible client rather than silently mis-answering.
_MCP_PROTOCOL_VERSION = "2024-11-05"

#: JSON-RPC version. The only value the spec allows.
_JSONRPC_VERSION = "2.0"

#: A stable, positive request id. A single-call adapter does not need a
#: multiplexed id space, and a fixed id keeps the request body byte-identical for
#: the same question — which, with sorted candidates, is what makes
#: order-independence structural rather than a hope about the vendor.
_REQUEST_ID = 1


def _declared_length(response: httpx.Response) -> int | None:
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


def _read_bounded(response: httpx.Response) -> bytes | None:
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


def _sse_payload(body: bytes) -> bytes:
    """Extract the JSON-RPC message from an SSE stream, or return the body as-is.

    Streamable-HTTP MCP servers may answer a POST with ``text/event-stream``: one
    or more ``data:`` lines, each carrying a JSON-RPC message. This adapter wants
    the single message whose ``id`` matches the request. Anything that is not an
    SSE frame is returned unchanged so the caller can parse it as plain JSON.

    Only ``data:`` lines are inspected; comments (``:``), ``event:`` and ``id:``
    fields carry no payload. The *last* matching frame wins, which matches the
    streamable spec's "one response per request id" for a single-call client.
    """
    text = body.lstrip()
    # A plain JSON body starts with a brace; return it untouched so the common
    # case is never re-framed. An SSE stream may lead with ``event:``, ``id:`` or a
    # comment before its ``data:`` line, so detection cannot assume the first line
    # is ``data:``.
    if text.startswith(b"{") or text.startswith(b"["):
        return body
    last: bytes | None = None
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line.startswith(b"data:"):
            continue
        candidate = line[len(b"data:") :].strip()
        if not candidate:
            continue
        # Keep the last ``data:`` frame; for a single-call client the streamable
        # spec yields one response message. Anything unparseable is left for the
        # caller to classify as malformed rather than silently dropped.
        last = candidate
    return last if last is not None else body


def _normalise_tool_result(result: Any) -> tuple[dict[str, Any] | None, bool]:
    """Turn an MCP ``tools/call`` result into the decision payload.

    Returns ``(payload, tool_error)``:

    * ``(payload, False)`` — a recognisable answer in either MCP shape;
    * ``(None, True)`` — the tool reported ``isError: true``, i.e. the tool ran
      and failed. That is a *provider-side* failure, the same operational
      situation as a JSON-RPC error or a 5xx, so the caller maps it to
      ``PROVIDER_ERROR`` rather than blaming the payload;
    * ``(None, False)`` — the result is structurally unrecognisable (missing, a
      non-object, a text block that is not a JSON object), i.e. a *malformed*
      answer.

    MCP allows a tool to return its answer in two shapes:

    * ``structuredContent`` — a JSON object, the preferred shape for a typed
      tool; or
    * ``content`` — a list of content blocks, where a ``text`` block whose text
      is a JSON object carries the same payload.

    Both are accepted, because a server is free to use either. ``isError`` is
    checked first: a tool that reports an error must not have its (possibly
    partial) content parsed as an answer.
    """
    if not isinstance(result, dict):
        return None, False
    if result.get("isError") is True:
        return None, True

    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return structured, False

    content = result.get("content")
    if isinstance(content, list):
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") != "text":
                continue
            text = block.get("text")
            if not isinstance(text, str):
                continue
            try:
                parsed = json.loads(text)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                return parsed, False
    return None, False


def _jsonrpc_error_is_present(message: dict[str, Any]) -> bool:
    """Whether a JSON-RPC message carries an ``error`` member."""
    return "error" in message and message.get("error") is not None


class McpDecisionProvider:
    """A :class:`DecisionProvider` that calls an MCP tool over streamable HTTP."""

    def __init__(
        self,
        *,
        name: str,
        endpoint: str,
        tool_name: str,
        api_key: str | None = None,
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
        http_client: httpx.Client | None = None,
    ) -> None:
        # Validated at construction, not at request time. The use case degrades an
        # unusable name to ``unidentified`` at runtime, which is the right answer
        # for a live process but would hide a configuration typo behind a
        # healthy-looking start. A name that cannot be recorded is a startup bug.
        try:
            self._name = validate_provider_name(name)
        except ValidationError as exc:
            raise ValueError(f"invalid decision provider name: {exc}") from exc

        # Plaintext judgment over the internet is not a defensible default, and a
        # scheme check at startup is the only place it can be caught cheaply.
        if not endpoint.lower().startswith("https://"):
            raise ValueError("decision provider endpoint must use https")
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("decision provider timeout_seconds must be a positive number")

        # The tool name is what a vendor contract pins; it is a routing key, not a
        # free-text prompt, so an empty or non-identifier value is a startup bug
        # that would otherwise become a silent 404-on-every-call.
        tool = tool_name.strip()
        if not tool:
            raise ValueError("mcp decision provider tool_name must not be empty")

        self._endpoint = endpoint
        self._tool_name = tool
        self._api_key = api_key
        self._http = http_client or httpx.Client(timeout=timeout_seconds)

    @property
    def name(self) -> str:
        return self._name

    def decide(self, request: DecisionRequest) -> Decision:
        try:
            with self._http.stream(
                "POST",
                self._endpoint,
                json=self._request_message(request),
                headers=self._headers(),
            ) as response:
                if response.status_code != 200:
                    # The vendor's error body is discarded and never read: it can
                    # echo the request or the credential, and none of that may
                    # reach our audit trail.
                    return Decision.abstain(request.kind, AbstentionReason.PROVIDER_ERROR)

                declared = _declared_length(response)
                if declared is not None and declared > MAX_RESPONSE_BYTES:
                    return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)

                body = _read_bounded(response)
                if body is None:
                    return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
        except httpx.HTTPError:
            # Unreachable, timed out, or failed mid-flight - including mid-read,
            # because the cap is enforced while the stream is consumed. Broad by
            # necessity: httpx raises a family of errors and none may escape.
            return Decision.abstain(request.kind, AbstentionReason.PROVIDER_ERROR)

        try:
            message = json.loads(_sse_payload(body))
        except ValueError:
            return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
        if not isinstance(message, dict):
            return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)

        return self._decision_from_message(request, message)

    def _decision_from_message(self, request: DecisionRequest, message: dict[str, Any]) -> Decision:
        """Validate the JSON-RPC envelope, then the tool result, then the payload.

        Order matters for diagnosis: a protocol failure and a malformed answer are
        different operational situations, and the abstention reason should name
        the one that actually happened.
        """
        if message.get("jsonrpc") != _JSONRPC_VERSION:
            return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
        # A response to a different request is not an answer to ours. A server
        # that multiplexes, or a proxy that reorders, must not be trusted to have
        # answered the question we asked.
        if message.get("id") != _REQUEST_ID:
            return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
        if _jsonrpc_error_is_present(message):
            return Decision.abstain(request.kind, AbstentionReason.PROVIDER_ERROR)

        payload, tool_error = _normalise_tool_result(message.get("result"))
        if tool_error:
            # The tool ran and reported failure. That is the vendor's problem,
            # not a malformed answer from it — the same situation as a 5xx.
            return Decision.abstain(request.kind, AbstentionReason.PROVIDER_ERROR)
        if payload is None:
            return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)

        try:
            return decision_from_payload(request, payload)
        except ValidationError:
            # Belt and braces: ``decision_from_payload`` bounds every field, but a
            # ``Decision`` refuses to exist out of contract and that refusal must
            # not escape into a caller that has a deterministic fallback.
            return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)

    def _request_message(self, request: DecisionRequest) -> dict[str, Any]:
        """The JSON-RPC ``tools/call`` message carrying the minimal question."""
        return {
            "jsonrpc": _JSONRPC_VERSION,
            "id": _REQUEST_ID,
            "method": "tools/call",
            "params": {
                "name": self._tool_name,
                "arguments": request_body(request),
            },
        }

    def _headers(self) -> dict[str, str]:
        """Request headers. Never logged, never included in an error path."""
        headers = {
            "content-type": "application/json",
            # Streamable-HTTP MCP servers may answer as JSON or as an SSE stream;
            # accept both so a server's choice is not a failure of ours.
            "accept": "application/json, text/event-stream",
            "mcp-protocol-version": _MCP_PROTOCOL_VERSION,
        }
        if self._api_key is not None:
            headers["authorization"] = f"Bearer {self._api_key}"
        return headers


__all__ = ["McpDecisionProvider"]
