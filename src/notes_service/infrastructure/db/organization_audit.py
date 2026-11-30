"""SQLAlchemy adapter for the organization audit trail (NEX-124).

Participates in the caller's unit of work, unlike the operator access log: an
audit event records a *write* that is part of the same transaction, so it must
commit with the mutation or roll back with it. Sharing the session is what makes
"no mutation without its event" true rather than merely intended.

Two behaviours are load-bearing:

* **Newest first, and stable.** ``list_page`` orders by ``occurred_at`` then
  ``id``. Ordering by the timestamp alone would make the order of two events in
  the same millisecond implementation-defined, so a page boundary could skip or
  repeat a row. The ``id`` tiebreak makes the order total.
* **Counted, never derived.** ``count`` runs its own filtered ``COUNT`` so a
  capped page cannot be mistaken for a complete trail.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session

from notes_service.application.ports.organization_audit import AuditQuery
from notes_service.domain.identity.value_objects import UserId
from notes_service.domain.organization.audit import (
    AuditAction,
    AuditResult,
    OrganizationAuditEvent,
)
from notes_service.domain.organization.value_objects import OrganizationId
from notes_service.infrastructure.db.models import OrganizationAuditRow


def _as_uuid(value: object) -> uuid.UUID:
    return uuid.UUID(str(value))


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _to_domain(row: OrganizationAuditRow) -> OrganizationAuditEvent:
    metadata = json.loads(row.metadata_json) if row.metadata_json else {}
    return OrganizationAuditEvent(
        id=row.id,
        organization_id=OrganizationId(str(row.organization_id)),
        actor_user_id=UserId(str(row.actor_user_id)),
        action=AuditAction(row.action),
        resource_type=row.resource_type,
        resource_id=row.resource_id,
        result=AuditResult(row.result),
        occurred_at=_as_utc(row.occurred_at),
        correlation_id=row.correlation_id,
        metadata={str(k): str(v) for k, v in metadata.items()},
    )


def _filters(organization_id: OrganizationId, query: AuditQuery) -> list[ColumnElement[bool]]:
    """The ``WHERE`` clauses shared by ``list_page`` and ``count``.

    Built once so the page and its total cannot disagree about what was counted.
    """
    clauses: list[ColumnElement[bool]] = [
        OrganizationAuditRow.organization_id == _as_uuid(organization_id)
    ]
    if query.actor_user_id is not None:
        clauses.append(OrganizationAuditRow.actor_user_id == _as_uuid(query.actor_user_id))
    if query.action is not None:
        clauses.append(OrganizationAuditRow.action == query.action.value)
    if query.resource_type is not None:
        clauses.append(OrganizationAuditRow.resource_type == query.resource_type)
    if query.result is not None:
        clauses.append(OrganizationAuditRow.result == query.result.value)
    if query.correlation_id is not None:
        clauses.append(OrganizationAuditRow.correlation_id == query.correlation_id)
    if query.since is not None:
        clauses.append(OrganizationAuditRow.occurred_at >= query.since)
    if query.until is not None:
        clauses.append(OrganizationAuditRow.occurred_at < query.until)
    return clauses


class SqlAlchemyOrganizationAuditRepository:
    """Append-only, org-scoped audit trail over the caller's session."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, event: OrganizationAuditEvent) -> None:
        self._session.add(
            OrganizationAuditRow(
                id=event.id,
                organization_id=_as_uuid(event.organization_id),
                actor_user_id=_as_uuid(event.actor_user_id),
                action=event.action.value,
                resource_type=event.resource_type,
                resource_id=event.resource_id,
                result=event.result.value,
                occurred_at=event.occurred_at,
                correlation_id=event.correlation_id,
                metadata_json=json.dumps(event.metadata, sort_keys=True),
            )
        )

    def list_page(
        self,
        organization_id: OrganizationId,
        *,
        query: AuditQuery,
        limit: int,
        offset: int,
    ) -> list[OrganizationAuditEvent]:
        stmt = (
            select(OrganizationAuditRow)
            .where(*_filters(organization_id, query))
            .order_by(OrganizationAuditRow.occurred_at.desc(), OrganizationAuditRow.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return [_to_domain(row) for row in self._session.scalars(stmt)]

    def count(self, organization_id: OrganizationId, *, query: AuditQuery) -> int:
        stmt = (
            select(func.count())
            .select_from(OrganizationAuditRow)
            .where(*_filters(organization_id, query))
        )
        return int(self._session.scalar(stmt) or 0)
