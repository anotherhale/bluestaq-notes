"""Persistence port for organization audit events.

The read side is a filtered, paged query rather than a ``list_all``: an
organization's audit trail is unbounded (every admin action adds a row), so an
unfiltered read would be both a database read and a response body that grows
without limit. The port therefore makes the *filters* required arguments and the
page window explicit, so no call site can accidentally ask for everything.

As with the organization repositories, there is deliberately no cross-tenant
read: every method is scoped by ``organization_id``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

from notes_service.domain.organization.audit import AuditAction, AuditResult, OrganizationAuditEvent
from notes_service.domain.organization.value_objects import OrganizationId


@dataclass(frozen=True, slots=True)
class AuditQuery:
    """The server-side filter for one audit-trail read.

    Every field is optional except the organization scope, which is a separate
    argument on :meth:`OrganizationAuditRepository.list_page`. An unset field
    means "do not filter on this dimension"; that is deliberately different from
    an empty string, which a caller could otherwise use to ask for nothing and
    silently get an empty page.
    """

    actor_user_id: str | None = None
    action: AuditAction | None = None
    resource_type: str | None = None
    result: AuditResult | None = None
    correlation_id: str | None = None
    since: datetime | None = None
    until: datetime | None = None


@runtime_checkable
class OrganizationAuditRepository(Protocol):
    """Append-only persistence port for :class:`OrganizationAuditEvent`."""

    def add(self, event: OrganizationAuditEvent) -> None: ...

    def list_page(
        self,
        organization_id: OrganizationId,
        *,
        query: AuditQuery,
        limit: int,
        offset: int,
    ) -> list[OrganizationAuditEvent]:
        """One page of events, newest first, matching ``query``."""
        ...

    def count(self, organization_id: OrganizationId, *, query: AuditQuery) -> int:
        """The exact size of the filtered set.

        Counted, never ``len(items)``: a page-derived total cannot tell a
        complete trail from the first 50 of 5,000.
        """
        ...
