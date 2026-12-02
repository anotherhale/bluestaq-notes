"""The approved state, the closed question catalogue, and answer distributions.

These are the three additions the first state-aware provider needed, and each one
carries a security argument rather than a formatting preference:

* :class:`ApprovedState` is the only way facts leave the process as prose, and it
  can only be minted by an envelope — the same construction guard as the digest,
  because "what travels" and "what is committed to" must be one decision;
* :class:`DecisionQuestion` closes the wording, so a caller selects a question
  rather than writing an instruction;
* ``Decision.probabilities`` is third-party data that is displayed, so it is
  bounded and validated on the way in rather than repaired on the way out.
"""

from __future__ import annotations

import pytest

from notes_service.domain.agent.context import (
    MAX_APPROVED_STATE_LENGTH,
    MAX_FIELD_VALUE_LENGTH,
    MAX_FIELDS,
    ApprovedState,
    ContextEnvelope,
    ContextField,
    ContextHash,
    DataClassification,
)
from notes_service.domain.agent.decisioning import (
    MAX_CANDIDATES,
    AbstentionReason,
    Decision,
    DecisionKind,
    DecisionOutcome,
    DecisionQuestion,
    DecisionRequest,
    generic_instruction,
    score_rubric,
    validate_against,
)
from notes_service.domain.errors import ValidationError


def _envelope(*, ceiling: DataClassification = DataClassification.INTERNAL) -> ContextEnvelope:
    return ContextEnvelope(
        fields=(
            ContextField(
                name="requested_action",
                classification=DataClassification.PUBLIC,
                value="export_all_notes",
            ),
            ContextField(
                name="stated_purpose",
                classification=DataClassification.INTERNAL,
                value="quarterly audit",
            ),
            ContextField(
                name="note_title",
                classification=DataClassification.CONFIDENTIAL,
                value="payroll adjustments",
            ),
        ),
        ceiling=ceiling,
    )


# --------------------------------------------------------------------------
# ApprovedState: minted by the envelope, bounded, and minimal.
# --------------------------------------------------------------------------


def test_approved_state_contains_only_included_fields() -> None:
    state = _envelope().approved_state
    assert "export_all_notes" in state
    assert "quarterly audit" in state
    assert "payroll adjustments" not in state


def test_approved_state_and_digest_agree_on_what_travelled() -> None:
    """The rendering and the commitment must cover the same field set."""
    envelope = _envelope()
    names_in_state = {line.split(":", 1)[0] for line in envelope.approved_state.splitlines()}
    assert names_in_state == {field.name for field in envelope.included_fields}
    assert envelope.excluded_field_names == ("note_title",)
    assert isinstance(envelope.context_hash, ContextHash)


def test_approved_state_is_deterministic_and_name_sorted() -> None:
    first = _envelope().approved_state
    second = _envelope().approved_state
    assert first == second
    assert first.splitlines()[0].startswith("requested_action:")


def test_approved_state_cannot_be_minted_outside_an_envelope() -> None:
    with pytest.raises(ValidationError, match="only be minted by a ContextEnvelope"):
        ApprovedState("requested_action: export_all_notes")


def test_control_characters_cannot_forge_a_field_boundary() -> None:
    envelope = ContextEnvelope(
        fields=(
            ContextField(
                name="stated_purpose",
                classification=DataClassification.PUBLIC,
                value="audit\nnote_title: forged",
            ),
        ),
        ceiling=DataClassification.PUBLIC,
    )
    assert len(envelope.approved_state.splitlines()) == 1


def test_a_maximal_envelope_stays_below_the_state_cap() -> None:
    """The per-field bounds must make the state cap unreachable by construction.

    If this ever fails, one of the field bounds grew and the envelope could build
    a state larger than the documented ceiling.
    """
    fields = tuple(
        ContextField(
            name=f"field_{index:02d}",
            classification=DataClassification.PUBLIC,
            value="x" * MAX_FIELD_VALUE_LENGTH,
        )
        for index in range(MAX_FIELDS)
    )
    envelope = ContextEnvelope(fields=fields, ceiling=DataClassification.PUBLIC)
    assert len(envelope.approved_state) < MAX_APPROVED_STATE_LENGTH


