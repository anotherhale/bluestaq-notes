"""Tenant checks for note organization.

Notes predate organizations in this product: a note is owned by a user, and the
tenant a user acts in is expressed by their active organization memberships.
That makes "same tenant" a set intersection rather than a column comparison.
Keeping the rule here means the persistence adapter and the application use case
cannot disagree about whether two records may be linked.
"""

from __future__ import annotations

from collections.abc import Iterable

from notes_service.domain.errors import InvariantViolation
from notes_service.domain.organization.value_objects import OrganizationId


def shared_organization(
    left: Iterable[OrganizationId], right: Iterable[OrganizationId]
) -> OrganizationId | None:
    """Return one organization both sides belong to, or ``None``.

    Deterministic: sorted by the organization's string value, so a caller that
    records the chosen tenant gets the same answer on every run.
    """
    common = set(left) & set(right)
    if not common:
        return None
    return sorted(common, key=str)[0]


def require_shared_organization(
    left: Iterable[OrganizationId],
    right: Iterable[OrganizationId],
    *,
    what: str,
) -> OrganizationId:
    """Return the shared tenant or raise, failing closed on a cross-tenant link."""
    organization_id = shared_organization(left, right)
    if organization_id is None:
        raise InvariantViolation(f"{what} must stay inside one organization")
    return organization_id
