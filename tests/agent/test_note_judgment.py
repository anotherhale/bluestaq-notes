"""The evidence-backed note review: one authorized note, one closed question.

The demonstration scenario reads no record; this use case reads exactly one, so
the properties worth pinning are the ones that make that safe:

1. **Authorization is the existing one.** An unreadable note is ``404`` and the
   provider is never asked, so no fact about it can leak through an abstention.
2. **The provider is shown an envelope, not the note.** Content travels only
   under the explicit ``excerpts`` scope, and then only bounded plain text.
3. **The question is closed.** Wording, answer shape and candidates come from
   the domain catalogue; a caller names a question, never writes one.
4. **Nothing is written.** The note's version is unchanged after a review, and
   the result carries no field that could be read as a grant.
"""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session, sessionmaker

from notes_service.application.errors import ResourceNotFound
from notes_service.application.use_cases.authorization_policy import DefaultAuthorizationProvider
from notes_service.application.use_cases.decisioning import EvaluateDecision
from notes_service.application.use_cases.note_judgment import (
    SCOPE_EXCERPTS,
    SCOPE_NONE,
    ReviewNoteWithJudgment,
    plain_text,
)
from notes_service.application.use_cases.notes import CreateNote, GetNote
from notes_service.domain.agent.context import MAX_FIELD_VALUE_LENGTH
from notes_service.domain.agent.decisioning import (
    AbstentionReason,
    Decision,
    DecisionOutcome,
    DecisionQuestion,
    DecisionRequest,
)
from notes_service.domain.identity.principal import Principal
from notes_service.domain.identity.value_objects import Email, UserId
from notes_service.infrastructure.db.seed import DEMO_USERS
from notes_service.infrastructure.db.uow import SqlAlchemyUnitOfWork
from notes_service.infrastructure.decisioning.stub import StubDecisionProvider
from notes_service.infrastructure.security.clock import SystemClock

pytestmark = pytest.mark.usefixtures("seeded")

ALICE = UserId(DEMO_USERS[0].id)
BOB = UserId(DEMO_USERS[1].id)


def principal_for(user_id: UserId) -> Principal:
    return Principal(
        user_id=user_id,
        email=Email(f"{user_id}@example.com"),
        display_name="Caller",
        provider="demo",
        subject=str(user_id),
    )


class _RecordingProvider:
    """Answers with a fixed decision and records every request it was shown."""

    def __init__(self, *, confidence: float = 0.9, choice: str | None = None) -> None:
        self.requests: list[DecisionRequest] = []
        self._confidence = confidence
        self._choice = choice

    @property
    def name(self) -> str:
        return "recording"

    def decide(self, request: DecisionRequest) -> Decision:
        self.requests.append(request)
        choice = self._choice
        if choice is None and request.candidates:
            choice = request.candidates[0]
        return Decision(
            kind=request.kind,
            outcome=DecisionOutcome.DECIDED,
            confidence=self._confidence,
            choice=choice,
        )


class Harness:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self.session_factory = session_factory
        self.authorization = DefaultAuthorizationProvider()
        self.clock = SystemClock()

    def uow(self) -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(self.session_factory)

    def create_note(self, principal: Principal, *, title: str, content: str) -> str:
        note = CreateNote(
            uow_factory=self.uow, authorization=self.authorization, clock=self.clock
        ).run(principal, title=title, content=content)
        return str(note.id)

    def review(
        self,
        principal: Principal,
        *,
        note_id: str,
        provider: object | None = None,
        scope: str = SCOPE_NONE,
        enabled: bool = True,
        min_confidence: float = 0.0,
        question: DecisionQuestion = DecisionQuestion.SHARING_RISK_CATEGORY,
    ):
        evaluator = EvaluateDecision(
            provider=provider or StubDecisionProvider(),
            enabled=enabled,
            min_confidence=min_confidence,
        )
        use_case = ReviewNoteWithJudgment(
            uow_factory=self.uow,
            authorization=self.authorization,
            clock=self.clock,
            evaluate_decision=evaluator,
            model="jev-1.13-free",
            judgment_scope=scope,
        )
        return use_case.run(principal, note_id=_note_id(note_id), question=question)


