"""The System One wire contract: typed questions in, typed answers out.

OpenCode's System One endpoint (``/inference/systemone/v1/systemone``, serving
TypeSafe's Jev) is a *judgment* service, but its wire shape is not the generic
``{confidence, choice, score}`` payload the HTTP and MCP transports share. It
takes prose ``state`` plus a map of *typed questions* (``noul``, ``choice``,
``score``) and answers each one with a value **and a probability distribution**.

So this module is the System One counterpart to :mod:`.decision_wire`: one place
that decides what a legal System One answer is, and one place that maps it onto
the platform's :class:`~notes_service.domain.agent.decisioning.Decision`. The
transport (:mod:`.systemone_provider`) only moves bytes.

What the vendor's native shapes carry, and where each part goes:

| System One answer | Domain field | Note |
| --- | --- | --- |
| ``choice.choice`` | ``Decision.choice`` | must be one of the candidates we offered |
| ``choice.confidence`` | ``Decision.confidence`` | used as-is, bounded ``[0,1]`` |
| ``choice.probabilities`` | ``Decision.probabilities`` | preserved, keyed by candidate |
| ``score.score`` (expected level) | ``Decision.score`` | **normalized** by the rubric length |
| ``score.confidence`` | ``Decision.confidence`` | used as-is |
| ``score.probabilities`` | ``Decision.probabilities`` | keyed by the rubric level text we sent |
| ``noul.noul`` (P(yes)) | ``Decision.score`` | the probability *is* the score |
| — (no confidence) | ``Decision.confidence`` | ``abs(2p - 1)``, TypeSafe's own formula |
| ``usage`` | — | **dropped**: billing metadata, no domain field |
| ``model`` (answering id) | — | **dropped**: no domain field; recorded by the caller's config |

Two normalizations are deliberate and are the only places this adapter changes a
vendor number:

* **A score level is rescaled to ``[0, 1]``.** Jev returns the expected rubric
  level (``0``..``len(criteria)-1``), while ``Decision.score`` is defined on
  ``[0, 1]``. Dividing by ``len(criteria) - 1`` is exact for a probability-weighted
  average and keeps the direction (higher is more of the rubric). A vendor value
  outside the rubric range is treated as malformed rather than clamped: silently
  clamping would report a number the vendor never gave.
* **A noul gets a confidence.** ``NoulAnswer`` carries no confidence, and TypeSafe
  documents ``|2p - 1|`` as the confidence-equivalent ("the Choice formula applied
  to a yes-or-no Choice"), so using their formula keeps one scale across answer
  types instead of inventing our own.

The rubric *text* is never read back from the response: level labels come from
our own fixed rubric, so vendor-supplied strings cannot reach the domain through
the probability labels.
"""

from __future__ import annotations

import math
from typing import Any

from notes_service.domain.agent.decisioning import (
    MAX_CANDIDATES,
    AbstentionReason,
    Decision,
    DecisionKind,
    DecisionOutcome,
    DecisionRequest,
    generic_instruction,
    score_rubric,
)

#: The single question id used on the wire. The port asks one question per call,
#: so a fixed id keeps the request body byte-identical for the same question.
QUESTION_ID = "decision"

#: Answer types this adapter can map. ``box`` is deliberately absent: it locates
#: something in an image and has no domain representation.
_TYPE_NOUL = "noul"
_TYPE_CHOICE = "choice"
_TYPE_SCORE = "score"
#: The model declined this question. Legal, and distinct from malformed output.
_TYPE_REFUSAL = "refusal"


