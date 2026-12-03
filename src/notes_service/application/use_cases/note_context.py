"""Read and maintain the organization around a note.

Two responsibilities live here because they share one rule: the *reader* may see
the organization, and only the *owner* may change it. Project, team and label
associations are organization, not authorization — neither this module nor the
context assembler treats them as a read grant.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from notes_service.application.errors import AccessDenied, ResourceNotFound
from notes_service.application.ports.authorization import Action
from notes_service.application.ports.repositories import UnitOfWork
from notes_service.application.use_cases.base import UseCase
from notes_service.domain.identity.principal import Principal
from notes_service.domain.notes.label import Label, LabelId
from notes_service.domain.notes.note import Note
from notes_service.domain.notes.project import Project, ProjectId, ProjectStatus
from notes_service.domain.notes.relationship import NoteRelationship, RelationshipType
from notes_service.domain.notes.slug import normalize_slug
from notes_service.domain.notes.tenant import require_shared_organization
from notes_service.domain.notes.value_objects import NoteId, PermissionLevel
from notes_service.domain.organization.entities import Team
from notes_service.domain.organization.value_objects import OrganizationId, TeamId


@dataclass(frozen=True, slots=True)
class ProjectView:
    id: str
    name: str
    slug: str
    description: str
    status: str


@dataclass(frozen=True, slots=True)
class TeamView:
    id: str
    name: str
    slug: str


@dataclass(frozen=True, slots=True)
class LabelView:
    id: str
    name: str
    slug: str


@dataclass(frozen=True, slots=True)
class RelatedNoteView:
    note_id: str
    title: str
    relationship: str
    direction: str
    updated_at: datetime
    historical: bool
    caller_permission: PermissionLevel | None


@dataclass(frozen=True, slots=True)
class NoteContextView:
    note_id: str
    projects: tuple[ProjectView, ...]
    teams: tuple[TeamView, ...]
    labels: tuple[LabelView, ...]
    related: tuple[RelatedNoteView, ...]
    is_historical: bool


class GetNoteContext(UseCase):
    """The organization visible to a reader of one note.

    Related notes are filtered through the same read policy as ``GET /notes/{id}``,
    so a relationship to a note the caller cannot read is silently absent. The
    relationship is *not* a permission, and the response must not become one by
    naming a note the caller could not otherwise open.
    """

    def run(self, principal: Principal, *, note_id: NoteId) -> NoteContextView:
        with self._uow_factory() as uow:
            note = self._load_note_for_read(uow, principal=principal, note_id=note_id)
            # Organization metadata is tenant-scoped. A collaborator from another
            # tenant may read the note but must not learn the owner's projects,
            # labels or teams from a different tenant.
            caller_orgs = self._active_organization_ids(uow, principal.user_id)
            projects = [
                project
                for project in uow.note_context.list_projects_for_note(note.id)
                if project.organization_id in caller_orgs
            ]
            labels = [
                label
                for label in uow.note_context.list_labels_for_note(note.id)
                if label.organization_id in caller_orgs
            ]
            teams = self._teams_for_note(uow, note.id, caller_orgs)
            related, is_historical = self._related_for_note(uow, principal, note)
            uow.commit()

        return NoteContextView(
            note_id=str(note.id),
            projects=tuple(
                ProjectView(
                    id=str(project.id),
                    name=project.name,
                    slug=project.slug,
                    description=project.description,
                    status=project.status.value,
                )
                for project in projects
            ),
            teams=tuple(
                TeamView(id=str(team.id), name=str(team.name), slug=str(team.slug))
                for team in teams
            ),
            labels=tuple(
                LabelView(id=str(label.id), name=label.name, slug=label.slug) for label in labels
            ),
            related=tuple(related),
            is_historical=is_historical,
        )

    def _teams_for_note(
        self, uow: UnitOfWork, note_id: NoteId, caller_orgs: set[OrganizationId]
    ) -> list[Team]:
        teams = []
        for team_id in uow.note_context.list_team_ids_for_note(note_id):
            team = uow.teams.get(team_id)
            if team is not None and team.organization_id in caller_orgs:
                teams.append(team)
        teams.sort(key=lambda team: (str(team.name), str(team.id)))
        return teams

    def _related_for_note(
        self, uow: UnitOfWork, principal: Principal, note: Note
    ) -> tuple[list[RelatedNoteView], bool]:
        related: list[RelatedNoteView] = []
        is_historical = False
        for relationship in uow.note_context.list_relationships_for_note(note.id):
            other_id = relationship.other_end(note.id)
            other = self._find_readable_note(uow, principal=principal, note_id=other_id)
            if other is None:
                continue
            outgoing = relationship.points_from(note.id)
            if not outgoing and relationship.relationship_type.makes_target_historical:
                # Another note supersedes/updates this one: the anchor is historical.
                is_historical = True
            related.append(
                RelatedNoteView(
                    note_id=str(other.id),
                    title=str(other.title),
                    relationship=relationship.relationship_type.value,
                    direction="outgoing" if outgoing else "incoming",
                    updated_at=other.updated_at,
                    historical=(
                        outgoing and relationship.relationship_type.makes_target_historical
                    ),
                    caller_permission=other.effective_level(principal.user_id),
                )
            )
        related.sort(key=lambda item: (-item.updated_at.timestamp(), item.note_id))
        return related, is_historical


class OrganizeNoteContext(UseCase):
    """Owner-only maintenance of a note's projects, teams, labels and links.

    The methods are application operations rather than HTTP endpoints for the P0
    slice: the showcase seed is the only caller today. Keeping them here means the
    seed exercises the same tenant and ownership rules a future editor will, and
    the invariants are tested without a route that nobody uses yet.
    """

    def create_project(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        name: str,
        slug: str | None = None,
        description: str = "",
        status: ProjectStatus = ProjectStatus.ACTIVE,
    ) -> Project:
        with self._uow_factory() as uow:
            self._require_member(uow, principal, organization_id)
            slug_value = normalize_slug(slug or name)
            existing = uow.note_context.get_project_by_slug(organization_id, slug_value)
            if existing is not None:
                return existing
            project = Project.create(
                organization_id=organization_id,
                name=name,
                slug=slug_value,
                description=description,
                status=status,
                created_at=self._clock.now(),
                updated_at=self._clock.now(),
            )
            uow.note_context.add_project(project)
            uow.commit()
            return project

    def create_label(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        name: str,
        slug: str | None = None,
    ) -> Label:
        with self._uow_factory() as uow:
            self._require_member(uow, principal, organization_id)
            slug_value = normalize_slug(slug or name)
            existing = uow.note_context.get_label_by_slug(organization_id, slug_value)
            if existing is not None:
                return existing
            label = Label.create(
                organization_id=organization_id,
                name=name,
                slug=slug_value,
                created_at=self._clock.now(),
                updated_at=self._clock.now(),
            )
            uow.note_context.add_label(label)
            uow.commit()
            return label

    def attach_project(
        self, principal: Principal, *, note_id: NoteId, project_id: ProjectId
    ) -> None:
        with self._uow_factory() as uow:
            note = self._owned_note(uow, principal, note_id)
            project = uow.note_context.get_project(project_id)
            if project is None:
                raise ResourceNotFound("project not found")
            self._require_same_tenant(
                uow,
                note,
                {project.organization_id},
                what="a note project association",
            )
            uow.note_context.attach_project(note.id, project.id)
            uow.commit()

    def attach_team(self, principal: Principal, *, note_id: NoteId, team_id: TeamId) -> None:
        with self._uow_factory() as uow:
            note = self._owned_note(uow, principal, note_id)
            team = uow.teams.get(team_id)
            if team is None:
                raise ResourceNotFound("team not found")
            self._require_same_tenant(
                uow,
                note,
                {team.organization_id},
                what="a note team association",
            )
            uow.note_context.attach_team(note.id, team.id, team.organization_id)
            uow.commit()

    def attach_label(self, principal: Principal, *, note_id: NoteId, label_id: LabelId) -> None:
        with self._uow_factory() as uow:
            note = self._owned_note(uow, principal, note_id)
            label = uow.note_context.get_label(label_id)
            if label is None:
                raise ResourceNotFound("label not found")
            self._require_same_tenant(
                uow,
                note,
                {label.organization_id},
                what="a note label association",
            )
            uow.note_context.attach_label(note.id, label.id)
            uow.commit()

    def link_notes(
        self,
        principal: Principal,
        *,
        from_note_id: NoteId,
        to_note_id: NoteId,
        relationship_type: RelationshipType,
    ) -> NoteRelationship:
        with self._uow_factory() as uow:
            source = self._owned_note(uow, principal, from_note_id)
            # The caller must be able to read the target; an unreadable target is
            # 404, never a hint that the id exists.
            target = self._load_note_for_read(uow, principal=principal, note_id=to_note_id)
            source_orgs = self._active_organization_ids(uow, source.owner_id)
            target_orgs = self._active_organization_ids(uow, target.owner_id)
            require_shared_organization(source_orgs, target_orgs, what="a note relationship")
            relationship = NoteRelationship.create(
                from_note_id=source.id,
                to_note_id=target.id,
                relationship_type=relationship_type,
                created_by=principal.user_id,
                created_at=self._clock.now(),
            )
            uow.note_context.add_relationship(relationship)
            uow.commit()
            return relationship

    # -- helpers ----------------------------------------------------------

    def _owned_note(self, uow: UnitOfWork, principal: Principal, note_id: NoteId) -> Note:
        # ORGANIZE is owner-only in the policy, so a WRITE collaborator gets 403
        # (they can read it) while a non-reader still gets 404.
        return self._load_note_for_action(
            uow,
            principal=principal,
            note_id=note_id,
            action=Action.ORGANIZE,
            denied_message="only the note owner may organize it",
        )

    def _require_member(
        self, uow: UnitOfWork, principal: Principal, organization_id: OrganizationId
    ) -> None:
        if organization_id not in self._active_organization_ids(uow, principal.user_id):
            raise AccessDenied("the caller is not an active member of this organization")

    def _require_same_tenant(
        self,
        uow: UnitOfWork,
        note: Note,
        organization_ids: set[OrganizationId],
        *,
        what: str,
    ) -> OrganizationId:
        return require_shared_organization(
            self._active_organization_ids(uow, note.owner_id),
            organization_ids,
            what=what,
        )


__all__ = [
    "GetNoteContext",
    "LabelView",
    "NoteContextView",
    "OrganizeNoteContext",
    "ProjectView",
    "RelatedNoteView",
    "TeamView",
]
