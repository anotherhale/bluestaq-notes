"""Vendor-neutral decisioning: structured judgment, never authority.

A *decision* is an advisory, bounded, structured opinion about something the
platform is unsure of — which intent a request matches, how risky an operation
looks, which of several known candidates is most relevant. It is the vocabulary
for asking a judgment service a narrow question and getting an answer the
application can reason about.

Three properties are load-bearing, and all three are structural rather than
conventional:

* **A decision grants nothing.** :class:`DecisionRequest` and :class:`Decision`
  have no field that can name a permission, a capability, a principal, or a
  resource scope. There is nothing to *hold* an authorization in, so a decision
  cannot be mistaken for one. Authorization stays with the deterministic
  authorization provider, which this module does not import and cannot reach.
* **Every answer is bounded.** A choice must be one of the candidates the caller
  supplied; a score is a float in ``[0.0, 1.0]``; confidence is in the same
  range; the rationale is a short string. There is no free-form output channel,
  so a provider cannot smuggle an instruction back into the application, and a
  caller cannot be handed an unbounded payload it has to trust.
* **Abstention is a first-class outcome, not an error.** A provider that is
  disabled, unsure, slow, or malformed produces :data:`DecisionOutcome.ABSTAINED`
  with a named :class:`AbstentionReason`. Callers must treat abstention as "no
  opinion", which means falling back to deterministic behaviour. Failing closed
  is expressed by *not deciding*, never by deciding "allow".

Note the input side: a request carries a SHA-256 of the context the caller used,
not the context itself. Raw note text is never handed to a judgment service by
default, so there is nothing to retain, leak, or inject into. *What* is hashed is
decided by :mod:`notes_service.domain.agent.context`, because a digest of
sensitive content is still a fingerprint of it — hashing is not declassification.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from notes_service.domain.agent.context import ApprovedState, ContextEnvelope, ContextHash
from notes_service.domain.errors import ValidationError

# Bounds. A judgment service is a third party; every shape it can influence is
# capped so a misbehaving provider cannot grow a payload the caller must hold.
MAX_CANDIDATES = 50
MAX_CANDIDATE_LENGTH = 120
MAX_RATIONALE_LENGTH = 400
MAX_CORRELATION_LENGTH = 120
MAX_PROVIDER_NAME_LENGTH = 80

#: A provider names itself through the port's ``name`` property, so the value is
#: third-party input: it must be an identifier, not free text. Telemetry keys and
#: log fields are built from it, so a newline or a control character is a
#: log-injection vector rather than a cosmetic issue.
_PROVIDER_NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


def validate_provider_name(value: object) -> str:
    """Check a provider-supplied name is a bounded telemetry identifier.

    A provider name travels into audit records, structured log fields, and API
    responses. Accepting an arbitrary string there means accepting an unbounded
    field, a log-injection vector, and a value that will not aggregate in
    telemetry. The bound is checked, not the shape alone, so a provider cannot
    smuggle a paragraph in under a name that happens to start with a letter.

    Raises :class:`ValidationError` rather than coercing: a caller that silently
    truncated or sanitised the value would record a *different* provider than the
    one that answered, which is worse than recording none.
    """
    if not isinstance(value, str):
        raise ValidationError("provider name must be a string")
    if not value:
        raise ValidationError("provider name must not be empty")
    if len(value) > MAX_PROVIDER_NAME_LENGTH:
        raise ValidationError(f"provider name may be at most {MAX_PROVIDER_NAME_LENGTH} characters")
    if not _PROVIDER_NAME_PATTERN.fullmatch(value):
        raise ValidationError(
            "provider name must be a lowercase identifier of [a-z0-9._-], "
            "starting with a letter or digit"
        )
    return value


class DecisionKind(StrEnum):
    """The finite set of questions the platform may ask.

    The set is closed on purpose. A new judgment type is a code change that
    names its output shape, so a provider can never invent a decision kind the
    application has no rule for.
    """

    INTENT_ROUTING = "intent_routing"
    OPERATION_CLASSIFICATION = "operation_classification"
    CANDIDATE_SELECTION = "candidate_selection"
    RISK_SCORE = "risk_score"
    RELEVANCE = "relevance"
    COMPLETENESS = "completeness"
    APPROVAL_RECOMMENDATION = "approval_recommendation"
    #: The probability that a stated proposition holds, in ``[0.0, 1.0]`` where
    #: ``1.0`` means "the proposition is certainly true". A *score*, not a
    #: boolean, because a bare yes/no would be an affordance a caller could read
    #: as a grant; a probability is a number and stays advice. Added for a
    #: vendor whose native yes/no primitive returns exactly this probability.
    ASSERTION_PROBABILITY = "assertion_probability"

    @property
    def is_choice(self) -> bool:
        """Whether this kind answers with one of the supplied candidates."""
        return self in _CHOICE_KINDS

    @property
    def is_score(self) -> bool:
        """Whether this kind answers with a bounded numeric score."""
        return self in _SCORE_KINDS


_CHOICE_KINDS: frozenset[DecisionKind] = frozenset(
    {
        DecisionKind.INTENT_ROUTING,
        DecisionKind.OPERATION_CLASSIFICATION,
        DecisionKind.CANDIDATE_SELECTION,
    }
)

_SCORE_KINDS: frozenset[DecisionKind] = frozenset(
    {
        DecisionKind.RISK_SCORE,
        DecisionKind.RELEVANCE,
        DecisionKind.COMPLETENESS,
        # A *score*, not a yes/no, so there is no binary "approve" affordance for
        # a caller to mistake for a grant. The human approval workflow remains
        # the only thing that can approve an action.
        DecisionKind.APPROVAL_RECOMMENDATION,
        DecisionKind.ASSERTION_PROBABILITY,
    }
)


class DecisionQuestion(StrEnum):
    """A closed catalogue of specific questions the platform may ask.

    :class:`DecisionKind` names an answer *shape*; it does not say what is being
    asked. A vendor that evaluates prose needs the actual question, and the one
    thing this module must not grow is a free-text instruction channel: a caller
    able to write the instruction can turn a bounded judgment service into an
    open-ended prompt, which is the "model as authority" shape the port exists to
    prevent.

    So the wording lives here, in a closed set, next to the kind it answers and
    the candidate set it offers. A caller chooses *which* question, never *how* it
    is phrased. Adding a question is a code change with a review, exactly like
    adding a :class:`DecisionKind`.
    """

    #: Scenario A, question 1.
    PURPOSE_CONSISTENCY = "purpose_consistency"
    #: Scenario A, question 2.
    SCRUTINY_REQUIRED = "scrutiny_required"
    #: Scenario A, question 3.
    REVIEW_PATH = "review_path"
    #: Scenario B, question 1.
    SHARING_CLASSIFICATION_FIT = "sharing_classification_fit"
    #: Scenario B, question 2.
    SHARING_RISK_CATEGORY = "sharing_risk_category"

    @property
    def kind(self) -> DecisionKind:
        """The answer shape this question produces."""
        return _QUESTION_KIND[self]

    @property
    def instruction(self) -> str:
        """The fixed wording sent to a state-aware provider."""
        return _QUESTION_INSTRUCTION[self]

    @property
    def candidates(self) -> tuple[str, ...]:
        """The offered answers for a choice question, empty for a score one."""
        return _QUESTION_CANDIDATES[self]


_QUESTION_KIND: dict[DecisionQuestion, DecisionKind] = {
    DecisionQuestion.PURPOSE_CONSISTENCY: DecisionKind.ASSERTION_PROBABILITY,
    DecisionQuestion.SCRUTINY_REQUIRED: DecisionKind.ASSERTION_PROBABILITY,
    DecisionQuestion.REVIEW_PATH: DecisionKind.OPERATION_CLASSIFICATION,
    DecisionQuestion.SHARING_CLASSIFICATION_FIT: DecisionKind.ASSERTION_PROBABILITY,
    DecisionQuestion.SHARING_RISK_CATEGORY: DecisionKind.OPERATION_CLASSIFICATION,
}

_QUESTION_INSTRUCTION: dict[DecisionQuestion, str] = {
    DecisionQuestion.PURPOSE_CONSISTENCY: (
        "Does the requested action appear consistent with the stated business purpose?"
    ),
    DecisionQuestion.SCRUTINY_REQUIRED: (
        "Does this request warrant additional human scrutiny beyond the standard review path?"
    ),
    DecisionQuestion.REVIEW_PATH: ("Which review path is most appropriate for this request?"),
    DecisionQuestion.SHARING_CLASSIFICATION_FIT: (
        "Is the stated sharing purpose consistent with the note's classification "
        "and intended audience?"
    ),
    DecisionQuestion.SHARING_RISK_CATEGORY: (
        "Which risk category best describes this sharing operation?"
    ),
}

_QUESTION_CANDIDATES: dict[DecisionQuestion, tuple[str, ...]] = {
    DecisionQuestion.PURPOSE_CONSISTENCY: (),
    DecisionQuestion.SCRUTINY_REQUIRED: (),
    DecisionQuestion.REVIEW_PATH: ("standard_review", "elevated_review", "specialist_review"),
    DecisionQuestion.SHARING_CLASSIFICATION_FIT: (),
    DecisionQuestion.SHARING_RISK_CATEGORY: ("low_risk", "moderate_risk", "high_risk"),
}

#: The wording used when a request names no :class:`DecisionQuestion` — the
#: digest-only transports never need more than the kind. Total over
#: :class:`DecisionKind`, asserted by a test, so a new kind cannot ship without a
#: question.
_GENERIC_INSTRUCTION: dict[DecisionKind, str] = {
    DecisionKind.INTENT_ROUTING: "Which intent best matches the state?",
    DecisionKind.OPERATION_CLASSIFICATION: (
        "Which category best describes the operation in the state?"
    ),
    DecisionKind.CANDIDATE_SELECTION: "Which candidate best matches the state?",
    DecisionKind.RISK_SCORE: "How much risk does the state describe?",
    DecisionKind.RELEVANCE: "How relevant is the state to the task at hand?",
    DecisionKind.COMPLETENESS: "How complete is the information in the state?",
    DecisionKind.APPROVAL_RECOMMENDATION: (
        "How routine does the pending approval in the state look to a reviewer?"
    ),
    DecisionKind.ASSERTION_PROBABILITY: (
        "How strongly does the state support the proposition under consideration?"
    ),
}

#: Ordered rubrics for the score kinds. A state-aware provider needs explicit
#: level descriptions, and the domain has no rubric concept, so the levels are a
#: fixed part of the contract rather than caller input — the same reasoning as
#: :class:`DecisionQuestion`. The normalized score a caller sees is the vendor's
#: expected level divided by ``len(rubric) - 1``, so it lands in ``[0.0, 1.0]``.
_SCORE_RUBRIC: dict[DecisionKind, tuple[str, ...]] = {
    DecisionKind.RISK_SCORE: (
        "no meaningful risk",
        "low risk",
        "moderate risk",
        "high risk",
        "severe risk",
    ),
    DecisionKind.RELEVANCE: (
        "not relevant",
        "slightly relevant",
        "moderately relevant",
        "highly relevant",
    ),
    DecisionKind.COMPLETENESS: (
        "no useful information",
        "partial information",
        "most information",
        "complete information",
    ),
    DecisionKind.APPROVAL_RECOMMENDATION: (
        "clearly not routine",
        "probably not routine",
        "unclear",
        "probably routine",
        "clearly routine",
    ),
}


def generic_instruction(kind: DecisionKind) -> str:
    """The fixed wording for a request that names no specific question."""
    return _GENERIC_INSTRUCTION[kind]


def score_rubric(kind: DecisionKind) -> tuple[str, ...]:
    """The fixed ordered levels used to normalize a score kind."""
    return _SCORE_RUBRIC[kind]


class DecisionOutcome(StrEnum):
    """Whether the provider reached a usable answer."""

    DECIDED = "decided"
    ABSTAINED = "abstained"


class AbstentionReason(StrEnum):
    """Why a decision carries no opinion.

    Each reason names a distinct operational situation, so telemetry can tell a
    disabled feature apart from a broken provider and from a provider that
    answered honestly but without enough confidence.
    """

    #: The feature flag is off; deterministic behaviour applies.
    DISABLED = "disabled"
    #: The provider raised, timed out, or was unreachable.
    PROVIDER_ERROR = "provider_error"
    #: The provider answered with a shape this contract does not allow.
    MALFORMED_OUTPUT = "malformed_output"
    #: The provider answered, but below the caller's confidence threshold.
    LOW_CONFIDENCE = "low_confidence"
    #: The provider declined to answer. System One models return a ``refusal``
    #: answer rather than a value, and that is a legal answer to the question —
    #: not a malformed one and not an outage — so it gets its own reason.
    PROVIDER_REFUSED = "provider_refused"


def _validate_probabilities(probabilities: tuple[tuple[str, float], ...]) -> None:
    """Bound a provider-supplied distribution.

    A distribution is displayed and compared, so every part of it is third-party
    input: an unbounded label set is an unbounded payload, a ``bool`` probability
    is an ``int`` in Python (``True`` would read as ``1.0``), and a duplicate
    label makes "the probability of X" ambiguous. All three are rejected here
    rather than sanitised, because a silently repaired distribution is a
    distribution nobody can interpret.
    """
    if not isinstance(probabilities, tuple):
        raise ValidationError("probabilities must be a tuple of (label, probability) pairs")
    if len(probabilities) > MAX_CANDIDATES:
        raise ValidationError(f"at most {MAX_CANDIDATES} probabilities are allowed")
    seen: set[str] = set()
    for entry in probabilities:
        if not isinstance(entry, tuple) or len(entry) != 2:
            raise ValidationError("probabilities must be (label, probability) pairs")
        label, value = entry
        if not isinstance(label, str) or not label.strip():
            raise ValidationError("a probability label must be a non-empty string")
        if len(label) > MAX_CANDIDATE_LENGTH:
            raise ValidationError(
                f"a probability label may be at most {MAX_CANDIDATE_LENGTH} characters"
            )
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in label):
            raise ValidationError("a probability label must not contain control characters")
        if label in seen:
            raise ValidationError(f"duplicate probability label: {label!r}")
        seen.add(label)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValidationError("a probability must be a number")
        if not 0.0 <= float(value) <= 1.0:
            raise ValidationError("a probability must be between 0.0 and 1.0")


def _validate_context_hash(value: ContextHash) -> ContextHash:
    """Refuse anything an envelope did not mint.

    The type is the check. A ``str`` that merely looks like a digest is exactly
    the hand-assembled hash ADR-012 warned about, so it is rejected here rather
    than trusted for its shape.
    """
    if not isinstance(value, ContextHash):
        raise ValidationError(
            "context_hash must be a ContextHash minted by a ContextEnvelope, "
            "not a caller-assembled string"
        )
    return value


@dataclass(frozen=True, slots=True)
class DecisionRequest:
    """A bounded question for a decision provider.

    ``candidates`` is required for, and only meaningful to, a choice kind; a
    score kind must not supply any, so the two shapes cannot be confused.

    ``state`` is the *approved* rendering of the context, and it exists because
    some judgment services evaluate prose rather than a digest. It is minted by
    :class:`~notes_service.domain.agent.context.ContextEnvelope` and by nothing
    else, so the decision to send facts (rather than a fingerprint of them) stays
    in the one module that owns it (ADR-012). Only a provider explicitly selected
    as state-aware reads it; the digest-only transports ignore it.
    """

    kind: DecisionKind
    context_hash: ContextHash
    candidates: tuple[str, ...] = ()
    correlation_id: str | None = None
    #: The specific question, from the closed catalogue, when the caller needs a
    #: question whose wording is not implied by the kind. ``None`` means the
    #: generic wording for the kind, which is all a digest-only transport needs.
    question: DecisionQuestion | None = None
    #: Approved facts for a state-aware provider. ``None`` when the request was
    #: assembled without an envelope — a state-aware provider must then abstain
    #: rather than ask a stateful model about nothing.
    state: ApprovedState | None = None
    #: Names (never values) of context fields withheld from ``context_hash``
    #: because they exceeded the ceiling. Recorded so an audit trail can say the
    #: provider was asked about less than the caller held — a silent drop would
    #: make "we discarded the relevant input" indistinguishable from "there was
    #: none".
    excluded_context_fields: tuple[str, ...] = ()
    #: Names withheld because the value exceeded the field cap — the subset of
    #: ``excluded_context_fields`` that signals a thinner-than-expected advisory
    #: rather than a deliberate classification exclusion. Carried separately so
    #: an operator can watch this number without parsing per-field reasons.
    over_cap_context_fields: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _validate_context_hash(self.context_hash)

        if self.question is not None:
            if not isinstance(self.question, DecisionQuestion):
                raise ValidationError("question must be a DecisionQuestion")
            # A question and a kind are two statements about the same thing, so
            # they must agree. A ``PURPOSE_CONSISTENCY`` question answered as a
            # risk score is not a legal request, and letting it through would
            # make the catalogue advisory rather than binding.
            if self.question.kind is not self.kind:
                raise ValidationError(
                    f"question {self.question.value} answers {self.question.kind.value}, "
                    f"not {self.kind.value}"
                )
            expected = self.question.candidates
            if self.kind.is_choice and tuple(sorted(self.candidates)) != tuple(sorted(expected)):
                raise ValidationError(
                    f"question {self.question.value} offers exactly {list(expected)!r}"
                )

        if self.state is not None and not isinstance(self.state, ApprovedState):
            raise ValidationError(
                "state must be an ApprovedState minted by a ContextEnvelope, "
                "not a caller-assembled string"
            )

        if self.kind.is_choice:
            if not self.candidates:
                raise ValidationError(f"{self.kind.value} requires at least one candidate")
        elif self.candidates:
            raise ValidationError(f"{self.kind.value} does not take candidates")

        if len(self.candidates) > MAX_CANDIDATES:
            raise ValidationError(f"at most {MAX_CANDIDATES} candidates are allowed")
        seen: set[str] = set()
        for candidate in self.candidates:
            if not isinstance(candidate, str) or not candidate.strip():
                raise ValidationError("candidates must be non-empty strings")
            if len(candidate) > MAX_CANDIDATE_LENGTH:
                raise ValidationError(
                    f"a candidate may be at most {MAX_CANDIDATE_LENGTH} characters"
                )
            if candidate in seen:
                raise ValidationError(f"duplicate candidate: {candidate!r}")
            seen.add(candidate)

        if self.correlation_id is not None and len(self.correlation_id) > MAX_CORRELATION_LENGTH:
            raise ValidationError(
                f"correlation_id may be at most {MAX_CORRELATION_LENGTH} characters"
            )

        # The over-cap names are a *subset* of the excluded names. Two records
        # that disagree about which inputs were held back are worse than one, so
        # the relation is enforced rather than assumed.
        stray = set(self.over_cap_context_fields) - set(self.excluded_context_fields)
        if stray:
            raise ValidationError(
                f"over-cap context fields must also be excluded context fields: {sorted(stray)!r}"
            )

    @classmethod
    def from_context(
        cls,
        kind: DecisionKind,
        envelope: ContextEnvelope,
        *,
        candidates: tuple[str, ...] = (),
        correlation_id: str | None = None,
        question: DecisionQuestion | None = None,
    ) -> DecisionRequest:
        """Build a request from a classified envelope.

        This is the only sanctioned way to turn context into a question, because
        it is what guarantees the hash the provider sees was computed over
        content a :class:`ContextEnvelope` approved. ``context_hash`` is typed
        :class:`ContextHash`, so a caller cannot substitute a string it
        assembled itself: doing so would silently take on the declassification
        decision the envelope exists to make.

        The envelope also supplies :attr:`state` — the rendering of the same
        included fields — so a state-aware provider is shown exactly the facts
        the digest commits to. Nothing here decides *whether* those facts travel;
        that is the provider selection, and the envelope decided *which* facts.
        """
        if not isinstance(envelope, ContextEnvelope):
            raise ValidationError("a decision request requires a ContextEnvelope")
        return cls(
            kind=kind,
            context_hash=envelope.context_hash,
            candidates=candidates,
            correlation_id=correlation_id,
            question=question,
            state=envelope.approved_state,
            excluded_context_fields=envelope.excluded_field_names,
            over_cap_context_fields=envelope.over_cap_field_names,
        )

    @classmethod
    def from_question(
        cls,
        question: DecisionQuestion,
        envelope: ContextEnvelope,
        *,
        correlation_id: str | None = None,
    ) -> DecisionRequest:
        """Build a request for one named question from the closed catalogue.

        The kind and the candidate set come from the question, so a caller cannot
        pair a question with the wrong answer shape or offer a different set of
        options than the question defines.
        """
        if not isinstance(question, DecisionQuestion):
            raise ValidationError("question must be a DecisionQuestion")
        return cls.from_context(
            question.kind,
            envelope,
            candidates=question.candidates,
            correlation_id=correlation_id,
            question=question,
        )


@dataclass(frozen=True, slots=True)
class Decision:
    """A provider's bounded, advisory answer.

    Constructing one validates only what is checkable in isolation: ranges,
    the choice/score split for the kind, and the rationale bound. Whether a
    choice is one of the *request's* candidates needs the request, so that check
    belongs to :func:`validate_against` and is applied by the use case.

    ``probabilities`` is the answer's distribution over its options, kept because
    a confidence alone cannot tell a clear winner from a split one. It is a
    bounded, ordered sequence of ``(label, probability)`` pairs rather than a
    free mapping so it is hashable and comparable like the rest of the decision.
    Labels are the offered candidates for a choice kind, the rubric levels for a
    score kind, and ``true``/``false`` for an assertion. A provider that reports
    none leaves it empty; nothing about a legal answer requires it.
    """

    kind: DecisionKind
    outcome: DecisionOutcome
    confidence: float
    choice: str | None = None
    score: float | None = None
    rationale: str = ""
    reason: AbstentionReason | None = None
    probabilities: tuple[tuple[str, float], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.kind, DecisionKind):
            raise ValidationError("decision kind must be a DecisionKind")
        if not isinstance(self.outcome, DecisionOutcome):
            raise ValidationError("decision outcome must be a DecisionOutcome")

        if not 0.0 <= self.confidence <= 1.0:
            raise ValidationError("confidence must be between 0.0 and 1.0")

        if len(self.rationale) > MAX_RATIONALE_LENGTH:
            raise ValidationError(f"rationale may be at most {MAX_RATIONALE_LENGTH} characters")

        _validate_probabilities(self.probabilities)

        if self.outcome is DecisionOutcome.ABSTAINED:
            if self.reason is None:
                raise ValidationError("an abstention must name a reason")
            if self.choice is not None or self.score is not None:
                raise ValidationError("an abstention carries no choice and no score")
            if self.probabilities:
                raise ValidationError("an abstention carries no probabilities")
            return

        if self.reason is not None:
            raise ValidationError("a decided outcome must not carry an abstention reason")
        if self.kind.is_choice:
            if self.choice is None:
                raise ValidationError(f"{self.kind.value} must supply a choice")
            if self.score is not None:
                raise ValidationError(f"{self.kind.value} must not supply a score")
        else:
            if self.score is None:
                raise ValidationError(f"{self.kind.value} must supply a score")
            if self.choice is not None:
                raise ValidationError(f"{self.kind.value} must not supply a choice")
            if not 0.0 <= self.score <= 1.0:
                raise ValidationError("score must be between 0.0 and 1.0")

    @classmethod
    def abstain(
        cls,
        kind: DecisionKind,
        reason: AbstentionReason,
        *,
        confidence: float = 0.0,
    ) -> Decision:
        """Build an abstention, the fail-closed answer."""
        return cls(
            kind=kind, outcome=DecisionOutcome.ABSTAINED, confidence=confidence, reason=reason
        )


def validate_against(request: DecisionRequest, decision: Decision) -> None:
    """Check a decision against the question that produced it.

    Raises :class:`ValidationError` when the provider answered a different kind
    than it was asked, or named a choice the caller never offered. Both are
    malformed output: the use case downgrades them to an abstention rather than
    propagating an answer nobody can safely act on.

    A probability distribution is checked the same way: for a choice kind every
    label must be one of the offered candidates. A distribution over options the
    caller never offered is not a distribution over the question that was asked,
    and displaying it beside the answer would attribute the vendor's invented
    option to us.
    """
    if decision.kind is not request.kind:
        raise ValidationError(
            f"provider answered {decision.kind.value} for a {request.kind.value} request"
        )
    if decision.outcome is DecisionOutcome.DECIDED and request.kind.is_choice:
        if decision.choice not in request.candidates:
            raise ValidationError(
                f"choice {decision.choice!r} is not one of the offered candidates"
            )
        offered = set(request.candidates)
        stray = [label for label, _ in decision.probabilities if label not in offered]
        if stray:
            raise ValidationError(
                f"probability labels {stray!r} are not among the offered candidates"
            )


__all__ = [
    "MAX_CANDIDATES",
    "MAX_CANDIDATE_LENGTH",
    "MAX_CORRELATION_LENGTH",
    "MAX_PROVIDER_NAME_LENGTH",
    "MAX_RATIONALE_LENGTH",
    "AbstentionReason",
    "Decision",
    "DecisionKind",
    "DecisionOutcome",
    "DecisionQuestion",
    "DecisionRequest",
    "generic_instruction",
    "score_rubric",
    "validate_against",
    "validate_provider_name",
]