def _number(value: object) -> float | None:
    """``value`` as a finite float, or ``None``.

    ``bool`` is rejected before the numeric check: ``True`` is an ``int`` in
    Python, so a vendor sending ``"confidence": true`` would otherwise be read as
    ``1.0`` — a maximum-confidence answer assembled from a flag.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _bounded(value: object) -> float | None:
    """A finite number in ``[0.0, 1.0]``, or ``None``."""
    number = _number(value)
    if number is None or not 0.0 <= number <= 1.0:
        return None
    return number


def expected_answer_type(kind: DecisionKind) -> str:
    """The System One answer type a decision kind is asked as."""
    if kind.is_choice:
        return _TYPE_CHOICE
    if kind is DecisionKind.ASSERTION_PROBABILITY:
        return _TYPE_NOUL
    return _TYPE_SCORE


def question_body(request: DecisionRequest) -> dict[str, Any]:
    """The typed question for this request.

    Instructions come from the closed
    :class:`~notes_service.domain.agent.decisioning.DecisionQuestion` catalogue
    when the request names one, and from the kind's generic wording otherwise.
    Nothing here is caller-authored free text, so a caller cannot turn the
    judgment service into an open-ended prompt.

    Choice criteria are sorted, which makes the request body byte-identical for a
    reordered candidate set — order independence is a property of the adapter
    rather than a hope about the vendor.
    """
    instructions = (
        request.question.instruction
        if request.question is not None
        else generic_instruction(request.kind)
    )
    if request.kind.is_choice:
        return {
            "type": _TYPE_CHOICE,
            "instructions": instructions,
            "criteria": {candidate: candidate for candidate in sorted(request.candidates)},
        }
    if request.kind is DecisionKind.ASSERTION_PROBABILITY:
        return {"type": _TYPE_NOUL, "instructions": instructions}
    return {
        "type": _TYPE_SCORE,
        "instructions": instructions,
        "criteria": list(score_rubric(request.kind)),
    }


def build_request(model: str, request: DecisionRequest) -> dict[str, Any]:
    """The outbound body. ``state`` must already have been approved by an envelope."""
    state = request.state
    if state is None:  # pragma: no cover - the provider checks this first
        raise ValueError("a System One request requires an approved state")
    return {
        "model": model,
        "state": state.text,
        "questions": {QUESTION_ID: question_body(request)},
    }


def _distribution(raw: object, *, allowed: set[str]) -> tuple[tuple[str, float], ...] | None:
    """A validated ``(label, probability)`` tuple, ``()`` when absent.

    Absent is legal — a distribution is evidence, not a required field — but a
    *present and invalid* one is malformed output. Repairing it (dropping a bad
    entry, clamping a probability) would report a distribution the vendor never
    produced, which is worse than saying the answer is unusable.
    """
    if raw is None:
        return ()
    if not isinstance(raw, dict) or not raw or len(raw) > MAX_CANDIDATES:
        return None
    entries: list[tuple[str, float]] = []
    for label, value in raw.items():
        if not isinstance(label, str) or label not in allowed:
            return None
        probability = _bounded(value)
        if probability is None:
            return None
        entries.append((label, probability))
    return tuple(sorted(entries))


def _choice_decision(request: DecisionRequest, answer: dict[str, Any]) -> Decision:
    choice = answer.get("choice")
    if not isinstance(choice, str) or choice not in request.candidates:
        return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
    confidence = _bounded(answer.get("confidence"))
    if confidence is None:
        return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
    probabilities = _distribution(answer.get("probabilities"), allowed=set(request.candidates))
    if probabilities is None:
        return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
    return Decision(
        kind=request.kind,
        outcome=DecisionOutcome.DECIDED,
        confidence=confidence,
        choice=choice,
        probabilities=probabilities,
    )


def _assertion_decision(request: DecisionRequest, answer: dict[str, Any]) -> Decision:
    probability = _bounded(answer.get("noul"))
    if probability is None:
        return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
    # TypeSafe's documented confidence-equivalent for a yes/no answer.
    confidence = abs(2.0 * probability - 1.0)
    return Decision(
        kind=request.kind,
        outcome=DecisionOutcome.DECIDED,
        confidence=confidence,
        score=probability,
        # Sorted like every other distribution, so the label order is the
        # adapter's convention rather than whichever branch built the tuple.
        probabilities=(("false", 1.0 - probability), ("true", probability)),
    )


def _score_decision(request: DecisionRequest, answer: dict[str, Any]) -> Decision:
    rubric = score_rubric(request.kind)
    raw_score = _number(answer.get("score"))
    if raw_score is None or raw_score < 0.0:
        return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
    confidence = _bounded(answer.get("confidence"))
    if confidence is None:
        return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)

    top = len(rubric) - 1
    normalized = 0.0 if top <= 0 else raw_score / top
    # A probability-weighted average of levels 0..top cannot leave [0, 1] after
    # the rescale; a value that does is not the number the contract describes.
    if not 0.0 <= normalized <= 1.0:
        return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)

    raw_probabilities = answer.get("probabilities")
    probabilities: tuple[tuple[str, float], ...] = ()
    if raw_probabilities is not None:
        if not isinstance(raw_probabilities, dict) or not raw_probabilities:
            return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
        # Level keys are indices into the rubric *we* sent, so the label shown is
        # our own wording rather than text echoed by the vendor.
        indexed: dict[str, object] = {}
        for key, value in raw_probabilities.items():
            if not isinstance(key, str) or not key.isdigit() or int(key) >= len(rubric):
                return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
            indexed[rubric[int(key)]] = value
        resolved = _distribution(indexed, allowed=set(rubric))
        if resolved is None:
            return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
        probabilities = resolved

    return Decision(
        kind=request.kind,
        outcome=DecisionOutcome.DECIDED,
        confidence=confidence,
        score=normalized,
        probabilities=probabilities,
    )


def decision_from_response(request: DecisionRequest, payload: object) -> Decision:
    """Map a System One response onto the domain, or abstain.

    Every failure is an abstention rather than an exception: the port promises a
    provider does not raise for a business condition, and an unparseable answer is
    a business condition.
    """
    if not isinstance(payload, dict):
        return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
    answers = payload.get("answers")
    if not isinstance(answers, dict):
        return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
    answer = answers.get(QUESTION_ID)
    if not isinstance(answer, dict):
        return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
    if answer.get("type") == _TYPE_REFUSAL:
        # A refusal is a legal answer: the model declined. Reporting it as
        # malformed would send an operator to look for a parsing bug, and
        # reporting it as a provider error would send them to look for an outage.
        return Decision.abstain(request.kind, AbstentionReason.PROVIDER_REFUSED)
    if answer.get("type") != expected_answer_type(request.kind):
        # An answer of the wrong type is an answer to a different question.
        return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)

    if request.kind.is_choice:
        return _choice_decision(request, answer)
    if request.kind is DecisionKind.ASSERTION_PROBABILITY:
        return _assertion_decision(request, answer)
    return _score_decision(request, answer)


__all__ = [
    "QUESTION_ID",
    "build_request",
    "decision_from_response",
    "expected_answer_type",
    "question_body",
]
