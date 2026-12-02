"""Paged note listings must order deterministically under timestamp ties (NEX-137).

The client now asks for one page at a time and appends the next window, so an
undefined order between tied rows is no longer invisible: ``OFFSET`` windows
over a tie can return one note twice while skipping another, and the user sees a
duplicate or a note that can never be reached.

``_order_by`` breaks the tie on ``id``. Proving that *behaviourally* on SQLite is
not possible: the accessible-set query is planned as a primary-key lookup, so
tied rows already come back in id order with or without the tiebreaker, and a
scrambled-insertion test passes either way. The ordering clause is therefore
pinned directly, and the paging test covers what can be observed: the windows
partition the set and ``total`` matches it.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from sqlalchemy.orm import Session, sessionmaker

from notes_service.domain.identity.entities import User
from notes_service.domain.identity.value_objects import UserId
from notes_service.domain.notes.note import Note
from notes_service.domain.notes.value_objects import NoteId
from notes_service.infrastructure.db.repositories import SqlAlchemyNoteRepository
from notes_service.infrastructure.db.uow import SqlAlchemyUnitOfWork

pytestmark = pytest.mark.usefixtures("seeded")

# One instant for every note: the tie is the whole point.
TIED_AT = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def _uow(session_factory: sessionmaker[Session]) -> SqlAlchemyUnitOfWork:
    return SqlAlchemyUnitOfWork(session_factory)


def _scrambled(values: list[NoteId]) -> list[NoteId]:
    """Insert in an order that is neither the sorted one nor its reverse."""
    order = [1, 3, 5, 0, 2, 4]
    return [values[index] for index in order if index < len(values)]


def _seed_tied_notes(
    session_factory: sessionmaker[Session], count: int = 6
) -> tuple[UserId, list[str]]:
    """Store ``count`` notes that share one instant, returning ids in id order."""
    ids = sorted(NoteId.new() for _ in range(count))
    with _uow(session_factory) as uow:
        owner = User.register(email="tied-owner@example.com", display_name="tied")
        uow.users.add(owner)
        uow.commit()
        for note_id in _scrambled(ids):
            note = Note.create(
                owner_id=owner.id, title=f"note {note_id}", content="", note_id=note_id
            )
            uow.notes.add(replace(note, created_at=TIED_AT, updated_at=TIED_AT))
        uow.commit()
    return owner.id, [str(note_id) for note_id in ids]


def test_paging_over_tied_timestamps_visits_every_note_once(
    session_factory: sessionmaker[Session],
) -> None:
    owner_id, expected = _seed_tied_notes(session_factory)

    seen: list[str] = []
    for offset in range(0, len(expected), 2):
        with _uow(session_factory) as uow:
            page = uow.notes.list_accessible(owner_id, limit=2, offset=offset, sort="-updated_at")
        seen.extend(str(note.id) for note in page)

    with _uow(session_factory) as uow:
        total = uow.notes.count_accessible(owner_id)

    assert seen == expected
    assert total == len(expected)


@pytest.mark.parametrize(
    ("sort", "leading"),
    [
        ("updated_at", "notes.updated_at ASC"),
        ("-updated_at", "notes.updated_at DESC"),
        ("created_at", "notes.created_at ASC"),
        ("-created_at", "notes.created_at DESC"),
        ("title", "notes.title ASC"),
        ("-title", "notes.title DESC"),
    ],
)
def test_each_sort_key_breaks_ties_on_id(sort: str, leading: str) -> None:
    """The tiebreaker must be ``id``, and it must survive every sort the route accepts."""
    rendered = [str(clause) for clause in SqlAlchemyNoteRepository._order_by(sort)]

    assert rendered == [leading, "notes.id ASC"], (
        "a paged note listing whose sort key ties has no defined order without the "
        "id tiebreaker, so OFFSET windows can repeat or skip a note"
    )
