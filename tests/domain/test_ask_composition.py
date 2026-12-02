"""The deterministic composer's ordering and abstention rules.

Two rules carry the product's honesty requirements, and both are easy to break
without any test noticing, because a reordered list still looks like an answer:

* A question that names a theme is answered with that theme first. The showcase
  follow-up ("which team owns the observability work?") otherwise led with
  security, because a longer history pulled in themes with more sources.
* A question that names no theme is not reordered at all, so the survey answer
  keeps its evidence-led priority.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from notes_service.application.composition.deterministic import DeterministicAnswerComposer
from notes_service.application.ports.answer_composition import (
    CompositionBrief,
    EvidenceRef,
)
from notes_service.domain.ask.evidence import EvidenceItem
from notes_service.domain.ask.topics import Topic

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _item(
    note_id: str,
    *,
    topic: Topic,
    excerpt: str,
    relevance: float,
    age_days: int = 1,
) -> EvidenceItem:
    return EvidenceItem(
        note_id=note_id,
        title=f"Note {note_id}",
        owner_display_name="Alex Morgan",
        owner_is_caller=True,
        updated_at=NOW - timedelta(days=age_days),
        section="Findings",
        excerpt=excerpt,
        topic=topic,
        relevance=relevance,
    )


def _brief(question: str, *refs: EvidenceRef) -> CompositionBrief:
    return CompositionBrief(
        question=question,
        prior_questions=(),
        evidence=tuple(refs),
        conflicts=(),
        advisory_available=False,
        newest_evidence_at=max((ref.item.updated_at for ref in refs), default=None),
        now=NOW,
    )


#: A theme with one strong source. Every fixture states an open item so the
#: finding is not filtered out as unsupported.
_STRONG_EXCERPT = "The migration is blocked: remaining work is the checksum job. Unresolved."
_WEAK_EXCERPT = "Observability is scoped for Q1; the browser beacon is a known blind spot."


def _strong(note_id: str, topic: Topic) -> EvidenceRef:
    return EvidenceRef(
        note_id, _item(note_id, topic=topic, excerpt=_STRONG_EXCERPT, relevance=0.95)
    )


def _weak(note_id: str, topic: Topic) -> EvidenceRef:
    return EvidenceRef(note_id, _item(note_id, topic=topic, excerpt=_WEAK_EXCERPT, relevance=0.35))


def test_the_theme_the_question_names_is_answered_first() -> None:
    composer = DeterministicAnswerComposer()
    brief = _brief(
        "Which team owns the observability work?",
        _strong("a", Topic.SECURITY_RETENTION),
        _weak("b", Topic.OBSERVABILITY),
    )

    answer = composer.compose(brief)

    # Without the named-theme rule the stronger security source wins; the question
    # asked about observability, so that is what the reader must see first.
    assert answer.findings[0].topic is Topic.OBSERVABILITY
    assert answer.findings[1].topic is Topic.SECURITY_RETENTION


def test_a_question_that_names_no_theme_keeps_evidence_order() -> None:
    composer = DeterministicAnswerComposer()
    brief = _brief(
        "What are the biggest unresolved issues across our engineering projects?",
        _strong("a", Topic.SECURITY_RETENTION),
        _weak("b", Topic.OBSERVABILITY),
    )

    answer = composer.compose(brief)

    assert answer.findings[0].topic is Topic.SECURITY_RETENTION


def test_the_named_theme_rule_never_invents_a_theme() -> None:
    """Naming a theme with no evidence behind it must not create a finding."""
    composer = DeterministicAnswerComposer()
    brief = _brief(
        "What is the status of the legacy note-store migration closure?",
        _weak("a", Topic.OBSERVABILITY),
    )

    answer = composer.compose(brief)

    assert [finding.topic for finding in answer.findings] == [Topic.OBSERVABILITY]


def test_no_evidence_abstains_instead_of_composing() -> None:
    composer = DeterministicAnswerComposer()
    answer = composer.compose(_brief("What are the biggest unresolved issues?"))

    assert answer.findings == ()
    # The abstention says what was not searched, so a reader cannot read it as
    # "there is nothing" rather than "there is nothing I may see".
    assert "not searched" in answer.caveats[0]


@pytest.mark.parametrize("question", ["", "   "])
def test_a_brief_requires_a_question(question: str) -> None:
    with pytest.raises(ValueError):
        _brief(question)
