"""Organization audit trail: emission, filtering, and access control (NEX-124).

These run the real adapters against a real (SQLite) database, like the rest of
``test_organization.py``: the point is to prove the whole slice — the use case
writes the event in the mutation's transaction, the SQLAlchemy adapter stores and
reads it, and the ``view_audit`` gate decides who may see it.

The tests fall into three groups, and each guards a distinct way the feature can
be wrong:

* **Emission** — a mutation that succeeds records exactly one event naming the
  right actor, action, and resource; a mutation that *fails* records nothing,
  because its transaction rolled back. That second half is what proves the event
  shares the mutation's transaction rather than being written optimistically.
* **Filtering and paging** — the read is server-side and counted, so a page can
  never be mistaken for a complete trail.
* **Access control** — ``view_audit`` is the gate; a member without it gets 403,
  a non-member gets 404.
"""

from __future__ import annotations

import pytest
from sqlalchemy.orm import Session, sessionmaker

from notes_service.application.errors import AccessDenied, ResourceNotFound
from notes_service.application.ports.organization_audit import AuditQuery
from notes_service.application.use_cases.authorization_policy import DefaultAuthorizationProvider
from notes_service.application.use_cases.organization import (
    AddTeamMember,
    ChangeMemberRole,
    CreateOrganization,
    CreateOrganizationUnit,
    CreateTeam,
    DeprovisionMember,
    InviteOrganizationMember,
    ListOrganizationAuditEvents,
    ListOrganizationUnits,
    SetMemberManager,
    SuspendMember,
    UpdateOrganization,
)
from notes_service.application.use_cases.organization_policy import (
    DefaultOrganizationAuthorizationProvider,
)
from notes_service.domain.identity.principal import Principal
from notes_service.domain.identity.value_objects import Email, UserId
from notes_service.domain.organization.audit import AuditAction, AuditResult
from notes_service.domain.organization.value_objects import (
    OrganizationId,
    OrganizationRole,
    OrgUnitType,
    TeamRole,
)
from notes_service.infrastructure.db.seed import DEMO_USERS
from notes_service.infrastructure.db.uow import SqlAlchemyUnitOfWork
from notes_service.infrastructure.security.clock import SystemClock

pytestmark = pytest.mark.usefixtures("seeded")

ALICE = UserId(DEMO_USERS[0].id)
BOB = UserId(DEMO_USERS[1].id)
CAROL = UserId(DEMO_USERS[2].id)
DAVE = UserId(DEMO_USERS[3].id)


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

    def audit(self, org_id):  # type: ignore[no-untyped-def]
        """Every event for an organization, unpaged, for assertions."""
        return self.make(ListOrganizationAuditEvents).run(
            principal_for(ALICE), organization_id=org_id, limit=200
        )


@pytest.fixture
def harness(session_factory: sessionmaker[Session]) -> Harness:
    return Harness(session_factory)


@pytest.fixture
def org(harness: Harness):  # type: ignore[no-untyped-def]
    """An organization owned by Alice, with Bob a plain member and Carol auditor."""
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


