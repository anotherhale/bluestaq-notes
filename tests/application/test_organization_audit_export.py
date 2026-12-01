"""Application-layer tests for the audit CSV export (NEX-127).

The HTTP tests prove the wire contract; these prove the use case's own
guarantees, including the ones that are expensive or impossible to drive over
HTTP:

* the export writes an ``audit.exported`` event inside its own unit of work,
  committed with the read;
* a trail larger than the cap is truncated to ``MAX_AUDIT_EXPORT_ROWS`` rows and
  reports ``truncated=True`` rather than silently dropping data or blowing up on
  an unbounded read;
* the cap is enforced by reading one row past it, so ``total`` is the exported
  count, never an accidental extra row.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

import pytest
from sqlalchemy.orm import Session, sessionmaker

from notes_service.application.errors import AccessDenied, ResourceNotFound
from notes_service.application.ports.organization_audit import AuditQuery
from notes_service.application.use_cases.authorization_policy import DefaultAuthorizationProvider
from notes_service.application.use_cases.organization import (
    MAX_AUDIT_EXPORT_ROWS,
    CreateOrganization,
    ExportOrganizationAuditEvents,
    InviteOrganizationMember,
    ListOrganizationAuditEvents,
)
from notes_service.application.use_cases.organization_policy import (
    DefaultOrganizationAuthorizationProvider,
)
from notes_service.domain.identity.principal import Principal
from notes_service.domain.identity.value_objects import Email, UserId
from notes_service.domain.organization.audit import (
    AuditAction,
    AuditResult,
    OrganizationAuditEvent,
)
from notes_service.domain.organization.value_objects import (
    OrganizationId,
    OrganizationRole,
)
from notes_service.infrastructure.db.seed import DEMO_USERS
from notes_service.infrastructure.db.uow import SqlAlchemyUnitOfWork
from notes_service.infrastructure.security.clock import SystemClock

pytestmark = pytest.mark.usefixtures("seeded")

ALICE = UserId(DEMO_USERS[0].id)
BOB = UserId(DEMO_USERS[1].id)
CAROL = UserId(DEMO_USERS[2].id)
ORG = OrganizationId("00000000-0000-0000-0000-0000000000aa")
NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def principal_for(user_id: UserId) -> Principal:
    return Principal(
        user_id=user_id,
        email=Email(f"{str(user_id)[:8]}@example.com"),
        display_name="X",
        provider="demo",
        subject=str(user_id),
    )


class Harness:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def uow(self) -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(self._session_factory)

    def make(self, cls):  # type: ignore[no-untyped-def]
        return cls(
            uow_factory=self.uow,
            authorization=DefaultAuthorizationProvider(),
            organization_authorization=DefaultOrganizationAuthorizationProvider(),
            clock=SystemClock(),
        )


@pytest.fixture
def harness(session_factory: sessionmaker[Session]) -> Harness:
    return Harness(session_factory)


@pytest.fixture
def org(harness: Harness):  # type: ignore[no-untyped-def]
    created = harness.make(CreateOrganization).run(
        principal_for(ALICE), name="Acme Corp", slug="acme"
    )
    for user_id, role in (
        (BOB, OrganizationRole.ORG_MEMBER),
        (CAROL, OrganizationRole.ORG_AUDITOR),
    ):
        harness.make(InviteOrganizationMember).run(
            principal_for(ALICE),
            organization_id=created.organization.id,
            user_id=user_id,
            role=role,
        )
    return created


def _events(count: int) -> list[OrganizationAuditEvent]:
    return [
        OrganizationAuditEvent.create(
            organization_id=ORG,
            actor_user_id=ALICE,
            action=AuditAction.MEMBER_INVITED,
            resource_type="member",
            resource_id=str(ALICE),
            occurred_at=NOW,
        )
        for _ in range(count)
    ]


class _CappedRepository:
    """Stands in for the real repository to exercise the cap cheaply.

    It ignores the requested limit beyond honouring it as an upper bound, so a
    test can present "the trail has more rows than the cap" without inserting
    10,001 real rows. It records the limit it was called with, proving the use
    case reads ``cap + 1`` rather than the whole trail.
    """

    def __init__(self, available: int) -> None:
        self._available = available
        self.last_limit: int | None = None
        self.recorded: list[OrganizationAuditEvent] = []

    def list_page(
        self,
        organization_id: OrganizationId,
        *,
        query: AuditQuery,
        limit: int,
        offset: int,
    ) -> list[OrganizationAuditEvent]:
        self.last_limit = limit
        return _events(min(limit, self._available))

    def count(self, organization_id: OrganizationId, *, query: AuditQuery) -> int:
        return self._available

    def add(self, event: OrganizationAuditEvent) -> None:
        # The export records its own ``audit.exported`` event through this method;
        # capturing it proves the write happened without needing real persistence.
        self.recorded.append(event)


class TestExportRecordsItsOwnEvent:
    def test_export_writes_audit_exported_event(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        export = harness.make(ExportOrganizationAuditEvents).run(
            principal_for(ALICE), organization_id=org.organization.id
        )
        assert export.total >= 1

        trail = harness.make(ListOrganizationAuditEvents).run(
            principal_for(ALICE), organization_id=org.organization.id, limit=200
        )
        exported = [e for e in trail.items if e.action is AuditAction.AUDIT_EXPORTED]
        assert len(exported) == 1
        assert exported[0].actor_user_id == ALICE
        assert exported[0].result is AuditResult.SUCCESS

    def test_export_event_carries_filter_metadata(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        harness.make(ExportOrganizationAuditEvents).run(
            principal_for(ALICE),
            organization_id=org.organization.id,
            query=AuditQuery(action=AuditAction.MEMBER_INVITED),
        )
        trail = harness.make(ListOrganizationAuditEvents).run(
            principal_for(ALICE),
            organization_id=org.organization.id,
            query=AuditQuery(action=AuditAction.AUDIT_EXPORTED),
            limit=10,
        )
        event = trail.items[0]
        assert event.metadata["filter_action"] == "member.invited"
        assert "row_count" in event.metadata

    def test_export_event_is_not_in_its_own_output(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        export = harness.make(ExportOrganizationAuditEvents).run(
            principal_for(ALICE), organization_id=org.organization.id
        )
        assert all(e.action is not AuditAction.AUDIT_EXPORTED for e in export.items)


class TestCapabilityGate:
    def test_member_cannot_export(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        with pytest.raises(AccessDenied):
            harness.make(ExportOrganizationAuditEvents).run(
                principal_for(BOB), organization_id=org.organization.id
            )

    def test_auditor_cannot_export(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        with pytest.raises(AccessDenied):
            harness.make(ExportOrganizationAuditEvents).run(
                principal_for(CAROL), organization_id=org.organization.id
            )

    def test_auditor_may_still_view(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        page = harness.make(ListOrganizationAuditEvents).run(
            principal_for(CAROL), organization_id=org.organization.id, limit=10
        )
        assert page.total >= 1

    def test_non_member_gets_not_found(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        outsider = UserId(DEMO_USERS[3].id)
        with pytest.raises(ResourceNotFound):
            harness.make(ExportOrganizationAuditEvents).run(
                principal_for(outsider), organization_id=org.organization.id
            )


class _AuditOverrideUoW:
    """A unit-of-work proxy whose ``organization_audit`` is the capped fake.

    The real ``SqlAlchemyUnitOfWork.__enter__`` rebuilds every repository, so a
    post-construction attribute swap would be discarded. This wrapper delegates
    everything to the real unit of work except the audit repository, and its own
    ``__enter__`` returns *itself*, so the injected fake survives the context.
    """

    def __init__(self, inner: SqlAlchemyUnitOfWork, audit: _CappedRepository) -> None:
        self._inner = inner
        self.organization_audit = audit

    def __enter__(self) -> _AuditOverrideUoW:
        self._inner.__enter__()
        return self

    def __exit__(self, *exc: object) -> None:
        self._inner.__exit__(*exc)  # type: ignore[arg-type]

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)


class TestTruncation:
    def _export_with(self, harness: Harness, repo: _CappedRepository, org_id):  # type: ignore[no-untyped-def]
        use_case = ExportOrganizationAuditEvents(
            uow_factory=harness.uow,
            authorization=DefaultAuthorizationProvider(),
            organization_authorization=DefaultOrganizationAuthorizationProvider(),
            clock=SystemClock(),
        )
        original = harness.uow
        use_case._uow_factory = lambda: _AuditOverrideUoW(original(), repo)  # type: ignore[attr-defined]
        return use_case.run(principal_for(ALICE), organization_id=org_id)

    def test_export_over_the_cap_is_truncated_and_reports_it(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        repo = _CappedRepository(available=MAX_AUDIT_EXPORT_ROWS + 5)
        export = self._export_with(harness, repo, org.organization.id)
        assert export.truncated is True
        assert len(export.items) == MAX_AUDIT_EXPORT_ROWS
        assert export.total == MAX_AUDIT_EXPORT_ROWS
        # The cap is enforced by reading exactly one row past it.
        assert repo.last_limit == MAX_AUDIT_EXPORT_ROWS + 1
        # The export still recorded its own event through the (fake) repository.
        assert [e.action for e in repo.recorded] == [AuditAction.AUDIT_EXPORTED]
        # The event attests to the artefact: 10,000 rows written, not 10,001 read,
        # and it says the file was truncated so it never implies a full extract.
        event = repo.recorded[0]
        assert event.metadata["row_count"] == str(MAX_AUDIT_EXPORT_ROWS)
        assert event.metadata["truncated"] == "true"

    def test_export_under_the_cap_is_not_truncated(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        repo = _CappedRepository(available=3)
        export = self._export_with(harness, repo, org.organization.id)
        assert export.truncated is False
        assert len(export.items) == 3
        # A complete extract records its true size and no truncation marker, so a
        # reader cannot mistake a full export for a cut-off one.
        event = repo.recorded[0]
        assert event.metadata["row_count"] == "3"
        assert "truncated" not in event.metadata


class TestDataclassShape:
    def test_export_result_is_frozen(self) -> None:
        from notes_service.application.use_cases.organization import OrganizationAuditExport

        export = OrganizationAuditExport(items=(), total=0, truncated=False)
        assert dataclasses.is_dataclass(export)
        with pytest.raises(dataclasses.FrozenInstanceError):
            export.total = 1  # type: ignore[misc]
