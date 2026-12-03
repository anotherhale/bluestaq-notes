"""Typed, directed note-to-note relationships.

A relationship is an explicit assertion, not an inferred similarity: "this note
supersedes that one" is a claim a reader can check, while "these notes share a
word" is not. The direction is part of the meaning, so it is stored, not
recomputed from timestamps.

Relationships are discovery signals only. A link never grants read access to
either endpoint; context assembly still authorizes every note independently.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from notes_service.domain.errors import InvariantViolation, ValidationError
from notes_service.domain.identity.value_objects import UserId
from notes_service.domain.notes.value_objects import NoteId


def _utcnow() -> datetime:
    return datetime.now(UTC)


class RelationshipType(StrEnum):
    """The closed vocabulary of note relationships.

    ``supersedes`` and ``updates`` both make the target historical; the
    distinction is that a superseding note replaces the target outright, while
    an update amends it and may still be read alongside. ``derived_from`` keeps
    the source note as provenance rather than as a current statement.
    """

    RELATES_TO = "relates_to"
    REFERENCES = "references"
    SUPERSEDES = "supersedes"
    UPDATES = "updates"
    DERIVED_FROM = "derived_from"

    @property
    def makes_target_historical(self) -> bool:
        return self in {RelationshipType.SUPERSEDES, RelationshipType.UPDATES}


class NoteRelationshipId(uuid.UUID):
    """Strongly-typed identifier for a relationship edge."""

    __slots__ = ()

    @classmethod
    def new(cls) -> NoteRelationshipId:
        return cls(str(uuid.uuid4()))


@dataclass(frozen=True, slots=True)
class NoteRelationship:
    """A directed edge ``from_note -> to_note`` of a typed relationship."""

    id: NoteRelationshipId
    from_note_id: NoteId
    to_note_id: NoteId
    relationship_type: RelationshipType
    created_by: UserId
    created_at: datetime = field(default_factory=_utcnow)

    def __post_init__(self) -> None:
        if self.from_note_id == self.to_note_id:
            raise InvariantViolation("a note cannot be related to itself")
        if not isinstance(self.relationship_type, RelationshipType):
            raise ValidationError("a relationship requires a RelationshipType")

    @classmethod
    def create(
        cls,
        *,
        from_note_id: NoteId,
        to_note_id: NoteId,
        relationship_type: RelationshipType,
        created_by: UserId,
        relationship_id: NoteRelationshipId | None = None,
        created_at: datetime | None = None,
    ) -> NoteRelationship:
        return cls(
            id=relationship_id or NoteRelationshipId.new(),
            from_note_id=from_note_id,
            to_note_id=to_note_id,
            relationship_type=relationship_type,
            created_by=created_by,
            created_at=created_at or _utcnow(),
        )

    def other_end(self, note_id: NoteId) -> NoteId:
        """The opposite endpoint, or an error if ``note_id`` is not on this edge."""
        if note_id == self.from_note_id:
            return self.to_note_id
        if note_id == self.to_note_id:
            return self.from_note_id
        raise InvariantViolation("note is not an endpoint of this relationship")

    def points_from(self, note_id: NoteId) -> bool:
        return note_id == self.from_note_id
