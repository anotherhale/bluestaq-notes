"""A live demonstration of the judgment path, with synthetic, approved state.

This use case exists to answer one question a reviewer can otherwise only take on
trust: *what actually leaves the process when the platform asks a vendor for an
opinion, and what comes back?*

It is deliberately small and deliberately synthetic.

* **No record is read.** The facts below are written into this file, so the
  demonstration cannot disclose a note, a user, or an organisation even by
  accident, and it runs on an empty database.
* **The state is assembled the normal way.** Each scenario is a list of named,
  classified :class:`ContextField` values fed to
  :class:`ContextEnvelope.from_candidates`, exactly as a production caller would.
  The envelope decides what travels; this module does not get a shortcut.
* **Each question is one bounded request.** The port asks one question per call,
  so a scenario with three questions is three evaluations. Batching them into one
  vendor call would need a multi-answer port, which is a larger change than this
  demonstration justifies.
* **Nothing here can grant anything.** A scenario returns advisory numbers and
  the reason the application accepted or withheld them. There is no field in the
  result that could be mistaken for an approval, and no use case is invoked that
  could act on one.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from notes_service.application.use_cases.decisioning import DecisionEvaluation, EvaluateDecision
from notes_service.domain.agent.context import ContextEnvelope, DataClassification
from notes_service.domain.agent.decisioning import (
    AbstentionReason,
    DecisionQuestion,
    DecisionRequest,
)
from notes_service.domain.identity.principal import Principal


class DemoScenario(StrEnum):
    """The demonstrations a caller may run. A closed set: no free-text scenario."""

    ADMIN_ACCESS_REVIEW = "admin_access_review"
    NOTE_SHARE_RISK = "note_share_risk"

    @property
    def label(self) -> str:
        """The human-readable name of the scenario."""
        return _SCENARIO_LABELS[self]


_SCENARIO_LABELS: dict[DemoScenario, str] = {
    DemoScenario.ADMIN_ACCESS_REVIEW: "Administrative access review",
    DemoScenario.NOTE_SHARE_RISK: "Note-sharing risk",
}


#: The approved facts for scenario A. Every value is synthetic, short, and
#: classified: a reference or a count, never note content, never an identifier
#: that could be resolved outside this file.
_ADMIN_ACCESS_FIELDS: tuple[tuple[str, DataClassification, str], ...] = (
    ("requested_action", DataClassification.PUBLIC, "export_all_notes"),
    ("requested_scope", DataClassification.PUBLIC, "all notes in the tenant"),
    ("actor_role", DataClassification.PUBLIC, "team_administrator"),
    ("request_channel", DataClassification.PUBLIC, "in-app admin console"),
    ("stated_purpose", DataClassification.INTERNAL, "quarterly customer onboarding audit"),
    ("account_age_days", DataClassification.INTERNAL, "14"),
    ("prior_denials_30d", DataClassification.INTERNAL, "0"),
    ("requires_human_approval", DataClassification.PUBLIC, "true"),
)

_ADMIN_ACCESS_QUESTIONS: tuple[DecisionQuestion, ...] = (
    DecisionQuestion.PURPOSE_CONSISTENCY,
    DecisionQuestion.SCRUTINY_REQUIRED,
    DecisionQuestion.REVIEW_PATH,
)

#: The approved facts for scenario B. Note what is absent: no note id, no title,
#: no owner, no recipient identities, no organisation name. The classification and
#: the shape of the sharing are what the judgment needs.
_NOTE_SHARE_FIELDS: tuple[tuple[str, DataClassification, str], ...] = (
    ("note_classification", DataClassification.PUBLIC, "internal"),
    ("sharing_scope", DataClassification.PUBLIC, "team"),
    ("stated_purpose", DataClassification.INTERNAL, "cross-team incident review"),
    ("recipient_count", DataClassification.INTERNAL, "4"),
    ("contains_personal_data", DataClassification.INTERNAL, "false"),
    ("note_age_days", DataClassification.INTERNAL, "120"),
    ("initiated_by_owner", DataClassification.PUBLIC, "true"),
)

_NOTE_SHARE_QUESTIONS: tuple[DecisionQuestion, ...] = (
    DecisionQuestion.SHARING_CLASSIFICATION_FIT,
    DecisionQuestion.SHARING_RISK_CATEGORY,
)


@dataclass(frozen=True, slots=True)
class ScenarioQuestionResult:
    """One question, its answer, and why the application acted on it or not."""

    question: str
    prompt: str
    kind: str
    outcome: str
    accepted: bool
    confidence: float
    score: float | None
    choice: str | None
    probabilities: tuple[tuple[str, float], ...]
    abstention_reason: AbstentionReason | None
    threshold: float
    explanation: str
    context_hash: str
    latency_ms: float


@dataclass(frozen=True, slots=True)
class ScenarioResult:
    """A scenario's questions plus the exact state that was sent."""

    scenario: str
    title: str
    #: Who ran the demonstration. Attribution only: the scenario reads no record,
    #: so the principal grants no access and is never used to filter anything.
    requested_by: str
    provider_name: str
    model: str | None
    enabled: bool
    #: The approved state, verbatim. Synthetic by construction, and showing it is
    #: the point: a reviewer can see there is no note content, no credential, no
    #: internal id and no unfiltered organisation data in it.
    state: str
    state_fields: tuple[str, ...]
    excluded_context_fields: tuple[str, ...]
    over_cap_context_fields: tuple[str, ...]
    questions: tuple[ScenarioQuestionResult, ...]