class TestEmission:
    def test_creation_records_an_event(self, harness: Harness) -> None:
        created = harness.make(CreateOrganization).run(
            principal_for(ALICE), name="Acme", slug="acme", correlation_id="corr-1"
        )
        page = harness.audit(created.organization.id)
        assert page.total == 1
        event = page.items[0]
        assert event.action is AuditAction.ORGANIZATION_CREATED
        assert event.actor_user_id == ALICE
        assert event.resource_type == "organization"
        assert event.resource_id == str(created.organization.id)
        assert event.correlation_id == "corr-1"
        assert event.result is AuditResult.SUCCESS

    def test_each_mutation_records_its_own_action(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        org_id = org.organization.id
        unit = harness.make(CreateOrganizationUnit).run(
            principal_for(ALICE),
            organization_id=org_id,
            name="Engineering",
            slug="engineering",
            unit_type=OrgUnitType.DEPARTMENT,
        )
        harness.make(CreateTeam).run(
            principal_for(ALICE),
            organization_id=org_id,
            unit_id=unit.id,
            name="Platform",
            slug="platform",
        )
        harness.make(UpdateOrganization).run(
            principal_for(ALICE), organization_id=org_id, name="Acme Renamed"
        )
        actions = {e.action for e in harness.audit(org_id).items}
        assert {
            AuditAction.ORGANIZATION_CREATED,
            AuditAction.MEMBER_INVITED,
            AuditAction.UNIT_CREATED,
            AuditAction.TEAM_CREATED,
            AuditAction.ORGANIZATION_UPDATED,
        } <= actions

    def test_role_change_records_old_and_new_role(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        org_id = org.organization.id
        members = harness.make(ListOrganizationAuditEvents).run(
            principal_for(ALICE), organization_id=org_id
        )
        assert members.total >= 1  # sanity: the trail is readable
        # Find Bob's membership id via the members listing.
        from notes_service.application.use_cases.organization import ListOrganizationMembers

        roster = harness.make(ListOrganizationMembers).run(
            principal_for(ALICE), organization_id=org_id
        )
        bob_membership = next(m for m in roster.items if str(m.user_id) == str(BOB))
        harness.make(ChangeMemberRole).run(
            principal_for(ALICE),
            organization_id=org_id,
            membership_id=bob_membership.id,
            role=OrganizationRole.ORG_ADMIN,
        )
        change = next(
            e for e in harness.audit(org_id).items if e.action is AuditAction.MEMBER_ROLE_CHANGED
        )
        assert change.metadata["from_role"] == "org_member"
        assert change.metadata["to_role"] == "org_admin"
        assert change.metadata["user_id"] == str(BOB)

    def test_lifecycle_actions_are_distinct(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        org_id = org.organization.id
        from notes_service.application.use_cases.organization import ListOrganizationMembers

        roster = harness.make(ListOrganizationMembers).run(
            principal_for(ALICE), organization_id=org_id
        )
        bob = next(m for m in roster.items if str(m.user_id) == str(BOB))

        harness.make(SuspendMember).run(
            principal_for(ALICE), organization_id=org_id, membership_id=bob.id
        )
        harness.make(DeprovisionMember).run(
            principal_for(ALICE), organization_id=org_id, membership_id=bob.id
        )
        actions = [e.action for e in harness.audit(org_id).items]
        assert AuditAction.MEMBER_SUSPENDED in actions
        assert AuditAction.MEMBER_DEPROVISIONED in actions

    def test_team_member_events(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        org_id = org.organization.id
        unit = harness.make(CreateOrganizationUnit).run(
            principal_for(ALICE), organization_id=org_id, name="Eng", slug="eng"
        )
        team = harness.make(CreateTeam).run(
            principal_for(ALICE),
            organization_id=org_id,
            unit_id=unit.id,
            name="Core",
            slug="core",
        )
        harness.make(AddTeamMember).run(
            principal_for(ALICE),
            organization_id=org_id,
            team_id=team.id,
            user_id=BOB,
            role=TeamRole.TEAM_MEMBER,
        )
        actions = [e.action for e in harness.audit(org_id).items]
        assert AuditAction.TEAM_MEMBER_ADDED in actions

    def test_manager_change_event(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        org_id = org.organization.id
        from notes_service.application.use_cases.organization import ListOrganizationMembers

        roster = harness.make(ListOrganizationMembers).run(
            principal_for(ALICE), organization_id=org_id
        )
        bob = next(m for m in roster.items if str(m.user_id) == str(BOB))
        harness.make(SetMemberManager).run(
            principal_for(ALICE),
            organization_id=org_id,
            membership_id=bob.id,
            manager_user_id=ALICE,
        )
        manager_event = next(
            e for e in harness.audit(org_id).items if e.action is AuditAction.MEMBER_MANAGER_CHANGED
        )
        assert manager_event.metadata["manager_user_id"] == str(ALICE)

    def test_reactivation_records_an_event(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        """Suspending then reactivating must produce both events.

        The reactivation event is emitted *inside* the ``not grants_access``
        branch, because reactivating an already-active member is a no-op that must
        not be recorded as if it had happened. This test exercises the branch that
        actually mutates, so it fails if the event is moved out of it (or dropped).
        """
        org_id = org.organization.id
        from notes_service.application.use_cases.organization import (
            ListOrganizationMembers,
            ReactivateMember,
        )

        roster = harness.make(ListOrganizationMembers).run(
            principal_for(ALICE), organization_id=org_id
        )
        bob = next(m for m in roster.items if str(m.user_id) == str(BOB))
        harness.make(SuspendMember).run(
            principal_for(ALICE), organization_id=org_id, membership_id=bob.id
        )
        harness.make(ReactivateMember).run(
            principal_for(ALICE), organization_id=org_id, membership_id=bob.id
        )
        actions = [e.action for e in harness.audit(org_id).items]
        assert AuditAction.MEMBER_SUSPENDED in actions
        assert AuditAction.MEMBER_REACTIVATED in actions

    def test_reactivating_an_active_member_records_nothing(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        """A no-op reactivation must not add a phantom event to the trail."""
        org_id = org.organization.id
        from notes_service.application.use_cases.organization import (
            ListOrganizationMembers,
            ReactivateMember,
        )

        roster = harness.make(ListOrganizationMembers).run(
            principal_for(ALICE), organization_id=org_id
        )
        bob = next(m for m in roster.items if str(m.user_id) == str(BOB))
        before = harness.audit(org_id).total
        harness.make(ReactivateMember).run(
            principal_for(ALICE), organization_id=org_id, membership_id=bob.id
        )
        assert harness.audit(org_id).total == before


class TestDomainValidation:
    """``OrganizationAuditEvent.create`` refuses an event that names no resource.

    An event that cannot be tied to *what* changed is useless to an investigator,
    so the guard is a domain invariant, not a nicety. These run the entity
    directly: the use cases always pass a real id, so only a unit test can reach
    the guard.
    """

    def test_empty_resource_type_is_rejected(self) -> None:
        from datetime import UTC, datetime

        from notes_service.domain.errors import ValidationError
        from notes_service.domain.organization.audit import OrganizationAuditEvent

        with pytest.raises(ValidationError):
            OrganizationAuditEvent.create(
                organization_id=OrganizationId("00000000-0000-0000-0000-000000000001"),
                actor_user_id=ALICE,
                action=AuditAction.ORGANIZATION_CREATED,
                resource_type="   ",
                resource_id="x",
                occurred_at=datetime.now(UTC),
            )

    def test_empty_resource_id_is_rejected(self) -> None:
        from datetime import UTC, datetime

        from notes_service.domain.errors import ValidationError
        from notes_service.domain.organization.audit import OrganizationAuditEvent

        with pytest.raises(ValidationError):
            OrganizationAuditEvent.create(
                organization_id=OrganizationId("00000000-0000-0000-0000-000000000001"),
                actor_user_id=ALICE,
                action=AuditAction.ORGANIZATION_CREATED,
                resource_type="organization",
                resource_id="",
                occurred_at=datetime.now(UTC),
            )


class TestFailedMutationRecordsNothing:
    """A rolled-back mutation must leave no event — that is what proves the event
    is written in the mutation's own transaction, not optimistically."""

    def test_denied_mutation_records_nothing(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        org_id = org.organization.id
        before = harness.audit(org_id).total
        # Bob is a plain member: MANAGE_UNITS is denied.
        with pytest.raises(AccessDenied):
            harness.make(CreateOrganizationUnit).run(
                principal_for(BOB), organization_id=org_id, name="Nope", slug="nope"
            )
        assert harness.audit(org_id).total == before

    def test_invalid_mutation_records_nothing(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        org_id = org.organization.id
        before = harness.audit(org_id).total
        # A duplicate unit slug is rejected before the event is written.
        harness.make(CreateOrganizationUnit).run(
            principal_for(ALICE), organization_id=org_id, name="Eng", slug="eng"
        )
        after_first = harness.audit(org_id).total
        from notes_service.application.errors import InvalidInput

        with pytest.raises(InvalidInput):
            harness.make(CreateOrganizationUnit).run(
                principal_for(ALICE), organization_id=org_id, name="Eng 2", slug="eng"
            )
        assert harness.audit(org_id).total == after_first
        assert after_first == before + 1


class TestTransactionAtomicity:
    """The event shares the mutation's transaction, so neither can outlive the other.

    ``test_invalid_mutation_records_nothing`` fails *before* the event is written
    (the use case validates first), so on its own it does not prove the event is
    in the same transaction — a refactor giving the audit adapter its own session
    (the ``operator_access_log`` pattern this design deliberately rejects) would
    still pass it. These tests fail *at commit*, after both the mutation and its
    event are staged, which is the only point that distinguishes "one transaction"
    from "two transactions that usually agree".
    """

    def test_commit_failure_leaves_neither_the_mutation_nor_its_event(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        harness = Harness(session_factory)
        org = harness.make(CreateOrganization).run(
            principal_for(ALICE), name="Atomic Co", slug="atomic"
        )
        org_id = org.organization.id
        before_events = harness.audit(org_id).total

        class CommitFails(SqlAlchemyUnitOfWork):
            def commit(self) -> None:
                raise RuntimeError("simulated commit failure")

        def failing_uow() -> SqlAlchemyUnitOfWork:
            return CommitFails(session_factory)

        use_case = CreateOrganizationUnit(
            uow_factory=failing_uow,
            authorization=DefaultAuthorizationProvider(),
            organization_authorization=DefaultOrganizationAuthorizationProvider(),
            clock=SystemClock(),
        )
        with pytest.raises(RuntimeError, match="simulated commit failure"):
            use_case.run(principal_for(ALICE), organization_id=org_id, name="Eng", slug="eng")

        # Neither the unit nor the event it recorded survived the failed commit.
        assert harness.audit(org_id).total == before_events
        listed = harness.make(ListOrganizationUnits).run(
            principal_for(ALICE), organization_id=org_id
        )
        assert all(unit.slug != "eng" for unit in listed)


class TestFilteringAndPaging:
    def test_newest_first(self, harness: Harness) -> None:
        created = harness.make(CreateOrganization).run(
            principal_for(ALICE), name="Acme", slug="acme"
        )
        harness.make(UpdateOrganization).run(
            principal_for(ALICE), organization_id=created.organization.id, name="Acme Two"
        )
        items = harness.audit(created.organization.id).items
        assert items[0].action is AuditAction.ORGANIZATION_UPDATED
        assert items[1].action is AuditAction.ORGANIZATION_CREATED

    def test_filter_by_action(self, harness: Harness) -> None:
        created = harness.make(CreateOrganization).run(
            principal_for(ALICE), name="Acme", slug="acme"
        )
        org_id = created.organization.id
        harness.make(CreateOrganizationUnit).run(
            principal_for(ALICE), organization_id=org_id, name="Eng", slug="eng"
        )
        page = harness.make(ListOrganizationAuditEvents).run(
            principal_for(ALICE),
            organization_id=org_id,
            query=AuditQuery(action=AuditAction.UNIT_CREATED),
        )
        assert page.total == 1
        assert page.items[0].action is AuditAction.UNIT_CREATED

    def test_filter_by_actor(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        org_id = org.organization.id
        # Alice invited both members; filter to her events only.
        page = harness.make(ListOrganizationAuditEvents).run(
            principal_for(ALICE),
            organization_id=org_id,
            query=AuditQuery(actor_user_id=str(ALICE)),
        )
        assert all(str(e.actor_user_id) == str(ALICE) for e in page.items)
        assert page.total == len(page.items)

    def test_filter_by_correlation_id(self, harness: Harness) -> None:
        created = harness.make(CreateOrganization).run(
            principal_for(ALICE), name="Acme", slug="acme", correlation_id="batch-9"
        )
        harness.make(UpdateOrganization).run(
            principal_for(ALICE),
            organization_id=created.organization.id,
            name="Acme Two",
            correlation_id="other",
        )
        page = harness.make(ListOrganizationAuditEvents).run(
            principal_for(ALICE),
            organization_id=created.organization.id,
            query=AuditQuery(correlation_id="batch-9"),
        )
        assert page.total == 1

    def test_page_is_bounded_but_total_counts_all(self, harness: Harness) -> None:
        created = harness.make(CreateOrganization).run(
            principal_for(ALICE), name="Acme", slug="acme"
        )
        org_id = created.organization.id
        for i in range(5):
            harness.make(CreateOrganizationUnit).run(
                principal_for(ALICE), organization_id=org_id, name=f"U{i}", slug=f"u{i}"
            )
        page = harness.make(ListOrganizationAuditEvents).run(
            principal_for(ALICE), organization_id=org_id, limit=2, offset=0
        )
        assert len(page.items) == 2
        # 1 creation + 5 units = 6, even though the page holds 2.
        assert page.total == 6

    def test_offset_pages_without_repeating(self, harness: Harness) -> None:
        """``offset`` must actually skip rows. Without it page 2 re-serves page 1,
        so a caller walking the trail sees duplicates and never the tail — the
        classic pagination defect that a single-page test cannot see."""
        created = harness.make(CreateOrganization).run(
            principal_for(ALICE), name="Acme", slug="acme"
        )
        org_id = created.organization.id
        for i in range(4):
            harness.make(CreateOrganizationUnit).run(
                principal_for(ALICE), organization_id=org_id, name=f"U{i}", slug=f"u{i}"
            )
        first = harness.make(ListOrganizationAuditEvents).run(
            principal_for(ALICE), organization_id=org_id, limit=2, offset=0
        )
        second = harness.make(ListOrganizationAuditEvents).run(
            principal_for(ALICE), organization_id=org_id, limit=2, offset=2
        )
        first_ids = {e.id for e in first.items}
        second_ids = {e.id for e in second.items}
        assert len(first_ids) == 2
        assert len(second_ids) == 2
        assert first_ids.isdisjoint(second_ids)

    def test_since_is_inclusive(self, harness: Harness) -> None:
        """An event at exactly ``since`` is in the window: a boundary event is
        never silently dropped, which would make a paged window skip a row."""
        created = harness.make(CreateOrganization).run(
            principal_for(ALICE), name="Acme", slug="acme"
        )
        only = harness.audit(created.organization.id).items[0]
        page = harness.make(ListOrganizationAuditEvents).run(
            principal_for(ALICE),
            organization_id=created.organization.id,
            query=AuditQuery(since=only.occurred_at),
        )
        assert page.total == 1

    def test_until_is_exclusive(self, harness: Harness) -> None:
        """An event at exactly ``until`` is outside the window. If ``until`` were
        inclusive, two adjacent pages that meet at a boundary instant would both
        contain the boundary event, double-counting it."""
        created = harness.make(CreateOrganization).run(
            principal_for(ALICE), name="Acme", slug="acme"
        )
        only = harness.audit(created.organization.id).items[0]
        page = harness.make(ListOrganizationAuditEvents).run(
            principal_for(ALICE),
            organization_id=created.organization.id,
            query=AuditQuery(until=only.occurred_at),
        )
        assert page.total == 0


class TestAccessControl:
    def test_auditor_may_read(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        page = harness.make(ListOrganizationAuditEvents).run(
            principal_for(CAROL), organization_id=org.organization.id
        )
        assert page.total >= 1

    def test_plain_member_gets_forbidden(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        with pytest.raises(AccessDenied):
            harness.make(ListOrganizationAuditEvents).run(
                principal_for(BOB), organization_id=org.organization.id
            )

    def test_non_member_gets_not_found(self, harness: Harness, org) -> None:  # type: ignore[no-untyped-def]
        with pytest.raises(ResourceNotFound):
            harness.make(ListOrganizationAuditEvents).run(
                principal_for(DAVE), organization_id=org.organization.id
            )

    def test_audit_is_scoped_to_one_tenant(self, harness: Harness) -> None:
        """An auditor of one organization must not see another's events."""
        acme = harness.make(CreateOrganization).run(principal_for(ALICE), name="Acme", slug="acme")
        other = harness.make(CreateOrganization).run(principal_for(BOB), name="Other", slug="other")
        page = harness.make(ListOrganizationAuditEvents).run(
            principal_for(ALICE), organization_id=acme.organization.id
        )
        assert all(str(e.organization_id) == str(acme.organization.id) for e in page.items)
        assert page.total == 1  # only Acme's creation, not Other's
        other_page = harness.make(ListOrganizationAuditEvents).run(
            principal_for(BOB), organization_id=other.organization.id
        )
        assert other_page.total == 1
