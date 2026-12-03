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
