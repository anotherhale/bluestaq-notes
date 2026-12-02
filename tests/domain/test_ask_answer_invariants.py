"""The invariants a *composer* must satisfy, and what happens when it does not.

A composer is third-party code from the use case's point of view: the shipped one
is deterministic, but the port exists so a model can be put behind it. Two
promises depend on the boundary rather than on the shipped implementation:

* A citation points at words the cited note contains. Without this check a
  composer could quote a real note saying something it never said, and the answer
  would carry the quote while the source block showed the real excerpt.
* A composition that breaks any rule falls back to the deterministic composer
  instead of failing the request. The rules are therefore checked *before* the
  answer is constructed, because a failure after that point is a 500.

Both are tested here against fabricated compositions, so the check is proven by
the thing it must reject rather than by the shipped composer, which never
produces one.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from notes_service.application.ports.answer_composition import (
    ComposedAnswer,
    CompositionBrief,
    EvidenceRef,
    composition_violations,
)
from notes_service.domain.ask.answer import (
    MAX_CAVEATS,
    MAX_FINDINGS,
    AdvisoryState,
    AnswerMode,
    AskAnswer,
    AskDiagnostics,
    Citation,
    Finding,
    FindingStatus,
    ProviderDisclosure,
    Source,
    quote_is_supported,
)
from notes_service.domain.ask.evidence import EvidenceItem
from notes_service.domain.ask.topics import Topic

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

EXCERPT = "Write latency misses its 250ms target on large notebooks."


def _item(source_id: str = "s1", *, excerpt: str = EXCERPT) -> EvidenceRef:
    return EvidenceRef(
        source_id=source_id,
        item=EvidenceItem(
            note_id="note-1",
            title="Write performance",
            owner_display_name="Alex Morgan",
            owner_is_caller=True,
            updated_at=NOW - timedelta(days=3),
            section="Findings",
            excerpt=excerpt,
            topic=Topic.WRITE_PERFORMANCE,
            relevance=0.8,
        ),
    )


def _brief(*refs: EvidenceRef) -> CompositionBrief:
    return CompositionBrief(
        question="What is unresolved?",
        prior_questions=(),
        evidence=tuple(refs) or (_item(),),
        conflicts=(),
        advisory_available=False,
        newest_evidence_at=NOW,
        now=NOW,
    )


def _finding(*, quote: str = EXCERPT, source_id: str = "s1", priority: int = 1) -> Finding:
    return Finding(
        priority=priority,
        topic=Topic.WRITE_PERFORMANCE,
        title="Write latency misses its target",
        summary="Writes are slower than the documented target on large notebooks.",
        status=FindingStatus.DOCUMENTED_OPEN,
        confidence=0.7,
        rationale="one source states the target is missed",
        citations=(Citation(source_id=source_id, quote=quote),),
    )


def _answer(*, quote: str = EXCERPT) -> AskAnswer:
    source = Source(
        id="s1",
        note_id="note-1",
        title="Write performance",
        owner_display_name="Alex Morgan",
        updated_at=NOW,
        section="Findings",
        excerpt=EXCERPT,
        topic=Topic.WRITE_PERFORMANCE,
    )
    return AskAnswer(
        conversation_id="c1",
        turn=1,
        question="What is unresolved?",
        mode=AnswerMode.GROUNDED,
        headline="One open item",
        findings=(_finding(quote=quote),),
        sources=(source,),
        caveats=(),
        provider=ProviderDisclosure(
            name="stub",
            mode="stub",
            model=None,
            enabled=False,
            advisory=AdvisoryState.DISABLED,
            decided_count=0,
            abstained_count=0,
        ),
        diagnostics=AskDiagnostics(
            correlation_id="corr",
            turn=1,
            history_turns=0,
            candidate_count=1,
            authorized_count=1,
            evidence_count=1,
            citation_count=1,
            scan_truncated=False,
            retrieval_ms=0.0,
            advisory_ms=0.0,
            composition_ms=0.0,
            total_ms=0.0,
            composition_fallback=False,
        ),
    )


# -- the quote must be in the source it cites -----------------------------


def test_a_faithful_quote_is_accepted() -> None:
    """The control: the shipped composer's behaviour must stay legal."""
    assert quote_is_supported(EXCERPT, _answer().sources[0])
    assert composition_violations(ComposedAnswer("Headline", (_finding(),)), _brief()) == ()


def test_a_fabricated_quote_is_rejected_by_the_answer() -> None:
    """Words the note never contained cannot be attributed to it."""
    fabricated = "We have fixed write latency and it now beats the target."
    with pytest.raises(Exception) as caught:
        _answer(quote=fabricated)
    assert "not contained in the source" in str(caught.value)


def test_a_fabricated_quote_is_rejected_before_the_answer_is_built() -> None:
    """The composer boundary rejects it too, which is what enables the fallback."""
    fabricated = "We have fixed write latency and it now beats the target."
    composed = ComposedAnswer("Headline", (_finding(quote=fabricated),))
    problems = composition_violations(composed, _brief())
    assert problems, "a fabricated quote passed the composer boundary"
    assert "not in the source" in problems[0]


def test_a_truncated_quote_still_matches() -> None:
    """An ellipsis marks a truncation, not a different passage."""
    truncated = "Write latency misses its 250ms target\u2026"
    assert quote_is_supported(truncated, _answer().sources[0])


def test_a_reworded_quote_does_not_match() -> None:
    """Case and spacing are normalised; word choice is not."""
    reworded = "Write latency misses its 250ms goal on large notebooks."
    assert not quote_is_supported(reworded, _answer().sources[0])


# -- the rest of the composer contract ------------------------------------


def test_priorities_must_be_contiguous() -> None:
    composed = ComposedAnswer("Headline", (_finding(priority=1), _finding(priority=3)))
    problems = composition_violations(composed, _brief())
    assert any("priorities are not 1..n" in problem for problem in problems)


def test_too_many_findings_are_rejected() -> None:
    """Priority is capped at the same number as findings, so the only way a
    composer can exceed the count is to repeat a priority — which is exactly the
    case a fallback has to survive."""
    composed = ComposedAnswer("Headline", (_finding(priority=1),) * (MAX_FINDINGS + 1))
    problems = composition_violations(composed, _brief())
    assert any("findings" in problem for problem in problems)
    assert any("priorities are not 1..n" in problem for problem in problems)


def test_too_many_caveats_are_rejected() -> None:
    composed = ComposedAnswer(
        "Headline", (_finding(),), tuple(f"caveat {index}" for index in range(MAX_CAVEATS + 1))
    )
    problems = composition_violations(composed, _brief())
    assert any("caveats" in problem for problem in problems)


def test_an_unknown_source_is_rejected() -> None:
    composed = ComposedAnswer("Headline", (_finding(source_id="s9"),))
    problems = composition_violations(composed, _brief())
    assert any("unknown source" in problem for problem in problems)


def test_a_non_composition_is_rejected() -> None:
    assert composition_violations({"headline": "x"}, _brief()) == (
        "composer did not return a ComposedAnswer",
    )
