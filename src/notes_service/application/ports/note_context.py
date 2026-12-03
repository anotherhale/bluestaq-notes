"""Persistence port for note organization: projects, labels, teams, relationships.

The port is deliberately tenant-explicit. Every lookup that could otherwise reach
another organization's rows takes an ``OrganizationId``, so a caller cannot forget
the scope and a cross-tenant read is a missing argument rather than a missing
``WHERE`` clause.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from notes_service.domain.notes.label import Label, LabelId
from notes_service.domain.notes.project import Project, ProjectId
from notes_service.domain.notes.relationship import NoteRelationship
from notes_service.domain.notes.value_objects import NoteId
from notes_service.domain.organization.value_objects import OrganizationId, TeamId


@runtime_checkable
class NoteContextRepository(Protocol):
    """Projects, labels, note-team links and typed note relationships."""

    # -- projects ---------------------------------------------------------

    def add_project(self, project: Project) -> None: ...

    def get_project(self, project_id: ProjectId) -> Project | None: ...

    def get_project_by_slug(self, organization_id: OrganizationId, slug: str) -> Project | None:
        """Resolve a slug *inside* one organization; never globally."""
        ...

    def list_projects_for_organization(self, organization_id: OrganizationId) -> list[Project]: ...

    def list_projects_for_note(self, note_id: NoteId) -> list[Project]: ...

    def attach_project(self, note_id: NoteId, project_id: ProjectId) -> None:
        """Link a note to a project. Idempotent: an existing edge is a no-op."""
        ...

    # -- labels -----------------------------------------------------------

    def add_label(self, label: Label) -> None: ...

    def get_label(self, label_id: LabelId) -> Label | None: ...

    def get_label_by_slug(self, organization_id: OrganizationId, slug: str) -> Label | None: ...

    def list_labels_for_organization(self, organization_id: OrganizationId) -> list[Label]: ...

    def list_labels_for_note(self, note_id: NoteId) -> list[Label]: ...

    def attach_label(self, note_id: NoteId, label_id: LabelId) -> None: ...

    # -- teams ------------------------------------------------------------

    def attach_team(
        self, note_id: NoteId, team_id: TeamId, organization_id: OrganizationId
    ) -> None: ...

    def list_team_ids_for_note(self, note_id: NoteId) -> list[TeamId]: ...

    def list_note_ids_for_team(self, team_id: TeamId) -> list[NoteId]: ...

    # -- typed relationships ---------------------------------------------

    def add_relationship(self, relationship: NoteRelationship) -> None: ...

    def list_relationships_for_note(self, note_id: NoteId) -> list[NoteRelationship]:
        """Every edge whose source or target is ``note_id``, oldest first."""
        ...

    # -- discovery --------------------------------------------------------

    def list_note_ids_for_projects(self, project_ids: Sequence[ProjectId]) -> list[NoteId]: ...

    def list_note_ids_for_labels(self, label_ids: Sequence[LabelId]) -> list[NoteId]: ...

    def list_note_ids_for_teams(self, team_ids: Sequence[TeamId]) -> list[NoteId]: ...
