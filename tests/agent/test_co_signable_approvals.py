"""The co-signature inbox must show exactly what the decision path will accept (NEX-130).

``DecideApprovalRequest`` admits a *tenant approver* for the second signature of a
two-person request (NEX-071), but until NEX-130 nothing let that approver *find*
one: the only listing was per-agent and owner-only, so the control was enforced
yet unreachable — an approver had to be handed an approval id out of band.

``ListCoSignableApprovals`` is the discovery half. These tests pin the properties
that make it safe:

* an eligible tenant approver sees another owner's half-signed request;
* a request that needs only one signature, or is already fully signed, or is not
  yet signed at all, is not listed;
* a caller with no co-signing authority gets an empty page (never 403 — discovery
  must not reveal that work exists to someone who cannot act on it);
* a tenant approver in a *different* tenant sees nothing (no cross-tenant leak);
* the owner who gave the first signature never sees their own request;
* **discovery and decision agree**: for every candidate owner, the request is
  listed iff the decision path would admit the caller — the NEX-129
  display/submit divergence, prevented one layer down.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from sqlalchemy.orm import Session, sessionmaker

from notes_service.application.errors import ResourceNotFound
from notes_service.application.use_cases.agents import (
    DecideApprovalRequest,
    ListCoSignableApprovals,
    OpenApprovalRequest,
    RegisterAgent,
)
from notes_service.application.use_cases.authorization_policy import DefaultAuthorizationProvider
from notes_service.domain.agent.entities import ApprovalRequest
from notes_service.domain.agent.value_objects import ApprovalStatus, Capability
from notes_service.domain.identity.principal import Principal
from notes_service.domain.identity.value_objects import Email, UserId
from notes_service.domain.organization.entities import Organization, OrganizationMembership
from notes_service.domain.organization.value_objects import (
    OrganizationRole,
    OrganizationStatus,
)
from notes_service.infrastructure.db.seed import DEMO_USERS
from notes_service.infrastructure.db.uow import SqlAlchemyUnitOfWork
from notes_service.infrastructure.security.clock import SystemClock

pytestmark = pytest.mark.usefixtures("seeded")

ALICE = UserId(DEMO_USERS[0].id)
BOB = UserId(DEMO_USERS[1].id)
CAROL = UserId(DEMO_USERS[2].id)

# A sensitive capability whose policy floor is two signatures.
SENSITIVE = Capability.DELETE_NOTE


def principal_for(user_id: UserId) -> Principal:
    return Principal(
        user_id=user_id,
        email=Email(f"{user_id}@example.com"),
        display_name="Caller",
        provider="demo",
        subject=str(user_id),
    )


@dataclass
class Harness:
    session_factory: sessionmaker[Session]
    register: RegisterAgent
    open_approval: OpenApprovalRequest
    decide: DecideApprovalRequest
    list_co_signable: ListCoSignableApprovals

    def uow(self) -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(self.session_factory)

    def agent(self, owner: Principal, *capabilities: Capability):
        return self.register.run(
            owner,
            display_name="Summarizer",
            runtime_identity="svc-summarizer",
            capabilities=[c.value for c in capabilities],
        )

    def two_person_request(self, owner: Principal, agent) -> ApprovalRequest:
        """An approval that needs two distinct humans, signed once by the owner."""
        request = self.open_approval.run(
            owner,
            agent_id=str(agent.id),
            capability=SENSITIVE.value,
            resource_ref="note:all",
        )
        with self.uow() as uow:
            stored = uow.approvals.get(request.id)
            assert stored is not None
            stored.required_approvals = 2
            uow.approvals.save(stored)
            uow.commit()
        return self.decide.run(owner, approval_id=str(request.id), approve=True)

    def unsigned_request(self, owner: Principal, agent) -> ApprovalRequest:
        """A two-person request that has *not* received its first signature."""
        request = self.open_approval.run(
            owner,
            agent_id=str(agent.id),
            capability=SENSITIVE.value,
            resource_ref="note:all",
        )
        with self.uow() as uow:
            stored = uow.approvals.get(request.id)
            assert stored is not None
            stored.required_approvals = 2
            uow.approvals.save(stored)
            uow.commit()
            reloaded = uow.approvals.get(request.id)
            assert reloaded is not None
            return reloaded

    def tenant(
        self,
        *members: tuple[UserId, OrganizationRole],
        status: OrganizationStatus = OrganizationStatus.ACTIVE,
    ) -> Organization:
        with self.uow() as uow:
            organization = Organization.create(
                slug=f"org-{len(members)}-{members[0][0]}", name="Acme", status=status
            )
            uow.organizations.add(organization)
            for user_id, role in members:
                uow.organization_memberships.add(
                    OrganizationMembership.grant(
                        organization_id=organization.id, user_id=str(user_id), role=role
                    )
                )
            uow.commit()
            return organization


@pytest.fixture
def h(session_factory: sessionmaker[Session]) -> Harness:
    auth = DefaultAuthorizationProvider()
    clock = SystemClock()

    def uow_factory() -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(session_factory)

    def make(cls, **extra):  # type: ignore[no-untyped-def]
        return cls(uow_factory=uow_factory, authorization=auth, clock=clock, **extra)

    return Harness(
        session_factory=session_factory,
        register=make(RegisterAgent),
        open_approval=make(OpenApprovalRequest),
        decide=make(DecideApprovalRequest),
        list_co_signable=make(ListCoSignableApprovals),
    )


def ids(page) -> set[str]:  # type: ignore[no-untyped-def]
    return {str(request.id) for request in page.items}


class TestAnEligibleApproverSeesTheWork:
    def test_a_tenant_approver_sees_another_owners_half_signed_request(self, h: Harness) -> None:
        alice, bob = principal_for(ALICE), principal_for(BOB)
        h.tenant((ALICE, OrganizationRole.ORG_MEMBER), (BOB, OrganizationRole.ORG_ADMIN))
        agent = h.agent(alice, SENSITIVE)
        half = h.two_person_request(alice, agent)

        page = h.list_co_signable.run(bob)

        assert str(half.id) in ids(page)
        assert page.total == 1

    def test_the_listed_request_can_actually_be_co_signed(self, h: Harness) -> None:
        """Discovery must never offer a dead button: listed ⇒ decidable."""
        alice, bob = principal_for(ALICE), principal_for(BOB)
        h.tenant((ALICE, OrganizationRole.ORG_MEMBER), (BOB, OrganizationRole.ORG_ADMIN))
        agent = h.agent(alice, SENSITIVE)
        half = h.two_person_request(alice, agent)

        page = h.list_co_signable.run(bob)
        assert str(half.id) in ids(page)

        completed = h.decide.run(bob, approval_id=str(half.id), approve=True)
        assert completed.status is ApprovalStatus.APPROVED
        assert completed.second_approver_user_id == BOB


class TestWhatIsNotListed:
    def test_a_single_signature_request_is_not_listed(self, h: Harness) -> None:
        """Only two-person requests awaiting a *second* signature are co-signable."""
        alice, bob = principal_for(ALICE), principal_for(BOB)
        h.tenant((ALICE, OrganizationRole.ORG_MEMBER), (BOB, OrganizationRole.ORG_ADMIN))
        agent = h.agent(alice, SENSITIVE)
        # A normal one-signature approval: the owner opens and decides it.
        request = h.open_approval.run(
            alice, agent_id=str(agent.id), capability=SENSITIVE.value, resource_ref="note:all"
        )
        h.decide.run(alice, approval_id=str(request.id), approve=True)

        assert h.list_co_signable.run(bob).items == []

    def test_an_unsigned_two_person_request_is_not_listed(self, h: Harness) -> None:
        """The tenant approver may not supply the *first* signature (NEX-071)."""
        alice, bob = principal_for(ALICE), principal_for(BOB)
        h.tenant((ALICE, OrganizationRole.ORG_MEMBER), (BOB, OrganizationRole.ORG_ADMIN))
        agent = h.agent(alice, SENSITIVE)
        h.unsigned_request(alice, agent)

        assert h.list_co_signable.run(bob).items == []

    def test_a_fully_signed_request_is_not_listed(self, h: Harness) -> None:
        alice, bob = principal_for(ALICE), principal_for(BOB)
        h.tenant((ALICE, OrganizationRole.ORG_MEMBER), (BOB, OrganizationRole.ORG_ADMIN))
        agent = h.agent(alice, SENSITIVE)
        half = h.two_person_request(alice, agent)
        h.decide.run(bob, approval_id=str(half.id), approve=True)

        assert h.list_co_signable.run(bob).items == []

    def test_the_first_signer_does_not_see_their_own_request(self, h: Harness) -> None:
        """Separation of duties: the owner who signed once is never a co-signer."""
        alice = principal_for(ALICE)
        # Alice is both owner and an org admin, so she holds the capability — but
        # she cannot co-sign her own agent's request.
        h.tenant((ALICE, OrganizationRole.ORG_OWNER), (BOB, OrganizationRole.ORG_MEMBER))
        agent = h.agent(alice, SENSITIVE)
        h.two_person_request(alice, agent)

        assert h.list_co_signable.run(alice).items == []


class TestTheAuthorityIsBounded:
    def test_a_caller_with_no_authority_gets_an_empty_page(self, h: Harness) -> None:
        """No co-signing authority ⇒ empty, never 403 (discovery must not leak)."""
        alice, bob = principal_for(ALICE), principal_for(BOB)
        h.tenant((ALICE, OrganizationRole.ORG_MEMBER), (BOB, OrganizationRole.ORG_MEMBER))
        agent = h.agent(alice, SENSITIVE)
        h.two_person_request(alice, agent)

        page = h.list_co_signable.run(bob)
        assert page.items == []
        assert page.total == 0

    def test_an_approver_in_a_different_tenant_sees_nothing(self, h: Harness) -> None:
        """The authority only reaches owners in a shared tenant."""
        alice, bob = principal_for(ALICE), principal_for(BOB)
        # Alice's agent lives in org A; Bob administers a *separate* org B.
        h.tenant((ALICE, OrganizationRole.ORG_MEMBER))
        h.tenant((BOB, OrganizationRole.ORG_ADMIN))
        agent = h.agent(alice, SENSITIVE)
        h.two_person_request(alice, agent)

        assert h.list_co_signable.run(bob).items == []

    def test_a_suspended_tenant_grants_no_discovery(self, h: Harness) -> None:
        alice, bob = principal_for(ALICE), principal_for(BOB)
        h.tenant(
            (ALICE, OrganizationRole.ORG_MEMBER),
            (BOB, OrganizationRole.ORG_ADMIN),
            status=OrganizationStatus.SUSPENDED,
        )
        agent = h.agent(alice, SENSITIVE)
        h.two_person_request(alice, agent)

        assert h.list_co_signable.run(bob).items == []

    def test_a_read_only_role_is_not_an_approver(self, h: Harness) -> None:
        alice, bob = principal_for(ALICE), principal_for(BOB)
        h.tenant((ALICE, OrganizationRole.ORG_MEMBER), (BOB, OrganizationRole.ORG_AUDITOR))
        agent = h.agent(alice, SENSITIVE)
        h.two_person_request(alice, agent)

        assert h.list_co_signable.run(bob).items == []


class TestDiscoveryAndDecisionAgree:
    def test_every_listed_request_is_accepted_by_the_decision_path(self, h: Harness) -> None:
        """The lockstep invariant, in the direction that matters.

        For each request discovery returns, the decision path must accept the
        caller. This is what keeps the inbox from offering a button that 404s.
        """
        alice, bob = principal_for(ALICE), principal_for(BOB)
        h.tenant((ALICE, OrganizationRole.ORG_MEMBER), (BOB, OrganizationRole.ORG_ADMIN))
        agent = h.agent(alice, SENSITIVE)
        half = h.two_person_request(alice, agent)

        page = h.list_co_signable.run(bob)
        assert str(half.id) in ids(page)

        # If discovery and decision disagreed, this would raise ResourceNotFound.
        completed = h.decide.run(bob, approval_id=str(half.id), approve=True)
        assert completed.second_approver_user_id == BOB

    def test_a_request_the_decision_path_refuses_is_not_listed(self, h: Harness) -> None:
        """The other direction: not-listed ⇒ the decision path would refuse.

        A caller with no shared tenant must get both an empty inbox *and* a 404
        from the decision route — the two must not disagree in either direction.
        """
        alice, bob = principal_for(ALICE), principal_for(BOB)
        h.tenant((ALICE, OrganizationRole.ORG_MEMBER))
        h.tenant((BOB, OrganizationRole.ORG_ADMIN))
        agent = h.agent(alice, SENSITIVE)
        half = h.two_person_request(alice, agent)

        assert h.list_co_signable.run(bob).items == []
        with pytest.raises(ResourceNotFound):
            h.decide.run(bob, approval_id=str(half.id), approve=True)
