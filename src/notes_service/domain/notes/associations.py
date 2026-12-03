"""Explicit many-to-many associations between notes and organization context.

Each association is its own entity rather than an array embedded on
:class:`~notes_service.domain.notes.note.Note`: a note may belong to several
projects, teams and labels, and each link carries its own creation time. The
associations are organisation, never authorization — context assembly still asks
the note-read policy about every candidate.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from notes_service.domain.notes.label import LabelId
from notes_service.domain.notes.project import ProjectId
from notes_service.domain.notes.value_objects import NoteId
from notes_service.domain.organization.value_objects import OrganizationId, TeamId


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class NoteProjectAssociation:
    note_id: NoteId
    project_id: ProjectId
    created_at: datetime = field(default_factory=_utcnow)


@dataclass(frozen=True, slots=True)
class NoteTeamAssociation:
    note_id: NoteId
    team_id: TeamId
    organization_id: OrganizationId
    created_at: datetime = field(default_factory=_utcnow)


@dataclass(frozen=True, slots=True)
class NoteLabelAssociation:
    note_id: NoteId
    label_id: LabelId
    created_at: datetime = field(default_factory=_utcnow)
