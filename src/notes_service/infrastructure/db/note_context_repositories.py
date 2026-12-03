"""SQLAlchemy adapter for note organization (projects, labels, teams, edges).

Conventions match the other adapters: repositories never commit, and every read
is explicit about its tenant scope. The adapter does not decide whether a link is
allowed; the application use case owns that rule, because it needs the note-read
policy and the owner's organization memberships.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from notes_service.domain.identity.value_objects import UserId
from notes_service.domain.notes.label import Label, LabelId
from notes_service.domain.notes.project import Project, ProjectId, ProjectStatus
from notes_service.domain.notes.relationship import (
    NoteRelationship,
    NoteRelationshipId,
    RelationshipType,
)
from notes_service.domain.notes.value_objects import NoteId
from notes_service.domain.organization.value_objects import OrganizationId, TeamId
from notes_service.infrastructure.db.models import (
    LabelRow,
    NoteLabelRow,
    NoteProjectRow,
    NoteRelationshipRow,
    NoteTeamRow,
    ProjectRow,
)


def _as_uuid(value: object) -> uuid.UUID:
    return uuid.UUID(str(value))


def _project_to_domain(row: ProjectRow) -> Project:
    return Project(
        id=ProjectId(str(row.id)),
        organization_id=OrganizationId(str(row.organization_id)),
        name=row.name,
        slug=row.slug,
        description=row.description,
        status=ProjectStatus(row.status),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _label_to_domain(row: LabelRow) -> Label:
    return Label(
        id=LabelId(str(row.id)),
        organization_id=OrganizationId(str(row.organization_id)),
        name=row.name,
        slug=row.slug,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _relationship_to_domain(row: NoteRelationshipRow) -> NoteRelationship:
    return NoteRelationship(
        id=NoteRelationshipId(str(row.id)),
        from_note_id=NoteId(str(row.from_note_id)),
        to_note_id=NoteId(str(row.to_note_id)),
        relationship_type=RelationshipType(row.relationship_type),
        created_by=UserId(str(row.created_by)),
        created_at=row.created_at,
    )


class SqlAlchemyNoteContextRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    # -- projects ---------------------------------------------------------

    def add_project(self, project: Project) -> None:
        self._session.add(
            ProjectRow(
                id=_as_uuid(project.id),
                organization_id=_as_uuid(project.organization_id),
                name=project.name,
                slug=project.slug,
                description=project.description,
                status=project.status.value,
                created_at=project.created_at,
                updated_at=project.updated_at,
            )
        )

    def get_project(self, project_id: ProjectId) -> Project | None:
        row = self._session.get(ProjectRow, _as_uuid(project_id))
        return _project_to_domain(row) if row else None

    def get_project_by_slug(self, organization_id: OrganizationId, slug: str) -> Project | None:
        row = self._session.execute(
            select(ProjectRow).where(
                ProjectRow.organization_id == _as_uuid(organization_id),
                ProjectRow.slug == slug,
            )
        ).scalar_one_or_none()
        return _project_to_domain(row) if row else None

    def list_projects_for_organization(self, organization_id: OrganizationId) -> list[Project]:
        rows = (
            self._session.execute(
                select(ProjectRow)
                .where(ProjectRow.organization_id == _as_uuid(organization_id))
                .order_by(ProjectRow.name, ProjectRow.id)
            )
            .scalars()
            .all()
        )
        return [_project_to_domain(row) for row in rows]

    def list_projects_for_note(self, note_id: NoteId) -> list[Project]:
        rows = (
            self._session.execute(
                select(ProjectRow)
                .join(NoteProjectRow, NoteProjectRow.project_id == ProjectRow.id)
                .where(NoteProjectRow.note_id == _as_uuid(note_id))
                .order_by(ProjectRow.name, ProjectRow.id)
            )
            .scalars()
            .all()
        )
        return [_project_to_domain(row) for row in rows]

    def attach_project(self, note_id: NoteId, project_id: ProjectId) -> None:
        key = (_as_uuid(note_id), _as_uuid(project_id))
        if self._session.get(NoteProjectRow, key) is None:
            self._session.add(NoteProjectRow(note_id=key[0], project_id=key[1]))

    # -- labels -----------------------------------------------------------

    def add_label(self, label: Label) -> None:
        self._session.add(
            LabelRow(
                id=_as_uuid(label.id),
                organization_id=_as_uuid(label.organization_id),
                name=label.name,
                slug=label.slug,
                created_at=label.created_at,
                updated_at=label.updated_at,
            )
        )

    def get_label(self, label_id: LabelId) -> Label | None:
        row = self._session.get(LabelRow, _as_uuid(label_id))
        return _label_to_domain(row) if row else None

    def get_label_by_slug(self, organization_id: OrganizationId, slug: str) -> Label | None:
        row = self._session.execute(
            select(LabelRow).where(
                LabelRow.organization_id == _as_uuid(organization_id),
                LabelRow.slug == slug,
            )
        ).scalar_one_or_none()
        return _label_to_domain(row) if row else None

    def list_labels_for_organization(self, organization_id: OrganizationId) -> list[Label]:
        rows = (
            self._session.execute(
                select(LabelRow)
                .where(LabelRow.organization_id == _as_uuid(organization_id))
                .order_by(LabelRow.name, LabelRow.id)
            )
            .scalars()
            .all()
        )
        return [_label_to_domain(row) for row in rows]

    def list_labels_for_note(self, note_id: NoteId) -> list[Label]:
        rows = (
            self._session.execute(
                select(LabelRow)
                .join(NoteLabelRow, NoteLabelRow.label_id == LabelRow.id)
                .where(NoteLabelRow.note_id == _as_uuid(note_id))
                .order_by(LabelRow.name, LabelRow.id)
            )
            .scalars()
            .all()
        )
        return [_label_to_domain(row) for row in rows]

    def attach_label(self, note_id: NoteId, label_id: LabelId) -> None:
        key = (_as_uuid(note_id), _as_uuid(label_id))
        if self._session.get(NoteLabelRow, key) is None:
            self._session.add(NoteLabelRow(note_id=key[0], label_id=key[1]))

    # -- teams ------------------------------------------------------------

    def attach_team(
        self, note_id: NoteId, team_id: TeamId, organization_id: OrganizationId
    ) -> None:
        key = (_as_uuid(note_id), _as_uuid(team_id))
        if self._session.get(NoteTeamRow, key) is None:
            self._session.add(
                NoteTeamRow(
                    note_id=key[0],
                    team_id=key[1],
                    organization_id=_as_uuid(organization_id),
                )
            )

    def list_team_ids_for_note(self, note_id: NoteId) -> list[TeamId]:
        ids = (
            self._session.execute(
                select(NoteTeamRow.team_id)
                .where(NoteTeamRow.note_id == _as_uuid(note_id))
                .order_by(NoteTeamRow.team_id)
            )
            .scalars()
            .all()
        )
        return [TeamId(str(value)) for value in ids]

    def list_note_ids_for_team(self, team_id: TeamId) -> list[NoteId]:
        ids = (
            self._session.execute(
                select(NoteTeamRow.note_id)
                .where(NoteTeamRow.team_id == _as_uuid(team_id))
                .order_by(NoteTeamRow.note_id)
            )
            .scalars()
            .all()
        )
        return [NoteId(str(value)) for value in ids]

    # -- relationships ----------------------------------------------------

    def add_relationship(self, relationship: NoteRelationship) -> None:
        existing = self._session.execute(
            select(NoteRelationshipRow.id).where(
                NoteRelationshipRow.from_note_id == _as_uuid(relationship.from_note_id),
                NoteRelationshipRow.to_note_id == _as_uuid(relationship.to_note_id),
                NoteRelationshipRow.relationship_type == relationship.relationship_type.value,
            )
        ).scalar_one_or_none()
        if existing is None:
            self._session.add(
                NoteRelationshipRow(
                    id=_as_uuid(relationship.id),
                    from_note_id=_as_uuid(relationship.from_note_id),
                    to_note_id=_as_uuid(relationship.to_note_id),
                    relationship_type=relationship.relationship_type.value,
                    created_by=_as_uuid(relationship.created_by),
                    created_at=relationship.created_at,
                )
            )

    def list_relationships_for_note(self, note_id: NoteId) -> list[NoteRelationship]:
        key = _as_uuid(note_id)
        rows = (
            self._session.execute(
                select(NoteRelationshipRow)
                .where(
                    or_(
                        NoteRelationshipRow.from_note_id == key,
                        NoteRelationshipRow.to_note_id == key,
                    )
                )
                .order_by(NoteRelationshipRow.created_at, NoteRelationshipRow.id)
            )
            .scalars()
            .all()
        )
        return [_relationship_to_domain(row) for row in rows]

    # -- discovery --------------------------------------------------------

    def list_note_ids_for_projects(self, project_ids: Sequence[ProjectId]) -> list[NoteId]:
        if not project_ids:
            return []
        ids = (
            self._session.execute(
                select(NoteProjectRow.note_id)
                .where(NoteProjectRow.project_id.in_([_as_uuid(value) for value in project_ids]))
                .distinct()
                .order_by(NoteProjectRow.note_id)
            )
            .scalars()
            .all()
        )
        return [NoteId(str(value)) for value in ids]

    def list_note_ids_for_labels(self, label_ids: Sequence[LabelId]) -> list[NoteId]:
        if not label_ids:
            return []
        ids = (
            self._session.execute(
                select(NoteLabelRow.note_id)
                .where(NoteLabelRow.label_id.in_([_as_uuid(value) for value in label_ids]))
                .distinct()
                .order_by(NoteLabelRow.note_id)
            )
            .scalars()
            .all()
        )
        return [NoteId(str(value)) for value in ids]

    def list_note_ids_for_teams(self, team_ids: Sequence[TeamId]) -> list[NoteId]:
        if not team_ids:
            return []
        ids = (
            self._session.execute(
                select(NoteTeamRow.note_id)
                .where(NoteTeamRow.team_id.in_([_as_uuid(value) for value in team_ids]))
                .distinct()
                .order_by(NoteTeamRow.note_id)
            )
            .scalars()
            .all()
        )
        return [NoteId(str(value)) for value in ids]
