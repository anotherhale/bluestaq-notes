"""Ask a judgment service for a second opinion about one note the caller can read.

This is the evidence-backed counterpart to
:mod:`notes_service.application.use_cases.decisioning_demo`. The demonstration
scenario reads no record; this one reads exactly one, and only one the caller is
already allowed to open:

* **Authorization happens first and is the existing one.** The note is loaded
  through :meth:`UseCase._load_note_for_read`, so an unreadable note is ``404``
  and no fact about it reaches the provider.
* **The provider is shown an envelope, not a note.** Facts are classified and
  handed to :class:`ContextEnvelope.from_candidates`, which decides what travels.
  Note text is included only when ``judgment_scope`` is ``excerpts`` — the same
  disclosure switch Ask uses — and then only a bounded plain-text excerpt.
* **The question is closed.** The caller chooses *which* question from a fixed
  subset of :class:`DecisionQuestion`; the wording, the answer shape and the
  candidate set come from the domain catalogue.
* **Nothing here can grant anything.** The result is an advisory opinion with the
  application's own reason for accepting or withholding it. No note is modified,
  no permission is read or written, and the approval workflow is untouched.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from notes_service.application.use_cases.base import UseCase
from notes_service.application.use_cases.decisioning import DecisionEvaluation, EvaluateDecision
from notes_service.application.use_cases.multi_note_context import (
    AssembledContext,
    ContextSource,
    MultiNoteContextAssembler,
)
from notes_service.domain.agent.context import (
    MAX_FIELD_VALUE_LENGTH,
    SCOPE_EXCERPTS,
    SCOPE_NONE,
    ContextEnvelope,
    DataClassification,
    plain_text,
    plain_text_is_truncated,
)
from notes_service.domain.agent.decisioning import (
    AbstentionReason,
    DecisionQuestion,
    DecisionRequest,
)
from notes_service.domain.identity.principal import Principal
from notes_service.domain.notes.note import Note
from notes_service.domain.notes.value_objects import NoteId

#: The questions a note review may ask. A closed subset, not the whole catalogue:
#: the other questions describe requests and approvals, and asking them about a
#: note would produce an answer to a question nobody posed.
NOTE_QUESTIONS: tuple[DecisionQuestion, ...] = (
    DecisionQuestion.SHARING_RISK_CATEGORY,
    DecisionQuestion.SCRUTINY_REQUIRED,
)

DEFAULT_NOTE_QUESTION = DecisionQuestion.SHARING_RISK_CATEGORY


def excerpt_is_truncated(content: str) -> bool:
    """Whether the excerpt sent for this note was cut, so the answer can say so."""
    return plain_text_is_truncated(content, MAX_FIELD_VALUE_LENGTH)


@dataclass(frozen=True, slots=True)
class NoteJudgment:
    """One advisory opinion about one note, with the evidence behind it."""

    note_id: str
    note_version: int
    question: str
    prompt: str
    advisory_only: bool
    provider_name: str
    model: str | None
    enabled: bool
    outcome: str
    accepted: bool
    confidence: float
    threshold: float
    score: float | None
    choice: str | None
    probabilities: tuple[tuple[str, float], ...]
    abstention_reason: AbstentionReason | None
    explanation: str
    context_hash: str
    latency_ms: float
    scope: str
    state: str
    state_fields: tuple[str, ...]
    excluded_context_fields: tuple[str, ...]
    over_cap_context_fields: tuple[str, ...]
    excerpt_truncated: bool
    #: The adapter kind (``stub``, ``http``, ``mcp``, ``systemone``). Distinct
    #: from ``provider_name``: "a provider is configured" and "a vendor answered"
    #: are different claims.
    provider_mode: str = "stub"
    #: Whether this review assembled more than the anchor note.
    multi_note: bool = False
    anchor: ContextSource | None = None
    sources: tuple[ContextSource, ...] = ()
    context_truncated: bool = False


class ReviewNoteWithJudgment(UseCase):
    """Ask the configured provider one closed question about one authorized note."""

    def __init__(
        self,
        *,
        evaluate_decision: EvaluateDecision,
        model: str | None = None,
        judgment_scope: str = SCOPE_NONE,
        provider_mode: str = "stub",
        multi_note_context: MultiNoteContextAssembler | None = None,
        **base: object,
    ) -> None:
        super().__init__(**base)  # type: ignore[arg-type]
        if judgment_scope not in {SCOPE_NONE, SCOPE_EXCERPTS}:
            raise ValueError(f"unknown judgment scope: {judgment_scope!r}")
        self._evaluate_decision = evaluate_decision
        self._model = model
        self._judgment_scope = judgment_scope
        self._provider_mode = provider_mode
        self._multi_note_context = multi_note_context

    @property
    def provider_name(self) -> str:
        return self._evaluate_decision.provider_name

    @property
    def enabled(self) -> bool:
        return self._evaluate_decision.enabled

    @property
    def model(self) -> str | None:
        return self._model

    @property
    def scope(self) -> str:
        return self._judgment_scope

    def run(
        self,
        principal: Principal,
        *,
        note_id: NoteId,
        question: DecisionQuestion = DEFAULT_NOTE_QUESTION,
    ) -> NoteJudgment:
        if question not in NOTE_QUESTIONS:
            # A closed set, and the caller's error is theirs: naming a question
            # this use case does not ask is invalid input, not a missing record.
            raise ValueError("question is not available for a note review")

        assembled: AssembledContext | None = None
        with self._uow_factory() as uow:
            note = self._load_note_for_read(uow, principal=principal, note_id=note_id)
            # Detach the facts this use case needs before the session closes;
            # the provider call must not run inside an open transaction.
            if self._multi_note_context is not None:
                assembled = self._multi_note_context.assemble(
                    uow,
                    principal=principal,
                    anchor=note,
                    question=question,
                    scope=self._judgment_scope,
                )
                facts = assembled.facts
                note_version = int(note.version)
                excerpt_truncated = assembled.anchor.excerpt_truncated
            else:
                facts = _facts(note, principal=principal, scope=self._judgment_scope)
                note_version = int(note.version)
                excerpt_truncated = (
                    self.enabled
                    and self._judgment_scope == SCOPE_EXCERPTS
                    and excerpt_is_truncated(str(note.content))
                )
            uow.commit()

        envelope = ContextEnvelope.from_candidates(facts)
        evaluation = self._evaluate_decision.run(DecisionRequest.from_question(question, envelope))
        return _judgment(
            note_id=str(note_id),
            note_version=note_version,
            question=question,
            evaluation=evaluation,
            envelope=envelope,
            model=self._model,
            scope=self._judgment_scope,
            enabled=self.enabled,
            excerpt_truncated=excerpt_truncated,
            provider_mode=self._provider_mode,
            assembled=assembled,
        )


def _facts(
    note: Note, *, principal: Principal, scope: str
) -> tuple[tuple[str, DataClassification, str], ...]:
    """The classified facts a provider may be shown about this note.

    Everything here is derived from the note the caller just proved they may
    read, or from the caller's own relationship to it. No user id, no note id and
    no organisation id is included: the vendor has no use for an identifier and a
    reference is the only thing that cannot leak.
    """
    permissions = note.permissions
    is_owner = note.owner_id == principal.user_id
    collaborators = sum(1 for permission in permissions if permission.user_id != principal.user_id)
    updated_at: datetime = note.updated_at
    age_days = max(0, (datetime.now(updated_at.tzinfo) - updated_at).days)
    content = note.content
    title = note.title

    facts: list[tuple[str, DataClassification, str]] = [
        ("note_title", DataClassification.INTERNAL, str(title)),
        ("note_age_days", DataClassification.INTERNAL, str(age_days)),
        (
            "sharing_scope",
            DataClassification.PUBLIC,
            "owner_only" if not permissions else "shared",
        ),
        ("collaborator_count", DataClassification.INTERNAL, str(collaborators)),
        ("caller_is_owner", DataClassification.PUBLIC, "true" if is_owner else "false"),
    ]
    if scope == SCOPE_EXCERPTS:
        facts.append(("content_excerpt", DataClassification.INTERNAL, plain_text(str(content))))
    return tuple(facts)


def _judgment(
    *,
    note_id: str,
    note_version: int,
    question: DecisionQuestion,
    evaluation: DecisionEvaluation,
    envelope: ContextEnvelope,
    model: str | None,
    scope: str,
    enabled: bool,
    excerpt_truncated: bool,
    provider_mode: str,
    assembled: AssembledContext | None,
) -> NoteJudgment:
    decision = evaluation.decision
    return NoteJudgment(
        note_id=note_id,
        note_version=note_version,
        question=question.value,
        prompt=question.instruction,
        advisory_only=True,
        provider_name=evaluation.provider_name,
        model=model,
        enabled=enabled,
        outcome=decision.outcome.value,
        accepted=evaluation.is_decided,
        confidence=decision.confidence,
        threshold=evaluation.threshold,
        score=evaluation.score,
        choice=evaluation.choice,
        probabilities=decision.probabilities,
        abstention_reason=evaluation.abstention_reason,
        explanation=_explain(evaluation),
        context_hash=evaluation.context_hash,
        latency_ms=evaluation.latency_ms,
        scope=scope,
        state=envelope.approved_state.text,
        state_fields=tuple(sorted(field.name for field in envelope.included_fields)),
        excluded_context_fields=envelope.excluded_field_names,
        over_cap_context_fields=envelope.over_cap_field_names,
        excerpt_truncated=excerpt_truncated,
        provider_mode=provider_mode,
        multi_note=assembled is not None,
        anchor=assembled.anchor if assembled is not None else None,
        sources=assembled.sources if assembled is not None else (),
        context_truncated=assembled.truncated if assembled is not None else False,
    )


def _explain(evaluation: DecisionEvaluation) -> str:
    """Why the application used the opinion, or refused to — in one sentence."""
    if evaluation.is_decided:
        return (
            f"Advisory only: confidence {evaluation.decision.confidence:.2f} is at or above "
            f"the threshold {evaluation.threshold:.2f}. Authorization is unchanged and a "
            "human still decides."
        )
    reason = evaluation.abstention_reason
    if reason is AbstentionReason.DISABLED:
        return "Withheld: decisioning is disabled, so no provider was asked."
    if reason is AbstentionReason.LOW_CONFIDENCE:
        return (
            f"Withheld: confidence {evaluation.decision.confidence:.2f} is below the "
            f"threshold {evaluation.threshold:.2f}, so this is treated as no opinion."
        )
    if reason is AbstentionReason.PROVIDER_REFUSED:
        return "Withheld: the provider declined to answer, so there is no opinion."
    if reason is AbstentionReason.PROVIDER_ERROR:
        return "Withheld: the provider could not be reached or returned an HTTP error."
    if reason is AbstentionReason.MALFORMED_OUTPUT:
        return "Withheld: the answer did not satisfy the decision contract and was discarded."
    return "Withheld: no usable opinion was formed."


__all__ = [
    "DEFAULT_NOTE_QUESTION",
    "NOTE_QUESTIONS",
    "NoteJudgment",
    "ReviewNoteWithJudgment",
    "excerpt_is_truncated",
    "plain_text",
]
