"""The vendor wire contract, shared by every decision-provider transport.

The HTTP adapter (:mod:`.http_provider`) and the MCP adapter (:mod:`.mcp_provider`)
speak the same judgment protocol: a question in, a small answer out. They differ
only in *transport*. Everything that decides what a legal answer *is* — the field
bounds, the boolean-is-not-a-confidence rule, the rationale sanitiser, the
choice-must-be-offered check — lives here, once.

Keeping this in one place is a security property rather than tidiness. If the two
transports each parsed the vendor payload independently, a bound tightened in one
would silently not apply to the other, and the platform's definition of a valid
judgment would depend on which transport a deployment happened to configure.

Two decisions carry the security argument and are documented at their definitions:

* the vendor cannot abstain, only be unsure (confidence ``0.0``), because
  abstention policy belongs to the application, not the third party;
* a bad answer is an abstention, never an exception, so no caller has to wrap
  this to stay up.
"""

from __future__ import annotations

import math
import re
from typing import Any

from notes_service.domain.agent.decisioning import (
    MAX_RATIONALE_LENGTH,
    AbstentionReason,
    Decision,
    DecisionOutcome,
    DecisionRequest,
)

#: Refuse to read an answer larger than this. The vendor's answer is four short
#: fields; anything near this bound is a broken or hostile peer, not a verbose
#: one. Each transport enforces it while reading, so it bounds what is *held*
#: as well as what is parsed.
MAX_RESPONSE_BYTES = 64 * 1024

#: How much is read per stream chunk. Small enough that overshoot past the cap is
#: trivial, large enough that a normal 4-field answer arrives in one read.
READ_CHUNK_BYTES = 8 * 1024

TRUNCATION_MARKER = "...[truncated]"

#: Control characters become spaces. A rationale is displayed and logged, so a
#: newline in it is a log-injection vector rather than a formatting nicety - the
#: same argument that makes the provider *name* an identifier.
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def request_body(request: DecisionRequest) -> dict[str, Any]:
    """The minimal question. Nothing about the platform's context leaves here.

    The wire body is ``kind`` plus the sorted ``candidates``. It does not carry
    the context hash, the excluded field names, or the correlation id: those are
    platform facts a third party has no need for, and "names of sensitive
    categories" is itself a disclosure. Sorting is what makes order-independence
    structural: the same candidate set produces a byte-identical body, so a
    deterministic vendor must produce the same answer.
    """
    body: dict[str, Any] = {"kind": request.kind.value}
    if request.kind.is_choice:
        body["candidates"] = sorted(request.candidates)
    return body


def bounded_confidence(payload: dict[str, Any]) -> float | None:
    """Read ``confidence`` as a finite number in ``[0.0, 1.0]``, or ``None``.

    ``bool`` is rejected explicitly and before the numeric check: ``True`` is an
    ``int`` in Python, so a vendor sending ``"confidence": true`` would otherwise
    be read as ``1.0`` - a maximum-confidence answer assembled from a flag.
    """
    value = payload.get("confidence")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    confidence = float(value)
    if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
        return None
    return confidence


def bounded_score(payload: dict[str, Any]) -> float | None:
    """Read ``score`` under the same rules as :func:`bounded_confidence`."""
    value = payload.get("score")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    score = float(value)
    if not math.isfinite(score) or not 0.0 <= score <= 1.0:
        return None
    return score


def bounded_rationale(payload: dict[str, Any]) -> str:
    """Read ``rationale`` as single-line text no longer than the contract cap.

    A missing or non-string rationale becomes the empty string: the rationale is
    explanatory, and its absence must not turn a legal answer into an abstention.
    """
    value = payload.get("rationale")
    if not isinstance(value, str):
        return ""
    text = _CONTROL_CHARS.sub(" ", value).strip()
    if len(text) <= MAX_RATIONALE_LENGTH:
        return text
    keep = MAX_RATIONALE_LENGTH - len(TRUNCATION_MARKER)
    return text[:keep].rstrip() + TRUNCATION_MARKER


def decision_from_payload(request: DecisionRequest, payload: dict[str, Any]) -> Decision:
    """Turn a vendor payload into a contract-legal :class:`Decision`.

    Unknown extra keys are ignored rather than rejected. That is safe because
    every field this function reads is named explicitly, so an extra key has no
    path into the result; being lenient about extras also lets a vendor add a
    field without breaking the integration.

    Every failure returns an abstention rather than raising, because the port
    promises a provider does not raise for a business condition.
    """
    confidence = bounded_confidence(payload)
    if confidence is None:
        return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)

    rationale = bounded_rationale(payload)

    if request.kind.is_choice:
        choice = payload.get("choice")
        if not isinstance(choice, str) or choice not in request.candidates:
            return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
        return Decision(
            kind=request.kind,
            outcome=DecisionOutcome.DECIDED,
            confidence=confidence,
            choice=choice,
            rationale=rationale,
        )

    score = bounded_score(payload)
    if score is None:
        return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
    return Decision(
        kind=request.kind,
        outcome=DecisionOutcome.DECIDED,
        confidence=confidence,
        score=score,
        rationale=rationale,
    )


__all__ = [
    "MAX_RESPONSE_BYTES",
    "READ_CHUNK_BYTES",
    "TRUNCATION_MARKER",
    "bounded_confidence",
    "bounded_rationale",
    "bounded_score",
    "decision_from_payload",
    "request_body",
]
