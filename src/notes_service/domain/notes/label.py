"""Organization-scoped reusable labels.

A label is a tenant-wide vocabulary entry, not free text on a note. That choice
is what makes "all architecture decisions" a query rather than a spelling
exercise, and it keeps two tenants' identically named labels distinct without a
composite display key. Labels are metadata only: attaching one never grants
access to a note.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from notes_service.domain.errors import ValidationError
from notes_service.domain.notes.slug import normalize_slug
from notes_service.domain.organization.value_objects import OrganizationId

MAX_LABEL_NAME_LENGTH = 60


def _utcnow() -> datetime:
    return datetime.now(UTC)


class LabelId(uuid.UUID):
    """Strongly-typed identifier for a label."""

    __slots__ = ()

    @classmethod
    def new(cls) -> LabelId:
        return cls(str(uuid.uuid4()))


@dataclass(frozen=True, slots=True)
class Label:
    """A reusable classification inside one organization."""

    id: LabelId
    organization_id: OrganizationId
    name: str
    slug: str
    created_at: datetime = field(default_factory=_utcnow)
    updated_at: datetime = field(default_factory=_utcnow)

    def __post_init__(self) -> None:
        # Display names are whitespace-normalised so " action-item " and
        # "action-item" cannot both exist as distinct rows in a picker.
        name = " ".join(self.name.split())
        if not name:
            raise ValidationError("a label name must not be blank")
        if len(name) > MAX_LABEL_NAME_LENGTH:
            raise ValidationError(
                f"a label name must be at most {MAX_LABEL_NAME_LENGTH} characters"
            )
        slug = normalize_slug(self.slug or name)
        if slug != self.slug:
            object.__setattr__(self, "slug", slug)
        object.__setattr__(self, "name", name)

    @classmethod
    def create(
        cls,
        *,
        organization_id: OrganizationId,
        name: str,
        slug: str | None = None,
        label_id: LabelId | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
    ) -> Label:
        now = created_at or _utcnow()
        return cls(
            id=label_id or LabelId.new(),
            organization_id=organization_id,
            name=name,
            slug=slug or normalize_slug(name),
            created_at=now,
            updated_at=updated_at or now,
        )
