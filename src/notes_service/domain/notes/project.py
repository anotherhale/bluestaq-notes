"""An organization-scoped project: a durable initiative notes belong to.

A project is *organisation only*. Membership of a project, or a note's
association with one, is a discovery signal for context assembly and never a
permission to read a note. That separation is deliberate: the moment a project
implied access, adding a note to an initiative would silently widen who can read
it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum

from notes_service.domain.errors import ValidationError
from notes_service.domain.notes.slug import normalize_slug
from notes_service.domain.organization.value_objects import OrganizationId

MAX_PROJECT_NAME_LENGTH = 120
MAX_PROJECT_DESCRIPTION_LENGTH = 2000


def _utcnow() -> datetime:
    return datetime.now(UTC)


class ProjectId(uuid.UUID):
    """Strongly-typed identifier for a project."""

    __slots__ = ()

    @classmethod
    def new(cls) -> ProjectId:
        return cls(str(uuid.uuid4()))


class ProjectStatus(StrEnum):
    PLANNED = "planned"
    ACTIVE = "active"
    ARCHIVED = "archived"


@dataclass(frozen=True, slots=True)
class Project:
    """A named initiative inside one organization.

    Frozen because a project's identity and tenant scope are not mutable: a
    rename or status change is a new value derived with :meth:`renamed` or
    :meth:`with_status`, not an in-place edit that a stale reference could miss.
    """

    id: ProjectId
    organization_id: OrganizationId
    name: str
    slug: str
    description: str = ""
    status: ProjectStatus = ProjectStatus.ACTIVE
    created_at: datetime = field(default_factory=_utcnow)
    updated_at: datetime = field(default_factory=_utcnow)

    def __post_init__(self) -> None:
        name = self.name.strip()
        if not name:
            raise ValidationError("a project name must not be blank")
        if len(name) > MAX_PROJECT_NAME_LENGTH:
            raise ValidationError(
                f"a project name must be at most {MAX_PROJECT_NAME_LENGTH} characters"
            )
        if not isinstance(self.status, ProjectStatus):
            raise ValidationError("a project requires a ProjectStatus")
        description = self.description.strip()
        if len(description) > MAX_PROJECT_DESCRIPTION_LENGTH:
            raise ValidationError(
                f"a project description must be at most {MAX_PROJECT_DESCRIPTION_LENGTH} characters"
            )
        # Normalise through the shared rule rather than trusting the caller's
        # spelling: two spellings must not become two projects.
        slug = normalize_slug(self.slug or name)
        if slug != self.slug:
            object.__setattr__(self, "slug", slug)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "description", description)

    @classmethod
    def create(
        cls,
        *,
        organization_id: OrganizationId,
        name: str,
        slug: str | None = None,
        description: str = "",
        status: ProjectStatus = ProjectStatus.ACTIVE,
        project_id: ProjectId | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
    ) -> Project:
        now = created_at or _utcnow()
        return cls(
            id=project_id or ProjectId.new(),
            organization_id=organization_id,
            name=name,
            slug=slug or normalize_slug(name),
            description=description,
            status=status,
            created_at=now,
            updated_at=updated_at or now,
        )

    def renamed(self, name: str, *, now: datetime | None = None) -> Project:
        """Return a copy with a new display name, keeping the slug stable.

        The slug is an identity a link or a seed may refer to; renaming the
        display label must not orphan it.
        """
        return Project(
            id=self.id,
            organization_id=self.organization_id,
            name=name,
            slug=self.slug,
            description=self.description,
            status=self.status,
            created_at=self.created_at,
            updated_at=now or _utcnow(),
        )

    def with_status(self, status: ProjectStatus, *, now: datetime | None = None) -> Project:
        return Project(
            id=self.id,
            organization_id=self.organization_id,
            name=self.name,
            slug=self.slug,
            description=self.description,
            status=status,
            created_at=self.created_at,
            updated_at=now or _utcnow(),
        )