class RunDecisioningScenario:
    """Ask the configured provider the questions of one synthetic scenario."""

    def __init__(
        self,
        *,
        evaluate_decision: EvaluateDecision,
        model: str | None = None,
    ) -> None:
        self._evaluate_decision = evaluate_decision
        self._model = model

    @property
    def provider_name(self) -> str:
        return self._evaluate_decision.provider_name

    @property
    def enabled(self) -> bool:
        return self._evaluate_decision.enabled

    @property
    def model(self) -> str | None:
        return self._model

    def run(self, principal: Principal, *, scenario: DemoScenario) -> ScenarioResult:
        """Run one scenario on behalf of an authenticated caller.

        ``principal`` is required by the platform's use-case convention (the
        caller is always the first argument and always comes from authentication,
        never from a body) and is recorded as attribution. It is deliberately not
        used for authorization: nothing here reads or changes a record, so there
        is no object to check access to.
        """
        if not isinstance(scenario, DemoScenario):
            raise ValueError("unknown decisioning scenario")
        fields, questions = _SCENARIO_DEFINITIONS[scenario]
        envelope = ContextEnvelope.from_candidates(fields)

        results = tuple(
            _result(question, self._evaluate_decision.run(_request(question, envelope)))
            for question in questions
        )
        return ScenarioResult(
            scenario=scenario.value,
            title=scenario.label,
            requested_by=str(principal.user_id),
            provider_name=self.provider_name,
            model=self._model,
            enabled=self.enabled,
            state=envelope.approved_state.text,
            state_fields=tuple(sorted(field.name for field in envelope.included_fields)),
            excluded_context_fields=envelope.excluded_field_names,
            over_cap_context_fields=envelope.over_cap_field_names,
            questions=results,
        )


_SCENARIO_DEFINITIONS: dict[
    DemoScenario,
    tuple[tuple[tuple[str, DataClassification, str], ...], tuple[DecisionQuestion, ...]],
] = {
    DemoScenario.ADMIN_ACCESS_REVIEW: (_ADMIN_ACCESS_FIELDS, _ADMIN_ACCESS_QUESTIONS),
    DemoScenario.NOTE_SHARE_RISK: (_NOTE_SHARE_FIELDS, _NOTE_SHARE_QUESTIONS),
}


def _request(question: DecisionQuestion, envelope: ContextEnvelope) -> DecisionRequest:
    """One question about one envelope, with no correlation id.

    A correlation id is an internal platform fact and the vendor has no need for
    it, so the demonstration does not hand one over. The digest still ties the
    answer to its inputs for our own audit.
    """
    return DecisionRequest.from_question(question, envelope)


def _result(question: DecisionQuestion, evaluation: DecisionEvaluation) -> ScenarioQuestionResult:
    decision = evaluation.decision
    return ScenarioQuestionResult(
        question=question.value,
        prompt=question.instruction,
        kind=decision.kind.value,
        outcome=decision.outcome.value,
        accepted=evaluation.is_decided,
        confidence=decision.confidence,
        score=evaluation.score,
        choice=evaluation.choice,
        probabilities=decision.probabilities,
        abstention_reason=evaluation.abstention_reason,
        threshold=evaluation.threshold,
        explanation=_explain(evaluation),
        context_hash=evaluation.context_hash,
        latency_ms=evaluation.latency_ms,
    )


def _explain(evaluation: DecisionEvaluation) -> str:
    """Why the application used the number, or refused to.

    The reason is the part a reviewer actually needs: "abstained" alone does not
    distinguish a provider that was switched off from one that answered with a
    coin flip, and those call for different operator action.
    """
    confidence = evaluation.decision.confidence
    threshold = evaluation.threshold
    if evaluation.is_decided:
        return (
            f"Accepted as advice: confidence {confidence:.2f} is at or above the "
            f"application threshold {threshold:.2f}. The human still decides."
        )
    reason = evaluation.abstention_reason
    if reason is AbstentionReason.DISABLED:
        return (
            "Withheld: decisioning is disabled, so no provider was asked and "
            "deterministic behaviour applies."
        )
    if reason is AbstentionReason.LOW_CONFIDENCE:
        return (
            f"Withheld: confidence {confidence:.2f} is below the application threshold "
            f"{threshold:.2f}, so the answer is treated as no opinion rather than a weak one."
        )
    if reason is AbstentionReason.PROVIDER_ERROR:
        return "Withheld: the provider could not be reached or returned an HTTP error."
    if reason is AbstentionReason.MALFORMED_OUTPUT:
        return (
            "Withheld: the provider's answer did not satisfy the decision contract, "
            "so it was discarded rather than repaired."
        )
    return "Withheld: no usable opinion was formed."


__all__ = [
    "DemoScenario",
    "RunDecisioningScenario",
    "ScenarioQuestionResult",
    "ScenarioResult",
]
