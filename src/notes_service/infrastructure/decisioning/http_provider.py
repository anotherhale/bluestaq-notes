"""The first real decision provider: a bounded HTTP judgment service.

:class:`~notes_service.infrastructure.decisioning.stub.StubDecisionProvider`
exists so the platform runs with no vendor. This adapter is what a vendor
integration looks like, and it is deliberately the narrowest shape that can work.

Four decisions carry the security argument.

**The vendor cannot abstain; it can only be unsure.** The wire contract has no
``abstained`` outcome. A provider answers with a confidence, and the *caller's*
threshold in :class:`~notes_service.application.use_cases.decisioning.EvaluateDecision`
turns a low one into an abstention. This keeps abstention policy in the
application where it is auditable, and it removes a class of confusion: a vendor
must not be able to claim ``DISABLED`` or ``PROVIDER_ERROR``, because those are
*our* operational states describing *our* relationship to the vendor, not the
vendor's opinion. A vendor that has no opinion says so with confidence ``0.0``.

**The request carries no context, only a question.** The wire body is ``kind``
plus the sorted ``candidates``. It does not carry the context hash, the excluded
field names, or the correlation id. The adapter never receives note text in the
first place — that is the port's design — but the field *names* and the internal
correlation id are still platform facts a third party has no need for, and
"names of sensitive categories" is itself a disclosure. Minimisation here is a
choice, not a constraint: a later vendor that needs to correlate its own logs
should be given a freshly minted opaque per-request id rather than our internal
one.

**Sorting the candidates is what makes order-independence structural.** The
conformance suite requires that reordering the same candidate set does not change
the answer. Hoping a vendor is order-insensitive would make that a property of
the vendor. Sorting before the call makes it a property of *this adapter*: the
same set produces a byte-identical request body, so a deterministic vendor must
produce the same answer.

**A bad answer is an abstention, never an exception.** The port says a provider
must not raise for a business condition, and this adapter holds to that for every
failure it can name: transport error, non-200, oversized or non-JSON body, a
choice the caller never offered, a confidence that is not a finite number in
``[0.0, 1.0]``. The use case still guards the call, because an adapter is
third-party code and can fail in a way it did not anticipate.

**The body is read under a hard byte cap.** The response is streamed and reading
stops the instant the cap is passed, so the bound applies to what is *held*, not
only to what is parsed. A peer that declares an oversized ``Content-Length`` is
refused before a byte of body is read, and a non-200 body is never read at all.

Two honest limits, recorded rather than papered over:

* The cap bounds size, not duration. ``httpx`` timeouts apply per socket
  operation, so a peer that drips one byte just inside each timeout can hold the
  call open far longer than ``timeout_seconds``. Bounding total wall-clock needs a
  deadline propagated from the caller, which is a larger change than this adapter.
* The rationale is truncated rather than fatal. A verbose explanation is not a
  wrong answer, and discarding a legal answer because its explanation ran long
  would let vendor verbosity deny a decision. Truncation is marked so a reader of
  the audit trail can see the text was cut.
"""

from __future__ import annotations

import json
import math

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

#: Kept as module-level aliases so existing references (and the tests that pin the
#: cap) keep working. The single source of truth is :mod:`.decision_wire`, shared
#: with the MCP transport so one definition of "a legal answer" serves both.
_MAX_RESPONSE_BYTES = MAX_RESPONSE_BYTES
_READ_CHUNK_BYTES = READ_CHUNK_BYTES


def _declared_length(response: httpx.Response) -> int | None:
    """The ``Content-Length`` the peer announced, if it announced a usable one.

    Returns ``None`` when the header is absent, unparseable or negative, so the
    caller falls back to enforcing the cap while reading. A declared length is a
    hint, not a guarantee - a peer can lie low and stream more - which is why it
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
    ``_MAX_RESPONSE_BYTES + _READ_CHUNK_BYTES`` have been held, and the stream is
    abandoned rather than drained. The accumulator never exceeds the cap by more
    than one chunk, so the overshoot is bounded and small.
    """
    buffer = bytearray()
    for chunk in response.iter_bytes(_READ_CHUNK_BYTES):
        buffer.extend(chunk)
        if len(buffer) > _MAX_RESPONSE_BYTES:
            return None
    return bytes(buffer)


class HttpDecisionProvider:
    """A :class:`~notes_service.application.ports.decisioning.DecisionProvider` over HTTPS."""

    def __init__(
        self,
        *,
        name: str,
        endpoint: str,
        api_key: str | None = None,
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
        http_client: httpx.Client | None = None,
    ) -> None:
        # Validated at construction, not at request time. The use case degrades an
        # unusable name to ``unidentified``, which is the right *runtime* answer but
        # would hide a configuration typo behind a healthy-looking process. A name
        # that cannot be recorded is a startup defect.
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

        self._endpoint = endpoint
        self._api_key = api_key
        self._http = http_client or httpx.Client(timeout=timeout_seconds)

    @property
    def name(self) -> str:
        return self._name

    def decide(self, request: DecisionRequest) -> Decision:
        try:
            # Streamed, so the byte cap below bounds what is *held*. A buffered
            # ``post`` would read the whole body before any size check could run.
            with self._http.stream(
                "POST",
                self._endpoint,
                json=request_body(request),
                headers=self._headers(),
            ) as response:
                if response.status_code != 200:
                    # The vendor's error body is deliberately discarded, and never
                    # even read. It can echo the request, an internal id, or (in a
                    # badly written vendor) the credential, and none of that may
                    # reach our audit trail through a rationale.
                    return Decision.abstain(request.kind, AbstentionReason.PROVIDER_ERROR)

                declared = _declared_length(response)
                if declared is not None and declared > _MAX_RESPONSE_BYTES:
                    # Refuse before reading a single byte of body. A peer that
                    # announces an oversized answer does not get to make us hold it.
                    return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)

                body = _read_bounded(response)
                if body is None:
                    return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
        except httpx.HTTPError:
            # Unreachable, timed out, or the connection failed mid-flight - including
            # mid-read, because the cap is enforced while the stream is consumed.
            # Broad by necessity: httpx raises a family of errors and none of them
            # may escape.
            return Decision.abstain(request.kind, AbstentionReason.PROVIDER_ERROR)

        try:
            payload = json.loads(body)
        except ValueError:
            return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
        if not isinstance(payload, dict):
            return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)

        try:
            return decision_from_payload(request, payload)
        except ValidationError:
            # Belt and braces: the helpers above already bound every field, but a
            # ``Decision`` refuses to exist out of contract, and that refusal must
            # not escape into a caller that has a deterministic fallback.
            return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)

    def _headers(self) -> dict[str, str]:
        """Request headers. Never logged, never included in an error path."""
        headers = {"content-type": "application/json", "accept": "application/json"}
        if self._api_key is not None:
            headers["authorization"] = f"Bearer {self._api_key}"
        return headers


__all__ = ["HttpDecisionProvider"]
