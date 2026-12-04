"""The assembler's bounds are properties of the candidate map and the facts."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from notes_service.application.use_cases.multi_note_context import (
    MAX_DISCOVERY_CANDIDATES,
    MultiNoteContextAssembler,
    _Candidate,
)
from notes_service.domain.agent.context import SCOPE_EXCERPTS
from notes_service.domain.identity.value_objects import UserId
from notes_service.domain.notes.note import Note
from notes_service.domain.notes.value_objects import NoteId

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
OWNER = UserId("11111111-1111-1111-1111-111111111111")


def test_discovery_stops_at_the_candidate_cap() -> None:
    candidates: dict[NoteId, _Candidate] = {}
    for _ in range(MAX_DISCOVERY_CANDIDATES + 10):
        MultiNoteContextAssembler._add(
            candidates,
            NoteId(str(uuid.uuid4())),
            reason="project:atlas-platform",
            score=80,
        )

    assert len(candidates) == MAX_DISCOVERY_CANDIDATES


def test_an_existing_candidate_still_gains_a_reason_after_the_cap() -> None:
    candidates: dict[NoteId, _Candidate] = {}
    note_id = NoteId(str(uuid.uuid4()))
    MultiNoteContextAssembler._add(candidates, note_id, reason="project:atlas", score=80)
    for _ in range(MAX_DISCOVERY_CANDIDATES):
        MultiNoteContextAssembler._add(
            candidates, NoteId(str(uuid.uuid4())), reason="project:other", score=10
        )

    MultiNoteContextAssembler._add(candidates, note_id, reason="label:risk", score=40)

    assert candidates[note_id].reasons == {"project:atlas", "label:risk"}
    assert candidates[note_id].score == 80


def test_the_anchor_excerpt_cannot_exceed_the_aggregate_budget() -> None:
    assembler = MultiNoteContextAssembler(
        uow_factory=lambda: None,  # type: ignore[arg-type]
        authorization=object(),  # type: ignore[arg-type]
        clock=lambda: NOW,  # type: ignore[arg-type]
        disclosure=object(),  # type: ignore[arg-type]
        max_excerpt_chars=200,
        max_total_excerpt_chars=50,
    )
    note = Note.create(
        owner_id=OWNER,
        title="Platform Architecture Overview",
        content="<p>" + ("context " * 100) + "</p>",
    )
    object.__setattr__(note, "updated_at", NOW)

    facts, anchor, sources, truncated = assembler._facts(
        anchor=note,
        anchor_historical=False,
        selected=[],
        scope=SCOPE_EXCERPTS,
        caller_is_owner=True,
        now=NOW,
    )

    excerpt = {name: value for name, _, value in facts}["content_excerpt"]
    assert len(excerpt) <= 50
    assert anchor.excerpt_truncated is True
    assert sources == ()
    assert truncated is True


def _assembler(
    *, max_excerpt_chars: int, max_total_excerpt_chars: int
) -> MultiNoteContextAssembler:
    return MultiNoteContextAssembler(
        uow_factory=lambda: None,  # type: ignore[arg-type]
        authorization=object(),  # type: ignore[arg-type]
        clock=lambda: NOW,  # type: ignore[arg-type]
        disclosure=object(),  # type: ignore[arg-type]
        max_excerpt_chars=max_excerpt_chars,
        max_total_excerpt_chars=max_total_excerpt_chars,
    )


def _note(title: str, content: str) -> Note:
    note = Note.create(owner_id=OWNER, title=title, content=content)
    object.__setattr__(note, "updated_at", NOW)
    return note


def test_a_source_excerpt_is_shortened_to_the_remaining_budget() -> None:
    assembler = _assembler(max_excerpt_chars=200, max_total_excerpt_chars=61)
    anchor = _note("Anchor", "<p>short anchor</p>")
    source = _note("Source", "<p>" + ("source text " * 100) + "</p>")

    facts, _, sources, truncated = assembler._facts(
        anchor=anchor,
        anchor_historical=False,
        selected=[(_Candidate(note_id=source.id, reasons={"project:atlas"}, score=80), source)],
        scope=SCOPE_EXCERPTS,
        caller_is_owner=True,
        now=NOW,
    )

    values = {name: value for name, _, value in facts}
    anchor_excerpt = values["content_excerpt"]
    source_excerpt = values["source_1_excerpt"]
    assert len(anchor_excerpt) + len(source_excerpt) <= 61
    assert len(source_excerpt) <= 61 - len(anchor_excerpt)
    assert sources[0].excerpt_included is True
    assert sources[0].excerpt_truncated is True
    assert truncated is True


def test_the_aggregate_budget_is_shared_across_sources() -> None:
    assembler = _assembler(max_excerpt_chars=200, max_total_excerpt_chars=40)
    anchor = _note("Anchor", "<p>" + ("a" * 10) + "</p>")
    notes = [
        _note("First", "<p>" + ("f" * 600) + "</p>"),
        _note("Second", "<p>" + ("s" * 600) + "</p>"),
        _note("Third", "<p>" + ("t" * 600) + "</p>"),
    ]

    facts, _, sources, truncated = assembler._facts(
        anchor=anchor,
        anchor_historical=False,
        selected=[
            (_Candidate(note_id=note.id, reasons={"project:atlas"}, score=90 - index), note)
            for index, note in enumerate(notes)
        ],
        scope=SCOPE_EXCERPTS,
        caller_is_owner=True,
        now=NOW,
    )

    values = {name: value for name, _, value in facts}
    sent = [values.get(f"source_{index}_excerpt", "") for index in (1, 2, 3)]
    assert len(values["content_excerpt"]) + sum(len(excerpt) for excerpt in sent) <= 40
    assert sources[0].excerpt_included is True
    assert sources[0].excerpt_truncated is True
    assert sources[1].excerpt_included is False
    assert sources[2].excerpt_included is False
    assert truncated is True


def test_an_empty_source_does_not_report_a_budget_cut() -> None:
    assembler = _assembler(max_excerpt_chars=200, max_total_excerpt_chars=20)
    anchor = _note("Anchor", "<p>" + ("a" * 20) + "</p>")
    source = _note("Empty", "")

    facts, _, sources, truncated = assembler._facts(
        anchor=anchor,
        anchor_historical=False,
        selected=[(_Candidate(note_id=source.id, reasons={"project:atlas"}, score=80), source)],
        scope=SCOPE_EXCERPTS,
        caller_is_owner=True,
        now=NOW,
    )

    names = {name for name, _, _ in facts}
    assert "source_1_excerpt" not in names
    assert sources[0].excerpt_included is False
    assert sources[0].excerpt_truncated is False
    # There was no body to withhold, so the aggregate budget cut nothing.
    assert truncated is False


def test_a_source_is_metadata_only_once_the_budget_is_spent() -> None:
    assembler = _assembler(max_excerpt_chars=200, max_total_excerpt_chars=50)
    # An unbroken anchor consumes the whole budget exactly (bounded_text keeps
    # the ellipsis inside the limit), leaving nothing for the source.
    anchor = _note("Anchor", "<p>" + ("x" * 1200) + "</p>")
    source = _note("Source", "<p>" + ("source text " * 100) + "</p>")

    facts, _, sources, truncated = assembler._facts(
        anchor=anchor,
        anchor_historical=False,
        selected=[(_Candidate(note_id=source.id, reasons={"project:atlas"}, score=80), source)],
        scope=SCOPE_EXCERPTS,
        caller_is_owner=True,
        now=NOW,
    )

    names = {name for name, _, _ in facts}
    assert "source_1_excerpt" not in names
    assert sources[0].excerpt_included is False
    # Nothing was sent, so nothing was truncated; the aggregate flag carries it.
    assert sources[0].excerpt_truncated is False
    assert truncated is True


def test_a_per_note_cut_is_not_reported_as_an_aggregate_cut() -> None:
    assembler = _assembler(max_excerpt_chars=50, max_total_excerpt_chars=1000)
    anchor = _note("Anchor", "<p>" + ("anchor text " * 100) + "</p>")
    source = _note("Source", "<p>" + ("source text " * 100) + "</p>")

    _, anchor_source, sources, truncated = assembler._facts(
        anchor=anchor,
        anchor_historical=False,
        selected=[(_Candidate(note_id=source.id, reasons={"project:atlas"}, score=80), source)],
        scope=SCOPE_EXCERPTS,
        caller_is_owner=True,
        now=NOW,
    )

    # Both excerpts hit the per-note cap, and the aggregate budget was never
    # exhausted, so ``context_truncated`` stays false.
    assert anchor_source.excerpt_truncated is True
    assert sources[0].excerpt_truncated is True
    assert truncated is False