def _note_id(value: str):  # type: ignore[no-untyped-def]
    from notes_service.domain.notes.value_objects import NoteId

    return NoteId.parse(value)


def test_the_owner_gets_an_advisory_naming_the_provider_and_model(harness: Harness) -> None:
    alice = principal_for(ALICE)
    note_id = harness.create_note(alice, title="Vendor renewal", content="<p>due in March</p>")
    provider = _RecordingProvider()

    result = harness.review(alice, note_id=note_id, provider=provider)

    assert result.accepted is True
    assert result.advisory_only is True
    assert result.provider_name == "recording"
    assert result.model == "jev-1.13-free"
    assert result.choice == "low_risk"
    assert result.note_id == note_id


def test_metadata_only_by_default_and_no_content_reaches_the_provider(
    harness: Harness,
) -> None:
    alice = principal_for(ALICE)
    note_id = harness.create_note(
        alice, title="Vendor renewal", content="<p>secret term: 12% uplift</p>"
    )
    provider = _RecordingProvider()

    result = harness.review(alice, note_id=note_id, provider=provider)

    assert "content_excerpt" not in result.state_fields
    assert "12%" not in result.state
    assert "12%" not in provider.requests[0].state.text  # type: ignore[union-attr]
    assert result.scope == SCOPE_NONE


def test_the_excerpts_scope_sends_bounded_plain_text(harness: Harness) -> None:
    alice = principal_for(ALICE)
    note_id = harness.create_note(
        alice,
        title="Vendor renewal",
        content="<p>renewal <strong>due</strong> in March</p>" + "<p>filler</p>" * 60,
    )
    provider = _RecordingProvider()

    result = harness.review(alice, note_id=note_id, provider=provider, scope=SCOPE_EXCERPTS)

    assert "content_excerpt" in result.state_fields
    sent = provider.requests[0].state.text  # type: ignore[union-attr]
    assert "<strong>" not in sent
    excerpt = plain_text("<p>renewal <strong>due</strong> in March</p>")
    assert excerpt == "renewal due in March"
    assert len(plain_text("x" * 5000)) == MAX_FIELD_VALUE_LENGTH
    # The cut is marked, so the provider is not answering a sentence that looks
    # finished, and the note review says the same thing the provider saw.
    assert plain_text("x" * 5000).endswith("\u2026")
    assert result.excerpt_truncated is True


def test_a_long_excerpt_is_sent_cut_and_marked_rather_than_withheld(harness: Harness) -> None:
    alice = principal_for(ALICE)
    note_id = harness.create_note(alice, title="Long", content="<p>" + "a" * 5000 + "</p>")
    provider = _RecordingProvider()

    result = harness.review(alice, note_id=note_id, provider=provider, scope=SCOPE_EXCERPTS)

    # The marker must fit inside the field cap. If it did not, the envelope would
    # classify the excerpt as over cap and withhold it, and the provider would be
    # asked about a note whose text it never saw.
    assert "content_excerpt" in result.state_fields
    assert result.over_cap_context_fields == ()
    sent = provider.requests[0].state.text  # type: ignore[union-attr]
    assert "\u2026" in sent
    assert result.excerpt_truncated is True


def test_a_short_excerpt_is_not_reported_as_truncated(harness: Harness) -> None:
    alice = principal_for(ALICE)
    note_id = harness.create_note(alice, title="Short", content="<p>renewal due in March</p>")
    provider = _RecordingProvider()

    result = harness.review(alice, note_id=note_id, provider=provider, scope=SCOPE_EXCERPTS)

    assert result.excerpt_truncated is False
    assert "\u2026" not in result.state