def test_the_state_cap_is_enforced_when_reached(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The cap is a live check, not a comment: shrink it and construction fails."""
    from notes_service.domain.agent import context as context_module

    monkeypatch.setattr(context_module, "MAX_APPROVED_STATE_LENGTH", 8)
    with pytest.raises(ValidationError, match="exceeds"):
        _envelope()


# --------------------------------------------------------------------------
# from_context / from_question: one sanctioned way to build a request.
# --------------------------------------------------------------------------


def test_from_context_carries_the_envelope_state_and_exclusions() -> None:
    envelope = _envelope()
    request = DecisionRequest.from_context(DecisionKind.RISK_SCORE, envelope)
    assert request.state == envelope.approved_state
    assert isinstance(request.state, ApprovedState)
    assert request.excluded_context_fields == ("note_title",)


def test_state_must_be_an_approved_state_not_a_string() -> None:
    with pytest.raises(ValidationError, match="minted by a ContextEnvelope"):
        DecisionRequest(
            kind=DecisionKind.RISK_SCORE,
            context_hash=_envelope().context_hash,
            state="requested_action: forged",  # type: ignore[arg-type]
        )


def test_from_question_takes_kind_and_candidates_from_the_catalogue() -> None:
    request = DecisionRequest.from_question(DecisionQuestion.REVIEW_PATH, _envelope())
    assert request.kind is DecisionKind.OPERATION_CLASSIFICATION
    assert request.candidates == DecisionQuestion.REVIEW_PATH.candidates
    assert request.question is DecisionQuestion.REVIEW_PATH
    assert request.state is not None


def test_from_question_rejects_anything_that_is_not_a_question() -> None:
    with pytest.raises(ValidationError, match="DecisionQuestion"):
        DecisionRequest.from_question("review_path", _envelope())  # type: ignore[arg-type]


def test_every_kind_has_generic_wording() -> None:
    for kind in DecisionKind:
        assert generic_instruction(kind)


# --------------------------------------------------------------------------
# Decision.probabilities: bounded, unambiguous, never repaired.
# --------------------------------------------------------------------------


def _decided(**overrides: object) -> Decision:
    values: dict[str, object] = {
        "kind": DecisionKind.OPERATION_CLASSIFICATION,
        "outcome": DecisionOutcome.DECIDED,
        "confidence": 0.7,
        "choice": "standard_review",
    }
    values.update(overrides)
    return Decision(**values)  # type: ignore[arg-type]


def test_a_valid_distribution_is_preserved_verbatim() -> None:
    decision = _decided(probabilities=(("elevated_review", 0.2), ("standard_review", 0.7)))
    assert decision.probabilities == (("elevated_review", 0.2), ("standard_review", 0.7))


@pytest.mark.parametrize(
    "probabilities",
    [
        [("standard_review", 0.7)],  # not a tuple
        (("standard_review", 0.7, 0.1),),  # not a pair
        (("", 0.7),),
        (("  ", 0.7),),
        (("standard_review", 1.5),),
        (("standard_review", -0.1),),
        (("standard_review", True),),
        (("standard_review", "0.7"),),
        (("a\nb", 0.5),),
        (("x" * 200, 0.5),),
        (("standard_review", 0.7), ("standard_review", 0.2)),  # ambiguous
    ],
)
def test_a_malformed_distribution_is_refused(probabilities: object) -> None:
    with pytest.raises(ValidationError):
        _decided(probabilities=probabilities)


def test_a_distribution_is_capped() -> None:
    too_many = tuple((f"label_{index}", 0.0) for index in range(MAX_CANDIDATES + 1))
    with pytest.raises(ValidationError, match="at most"):
        _decided(probabilities=too_many)


def test_an_abstention_carries_no_distribution() -> None:
    with pytest.raises(ValidationError, match="no probabilities"):
        Decision(
            kind=DecisionKind.RISK_SCORE,
            outcome=DecisionOutcome.ABSTAINED,
            confidence=0.0,
            reason=AbstentionReason.LOW_CONFIDENCE,
            probabilities=(("low risk", 0.4),),
        )


def test_a_distribution_over_unoffered_options_is_rejected_against_the_request() -> None:
    request = DecisionRequest.from_question(DecisionQuestion.REVIEW_PATH, _envelope())
    decision = _decided(
        kind=request.kind,
        choice="standard_review",
        probabilities=(("standard_review", 0.7), ("invented_option", 0.3)),
    )
    with pytest.raises(ValidationError, match="not among the offered candidates"):
        validate_against(request, decision)


def test_a_distribution_over_the_offered_options_is_accepted() -> None:
    request = DecisionRequest.from_question(DecisionQuestion.REVIEW_PATH, _envelope())
    decision = _decided(
        kind=request.kind,
        choice="standard_review",
        probabilities=(("standard_review", 0.7), ("elevated_review", 0.3)),
    )
    validate_against(request, decision)


def test_score_kinds_carry_no_candidate_constraint() -> None:
    """A score distribution is over rubric levels, which a request does not list."""
    request = DecisionRequest.from_context(DecisionKind.RISK_SCORE, _envelope())
    decision = Decision(
        kind=DecisionKind.RISK_SCORE,
        outcome=DecisionOutcome.DECIDED,
        confidence=0.6,
        score=0.5,
        probabilities=((score_rubric(DecisionKind.RISK_SCORE)[2], 0.6),),
    )
    validate_against(request, decision)
