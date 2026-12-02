"""What the answer says about status, and what a note's *heading* may cost.

Two defects found in review, both of which the feature's own honesty claims make
serious:

* The status heuristic matched bare nouns, so "We met the target and closed the
  risk" was reported as "Documented open" — the exact overstatement Ask exists to
  prevent. A completed-work fixture pins the correction.
* A section heading was copied into the answer's provenance label without a
  bound, so a note with a 300-character heading made Ask answer a *different*
  user's valid question with a 422 that blamed the question. The heading is now
  truncated where sections are built, and this pins it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from notes_service.application.composition.deterministic import DeterministicAnswerComposer
from notes_service.application.ports.answer_composition import CompositionBrief, EvidenceRef
from notes_service.domain.ask.answer import MAX_SECTION_LABEL_LENGTH, FindingStatus
from notes_service.domain.ask.evidence import EvidenceItem
from notes_service.domain.ask.text import (
    MAX_SECTION_HEADING_LENGTH,
    sections_from_html,
)
from notes_service.domain.ask.topics import Topic

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _status_for(excerpt: str) -> FindingStatus:
    ref = EvidenceRef(
        source_id="s1",
        item=EvidenceItem(
            note_id="note-1",
            title="A note",
            owner_display_name="Alex Morgan",
            owner_is_caller=True,
            updated_at=NOW - timedelta(days=2),
            section="Findings",
            excerpt=excerpt,
            topic=Topic.WRITE_PERFORMANCE,
            relevance=0.9,
        ),
    )
    brief = CompositionBrief(
        question="What is unresolved?",
        prior_questions=(),
        evidence=(ref,),
        conflicts=(),
        advisory_available=False,
        newest_evidence_at=NOW,
        now=NOW,
    )
    composed = DeterministicAnswerComposer().compose(brief)
    assert composed.findings, "the fixture must produce a finding"
    return composed.findings[0].status


def test_completed_work_is_not_reported_as_open() -> None:
    """The regression the review reproduced: a finished item labelled open."""
    assert _status_for("We met the target and closed the risk. The work is complete.") is not (
        FindingStatus.DOCUMENTED_OPEN
    )


def test_an_explicitly_open_item_is_still_reported_as_open() -> None:
    """The control: tightening the markers must not silence real open work."""
    assert (
        _status_for("Verification is still in progress; two clean weeks remain before we cut over.")
        is FindingStatus.DOCUMENTED_OPEN
    )


def test_a_long_heading_is_truncated_to_the_label_cap() -> None:
    heading = "Observability " * 40  # 520 characters, well over the cap
    sections = sections_from_html(f"<h2>{heading}</h2><p>Spans are missing.</p>")
    assert sections
    section = sections[0].heading
    assert section is not None
    assert len(section) <= MAX_SECTION_HEADING_LENGTH <= MAX_SECTION_LABEL_LENGTH
    assert section.endswith("\u2026")


def test_a_short_heading_is_untouched() -> None:
    sections = sections_from_html("<h2>Findings</h2><p>Spans are missing.</p>")
    assert sections[0].heading == "Findings"