def test_metadata_only_review_never_claims_an_excerpt_was_cut(harness: Harness) -> None:
    alice = principal_for(ALICE)
    note_id = harness.create_note(alice, title="Long", content="<p>" + "a" * 5000 + "</p>")
    provider = _RecordingProvider()

    result = harness.review(alice, note_id=note_id, provider=provider, scope=SCOPE_NONE)

    # No text was sent, so the panel must not tell the reader an opinion is about
    # a cut passage: there is no passage, and the provider was asked about
    # metadata only.
    assert "content_excerpt" not in result.state_fields
    assert result.excerpt_truncated is False


def test_an_unreadable_note_is_not_found_and_the_provider_is_never_asked(
    harness: Harness,
) -> None:
    alice = principal_for(ALICE)
    bob = principal_for(BOB)
    note_id = harness.create_note(alice, title="Private", content="<p>alice only</p>")
    provider = _RecordingProvider()

    with pytest.raises(ResourceNotFound):
        harness.review(bob, note_id=note_id, provider=provider)

    assert provider.requests == []


def test_a_missing_note_is_not_found(harness: Harness) -> None:
    with pytest.raises(ResourceNotFound):
        harness.review(principal_for(ALICE), note_id="11111111-2222-3333-4444-555555555555")


def test_a_question_outside_the_closed_set_is_rejected(harness: Harness) -> None:
    alice = principal_for(ALICE)
    note_id = harness.create_note(alice, title="x", content="<p>y</p>")

    with pytest.raises(ValueError):
        harness.review(
            alice,
            note_id=note_id,
            question=DecisionQuestion.PURPOSE_CONSISTENCY,
        )


def test_low_confidence_is_an_abstention_with_an_explanation(harness: Harness) -> None:
    alice = principal_for(ALICE)
    note_id = harness.create_note(alice, title="x", content="<p>y</p>")

    result = harness.review(
        alice,
        note_id=note_id,
        provider=_RecordingProvider(confidence=0.2),
        min_confidence=0.8,
    )

    assert result.accepted is False
    assert result.abstention_reason is AbstentionReason.LOW_CONFIDENCE
    assert "below the threshold" in result.explanation


def test_disabled_decisioning_says_so_rather_than_guessing(harness: Harness) -> None:
    alice = principal_for(ALICE)
    note_id = harness.create_note(alice, title="x", content="<p>y</p>")

    result = harness.review(alice, note_id=note_id, enabled=False)

    assert result.accepted is False
    assert result.abstention_reason is AbstentionReason.DISABLED


def test_a_disabled_review_never_claims_an_excerpt_was_cut(harness: Harness) -> None:
    alice = principal_for(ALICE)
    note_id = harness.create_note(alice, title="Long", content="<p>" + "a" * 5000 + "</p>")

    result = harness.review(alice, note_id=note_id, scope=SCOPE_EXCERPTS, enabled=False)

    # The scope says the text *may* travel, but the switch that would send it is
    # off, so nothing left the process and the response must not say a cut
    # passage did.
    assert result.abstention_reason is AbstentionReason.DISABLED
    assert result.excerpt_truncated is False


def test_a_review_never_modifies_the_note(harness: Harness) -> None:
    alice = principal_for(ALICE)
    note_id = harness.create_note(alice, title="x", content="<p>y</p>")
    before = GetNote(
        uow_factory=harness.uow, authorization=harness.authorization, clock=harness.clock
    ).run(alice, note_id=_note_id(note_id))

    harness.review(alice, note_id=note_id, provider=_RecordingProvider())

    after = GetNote(
        uow_factory=harness.uow, authorization=harness.authorization, clock=harness.clock
    ).run(alice, note_id=_note_id(note_id))
    assert after.version == before.version
    assert after.content == before.content


@pytest.fixture
def harness(engine: object) -> Harness:
    from sqlalchemy.orm import sessionmaker

    return Harness(sessionmaker(bind=engine, expire_on_commit=False))  # type: ignore[arg-type]
