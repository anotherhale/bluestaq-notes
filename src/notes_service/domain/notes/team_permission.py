"""A note grant addressed to a team, resolved against live membership."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from notes_service.domain.identity.value_objects import UserId
from notes_service.domain.notes.value_objects import NoteId, PermissionLevel
from notes_service.domain.organization.value_objects import TeamId


def _utcnow() -> datetime:
    return datetime.now(UTC)


class TeamNotePermissionId(uuid.UUID):
    __slots__ = ()

    @classmethod
    def new(cls) -> TeamNotePermissionId:
        return cls(str(uuid.uuid4()))


@dataclass(slots=True)
class TeamNotePermission:
    id: TeamNotePermissionId
    note_id: NoteId
    team_id: TeamId
    level: PermissionLevel
    granted_by: UserId
    created_at: datetime = field(default_factory=_utcnow)

    def upgrade_to(self, level: PermissionLevel) -> None:
        self.level = level
