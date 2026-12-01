"""Organization audit events: the durable record of administrative mutations.

Why this exists
---------------
``OrgPermission.VIEW_AUDIT`` was defined for ORG_AUDITOR and
ORG_SECURITY_ADMIN, but no endpoint consumed it: the only audit trail in the
system was the *agent-scoped* tool-invocation chain, which is owner-only and
answers a different question ("what did my agent do?"). Nothing recorded "who
reshaped this tenant". This module is the domain half of closing that gap.

Two properties are load-bearing and easy to get wrong:

* **Org-scoped, not agent-scoped.** These events describe *administrative*
  mutations of a tenant. Agent tool calls stay in ``tool_invocations``; mixing
  them here would put owner-private agent activity into a view that every
  ORG_AUDITOR can read.
* **Append-only.** There is no update and no delete path. The record exists to
  be evidence of an authorised change; a store that could rewrite it would not
  be evidence.

Written in the same transaction as the mutation
-----------------------------------------------
Unlike the operator access log -- which records a *read* that already happened
and so must survive the caller's rollback -- an audit event records a *write*.
It is committed in the mutation's own unit of work, so the two cannot disagree:
no mutation lands without its event, and no event is recorded for a mutation
that rolled back. The use-case helper ``_record`` is called *before* ``commit``
for exactly this reason.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from notes_service.domain.errors import ValidationError
from notes_service.domain.identity.value_objects import UserId
from notes_service.domain.organization.value_objects import OrganizationId


class AuditAction(StrEnum):
    """A discrete administrative mutation worth recording.

    Values are dotted ``resource.verb`` strings so a filter by ``action`` reads
    the same way in the API, the CSV export, and a log line.
    """

    ORGANIZATION_CREATED = "organization.created"
    ORGANIZATION_UPDATED = "organization.updated"
    UNIT_CREATED = "unit.created"
    UNIT_MOVED = "unit.moved"
    UNIT_RENAMED = "unit.renamed"
    TEAM_CREATED = "team.created"
    TEAM_RENAMED = "team.renamed"
    TEAM_MEMBER_ADDED = "team_member.added"
    TEAM_MEMBER_REMOVED = "team_member.removed"
    MEMBER_INVITED = "member.invited"
    MEMBER_ROLE_CHANGED = "member.role_changed"
    MEMBER_MANAGER_CHANGED = "member.manager_changed"
    MEMBER_SUSPENDED = "member.suspended"
    MEMBER_REACTIVATED = "member.reactivated"
    MEMBER_DEPROVISIONED = "member.deprovisioned"
    #: An administrative *read* that copied the trail out of the system. Recorded
    #: in the same trail it exports, so "who pulled the audit data, and when" is
    #: itself auditable -- the spec requires the export to be audited, not merely
    #: gated.
    AUDIT_EXPORTED = "audit.exported"


class AuditResult(StrEnum):
    """The outcome of the mutation.

    Every event a use case emits is a ``SUCCESS``: a failed mutation raises and
    its transaction rolls back, so there is no row to write. ``DENIED`` exists
    for a future policy that records refusals, and the column check allows it,
    but nothing writes it yet -- see the module docstring of the use case for why
    recording denials needs its own transaction.
    """

    SUCCESS = "success"
    DENIED = "denied"


@dataclass(frozen=True, slots=True)
class OrganizationAuditEvent:
    """One immutable administrative action taken in an organization.

    ``correlation_id`` ties several events from one request together (for
    example, an admin action that touches a unit and its teams). It is optional
    because not every caller supplies one; the API accepts ``X-Correlation-ID``
    and falls back to ``None``.

    ``metadata`` is a small JSON-serialisable mapping of action-specific detail
    (a previous role, a new parent id). It must never hold note content or
    credentials: the audit trail is readable by every auditor in the tenant, so
    it is a record *about* changes, not a copy of the data changed.
    """

    id: uuid.UUID
    organization_id: OrganizationId
    actor_user_id: UserId
    action: AuditAction
    resource_type: str
    resource_id: str
    result: AuditResult
    occurred_at: datetime
    correlation_id: str | None
    metadata: dict[str, str]

    @staticmethod
    def create(
        *,
        organization_id: OrganizationId,
        actor_user_id: UserId,
        action: AuditAction,
        resource_type: str,
        resource_id: str,
        occurred_at: datetime,
        result: AuditResult = AuditResult.SUCCESS,
        correlation_id: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> OrganizationAuditEvent:
        """Build a validated event.

        ``resource_type`` and ``resource_id`` identify what changed without
        requiring a foreign key to every kind of resource: a unit, a team, or a
        membership all fit. They are non-empty because an event that names no
        resource cannot be investigated.
        """
        if not resource_type.strip():
            raise ValidationError("audit event resource_type must not be empty")
        if not resource_id.strip():
            raise ValidationError("audit event resource_id must not be empty")
        return OrganizationAuditEvent(
            id=uuid.uuid4(),
            organization_id=organization_id,
            actor_user_id=actor_user_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            result=result,
            occurred_at=_as_utc(occurred_at),
            correlation_id=correlation_id,
            metadata=dict(metadata or {}),
        )


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
