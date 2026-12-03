"""The assembler's discovery bound is a property of the candidate map."""

from __future__ import annotations

import uuid

from notes_service.application.use_cases.multi_note_context import (
    MAX_DISCOVERY_CANDIDATES,
    MultiNoteContextAssembler,
    _Candidate,
)
from notes_service.domain.notes.value_objects import NoteId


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
