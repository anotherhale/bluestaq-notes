"""The showcase organization: structure, roles, idempotency and boundaries.

The showcase notes dataset is tested for *content* consistency. This suite is
about the administrative half, and it asserts through the same use cases the API
calls rather than reading rows: a role assignment only means something if the
capability matrix behind it is real, and a membership only means something if
the policy that consumes it refuses a non-member.

What is pinned here:

* one organization, its documented identity, and the owner who built it;
* the unit tree, the teams inside their units, and the team rosters;
* role assignment follows the *capability matrix*, not job titles — the security
  administrator is read-only in this build, and that is asserted rather than
  described;
* an external collaborator has no organizational standing at all;
* re-running the seeder adds nothing, and reset-then-reseed restores the same
  dataset;
* an administrative role grants no access to note *content*, so an org admin
  still cannot read somebody else's private note.

Authorization over HTTP is asserted separately in
``tests/api/test_showcase_organization_api.py``: a use-case check cannot prove
the routes are wired to it.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from notes_service.application.errors import AccessDenied, ResourceNotFound
from notes_service.application.use_cases.authorization_policy import DefaultAuthorizationProvider
from notes_service.application.use_cases.notes import GetNote
from notes_service.application.use_cases.organization import (
    CreateTeam,
    GetOrganization,
    ListOrganizationAuditEvents,
    ListOrganizationMembers,
    ListOrganizationUnits,
    ListTeamMembers,
    ListTeams,
    OrganizationUseCase,
)
from notes_service.application.use_cases.organization_policy import (
    DefaultOrganizationAuthorizationProvider,
)
from notes_service.domain.identity.principal import Principal
from notes_service.domain.identity.value_objects import Email, UserId
from notes_service.domain.notes.value_objects import NoteId
from notes_service.domain.organization.value_objects import (
    MembershipStatus,
    OrganizationId,
    OrganizationRole,
    OrgUnitType,
    TeamId,
    TeamRole,
    capabilities_for,
)
from notes_service.infrastructure.db.models import (
    NoteRow,
    OrganizationAuditRow,
    OrganizationMembershipRow,
    OrganizationRow,
    OrganizationUnitRow,
    TeamMembershipRow,
    TeamRow,
)
from notes_service.infrastructure.db.showcase_content import SHOWCASE_USERS
from notes_service.infrastructure.db.showcase_organization import (
    ORGANIZATION_ID,
    ORGANIZATION_NAME,
    ORGANIZATION_SLUG,
    OWNER_KEY,
    SHOWCASE_MEMBERSHIPS,
    SHOWCASE_TEAM_MEMBERSHIPS,
    SHOWCASE_TEAMS,
    SHOWCASE_UNITS,
    ShowcaseTeam,
    ShowcaseTeamMembership,
    seed_showcase_organization,
)
from notes_service.infrastructure.db.showcase_seed import reset_demo_data, seed_showcase_data
from notes_service.infrastructure.db.uow import SqlAlchemyUnitOfWork
from notes_service.infrastructure.security.clock import SystemClock

_REFERENCE = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

IDS = {spec.key: spec.id for spec in SHOWCASE_USERS}
ORG = OrganizationId.parse(ORGANIZATION_ID)


def principal_for(key: str) -> Principal:
    spec = next(spec for spec in SHOWCASE_USERS if spec.key == key)
    return Principal(
        user_id=UserId(spec.id),
        email=Email(spec.email),
        display_name=spec.display_name,
        provider="demo",
        subject=spec.id,
    )


class Harness:
    """Organization use cases over the test session factory, as the API builds them."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def uow(self) -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(self._session_factory)

    def make(self, cls):  # type: ignore[no-untyped-def]
        """Build a use case, supplying the organization policy only where it exists."""
        kwargs = {
            "uow_factory": self.uow,
            "authorization": DefaultAuthorizationProvider(),
            "clock": SystemClock(),
        }
        if issubclass(cls, OrganizationUseCase):
            kwargs["organization_authorization"] = DefaultOrganizationAuthorizationProvider()
        return cls(**kwargs)


@pytest.fixture
def harness(session_factory: sessionmaker[Session]) -> Harness:
    return Harness(session_factory)


@pytest.fixture
def showcase(session_factory: sessionmaker[Session]) -> None:
    """The showcase users and notes, committed, then the organization on top.

    The commit is required, not incidental: the organization seeder runs the
    real use cases, which open their own sessions, so an uncommitted user would
    be invisible to them on a pooled backend.
    """
    with session_factory() as session:
        seed_showcase_data(session, now=_REFERENCE)
        session.commit()
    seed_showcase_organization(session_factory, now=_REFERENCE)


def _count(session: Session, model: type) -> int:
    return session.execute(select(func.count()).select_from(model)).scalar_one()


class TestOrganization:
    def test_the_documented_organization_is_created(
        self, harness: Harness, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        view = harness.make(GetOrganization).run(principal_for("alex"), organization_id=ORG)
        assert str(view.organization.slug) == ORGANIZATION_SLUG
        assert str(view.organization.name) == ORGANIZATION_NAME
        # Stable id, so a curl example or a screenshot caption can name the tenant.
        assert str(view.organization.id) == ORGANIZATION_ID

    def test_the_owner_is_the_persona_who_builds_it(self, harness: Harness, showcase: None) -> None:
        view = harness.make(GetOrganization).run(principal_for("alex"), organization_id=ORG)
        assert view.membership.role is OrganizationRole.ORG_OWNER
        assert view.membership.user_id == IDS[OWNER_KEY]
        assert view.membership.title == "VP Engineering"
        # The owner holds every capability the matrix defines.
        assert view.capabilities == capabilities_for(OrganizationRole.ORG_OWNER)

    def test_every_persona_but_the_external_collaborator_is_a_member(
        self, harness: Harness, showcase: None
    ) -> None:
        page = harness.make(ListOrganizationMembers).run(
            principal_for("alex"), organization_id=ORG, limit=50, offset=0
        )
        assert page.total == 7
        assert {m.user_id for m in page.items} == {
            IDS[key] for key in ("alex", "sarah", "marcus", "emily", "david", "olivia", "priya")
        }
        assert all(m.status is MembershipStatus.ACTIVE for m in page.items)
        assert all(m.grants_access for m in page.items)

    def test_the_external_collaborator_has_no_organizational_standing(
        self, harness: Harness, showcase: None
    ) -> None:
        """James is a collaborator through note sharing, not a guest member.

        The domain has no external-collaborator role, so the demo must not
        invent one: he is simply not a member, and every organization read
        treats him the way it treats a stranger (404, not 403).
        """
        with pytest.raises(ResourceNotFound):
            harness.make(GetOrganization).run(principal_for("james"), organization_id=ORG)
        page = harness.make(ListOrganizationMembers).run(
            principal_for("alex"), organization_id=ORG, limit=50, offset=0
        )
        assert IDS["james"] not in {m.user_id for m in page.items}

    def test_the_unit_tree_is_the_documented_one(self, harness: Harness, showcase: None) -> None:
        units = harness.make(ListOrganizationUnits).run(principal_for("alex"), organization_id=ORG)
        by_slug = {str(unit.slug): unit for unit in units}
        assert len(by_slug) == len(SHOWCASE_UNITS) == 9
        for spec in SHOWCASE_UNITS:
            unit = by_slug[spec.slug]
            assert str(unit.name) == spec.name
            assert unit.unit_type is spec.unit_type
            assert str(unit.id) == spec.id
            if spec.parent is None:
                assert unit.parent_id is None
            else:
                assert str(unit.parent_id) == str(by_slug[spec.parent].id)

        # A division with two departments under it, so the org chart is a tree
        # and re-parenting has something real to act on.
        engineering = by_slug["engineering"]
        assert engineering.unit_type is OrgUnitType.DIVISION
        children = [u for u in units if str(u.parent_id) == str(engineering.id)]
        assert {str(u.slug) for u in children} == {"platform", "architecture"}

    def test_teams_live_in_their_units(self, harness: Harness, showcase: None) -> None:
        units = {
            str(unit.slug): unit.id
            for unit in harness.make(ListOrganizationUnits).run(
                principal_for("alex"), organization_id=ORG
            )
        }
        teams = harness.make(ListTeams).run(principal_for("alex"), organization_id=ORG)
        by_slug = {str(team.slug): team for team in teams}
        assert len(by_slug) == len(SHOWCASE_TEAMS) == 8
        for spec in SHOWCASE_TEAMS:
            team = by_slug[spec.slug]
            assert str(team.name) == spec.name
            assert str(team.id) == spec.id
            assert str(team.unit_id) == str(units[spec.unit])

    def test_team_rosters_have_a_lead_and_a_member(self, harness: Harness, showcase: None) -> None:
        teams = {
            str(team.slug): team.id
            for team in harness.make(ListTeams).run(principal_for("alex"), organization_id=ORG)
        }
        expected: dict[str, set[tuple[str, TeamRole]]] = {}
        for spec in SHOWCASE_TEAM_MEMBERSHIPS:
            expected.setdefault(spec.team, set()).add((spec.key, spec.role))

        for slug, roster in expected.items():
            members = harness.make(ListTeamMembers).run(
                principal_for("alex"), organization_id=ORG, team_id=teams[slug]
            )
            actual = {(key_for(m.user_id), m.role) for m in members}
            assert actual == roster, slug
            # Every team has exactly one lead, and somebody to lead.
            assert sum(1 for _, role in actual if role.is_lead) == 1
            assert len(actual) >= 2

    def test_several_people_belong_to_more_than_one_team(self, showcase: None) -> None:
        """Multi-team membership is visible in the demo, not only in the schema."""
        counts: dict[str, int] = {}
        for spec in SHOWCASE_TEAM_MEMBERSHIPS:
            counts[spec.key] = counts.get(spec.key, 0) + 1
        multi = {key for key, count in counts.items() if count > 1}
        assert multi == {"sarah", "david", "olivia", "marcus"}

    def test_a_team_slug_may_repeat_in_another_unit(
        self,
        harness: Harness,
        session_factory: sessionmaker[Session],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A team slug is unique per unit, so keying the seed by slug alone would lose one.

        Two teams called ``platform-engineering`` in different units are a legal
        organization; the seeder must create both and put each roster on its own
        team. This is the shape that a slug-keyed seeder silently collapsed.
        """
        twin = ShowcaseTeam(
            id="d0000000-0000-4000-8000-000000000099",
            slug="platform-engineering",
            name="Platform Engineering (Product)",
            unit="product",
        )
        roster = ShowcaseTeamMembership(
            team="platform-engineering", unit="product", key="marcus", role=TeamRole.TEAM_LEAD
        )
        monkeypatch.setattr(
            "notes_service.infrastructure.db.showcase_organization.SHOWCASE_TEAMS",
            (*SHOWCASE_TEAMS, twin),
        )
        monkeypatch.setattr(
            "notes_service.infrastructure.db.showcase_organization.SHOWCASE_TEAM_MEMBERSHIPS",
            (*SHOWCASE_TEAM_MEMBERSHIPS, roster),
        )
        with session_factory() as session:
            seed_showcase_data(session, now=_REFERENCE)
            session.commit()
        seed_showcase_organization(session_factory, now=_REFERENCE)

        teams = harness.make(ListTeams).run(principal_for("alex"), organization_id=ORG)
        by_id = {str(team.id): team for team in teams}
        assert len(teams) == len(SHOWCASE_TEAMS) + 1
        assert str(by_id[twin.id].slug) == twin.slug
        assert str(by_id[twin.id].unit_id) != str(by_id[SHOWCASE_TEAMS[0].id].unit_id)

        roster_ids = {
            str(member.user_id)
            for member in harness.make(ListTeamMembers).run(
                principal_for("alex"), organization_id=ORG, team_id=TeamId.parse(twin.id)
            )
        }
        assert roster_ids == {IDS["marcus"]}

    def test_roles_follow_the_capability_matrix(self, harness: Harness, showcase: None) -> None:
        """Roles are assigned by the matrix, so the UI cannot show a label that lies."""
        page = harness.make(ListOrganizationMembers).run(
            principal_for("alex"), organization_id=ORG, limit=50, offset=0
        )
        roles = {key_for(m.user_id): m.role for m in page.items}
        assert roles == {
            "alex": OrganizationRole.ORG_OWNER,
            "sarah": OrganizationRole.ORG_ADMIN,
            "emily": OrganizationRole.ORG_SECURITY_ADMIN,
            "olivia": OrganizationRole.ORG_AUDITOR,
            "marcus": OrganizationRole.ORG_MEMBER,
            "david": OrganizationRole.ORG_MEMBER,
            "priya": OrganizationRole.ORG_MEMBER,
        }
        # The read-only pair really is read-only in this build; the demo would
        # be lying if the docs claimed otherwise.
        for read_only in ("emily", "olivia"):
            capabilities = capabilities_for(roles[read_only])
            assert "manage_teams" not in {c.value for c in capabilities}
            assert "view_audit" in {c.value for c in capabilities}

    def test_the_reporting_line_has_two_levels(self, harness: Harness, showcase: None) -> None:
        page = harness.make(ListOrganizationMembers).run(
            principal_for("alex"), organization_id=ORG, limit=50, offset=0
        )
        managers = {key_for(m.user_id): m.manager_user_id for m in page.items}
        assert managers["alex"] is None
        assert managers["sarah"] == IDS["alex"]
        assert managers["david"] == IDS["sarah"]

    def test_the_audit_trail_is_produced_by_the_use_cases(
        self, harness: Harness, showcase: None
    ) -> None:
        page = harness.make(ListOrganizationAuditEvents).run(
            principal_for("alex"), organization_id=ORG, limit=100, offset=0
        )
        counts: dict[str, int] = {}
        for event in page.items:
            counts[event.action.value] = counts.get(event.action.value, 0) + 1
        assert counts == {
            "organization.created": 1,
            "unit.created": len(SHOWCASE_UNITS),
            "team.created": len(SHOWCASE_TEAMS),
            "member.invited": len(SHOWCASE_MEMBERSHIPS),
            "team_member.added": len(SHOWCASE_TEAM_MEMBERSHIPS),
        }
        # Every event names the owner as the actor: the trail is a record of the
        # bootstrap, not a set of rows written by nobody.
        assert {str(event.actor_user_id) for event in page.items} == {IDS[OWNER_KEY]}

    def test_the_trail_is_ordered_without_ties(self, harness: Harness, showcase: None) -> None:
        page = harness.make(ListOrganizationAuditEvents).run(
            principal_for("alex"), organization_id=ORG, limit=100, offset=0
        )
        stamps = [event.occurred_at for event in page.items]
        assert len(set(stamps)) == len(stamps)


class TestIdempotency:
    def test_seeding_twice_adds_nothing(
        self, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session:
            before = {
                model.__name__: _count(session, model)
                for model in (
                    OrganizationRow,
                    OrganizationUnitRow,
                    TeamRow,
                    OrganizationMembershipRow,
                    TeamMembershipRow,
                    OrganizationAuditRow,
                )
            }

        again = seed_showcase_organization(session_factory, now=_REFERENCE)

        assert again.organization_created is False
        assert again.audit_events == 0
        with session_factory() as session:
            after = {
                model.__name__: _count(session, model)
                for model in (
                    OrganizationRow,
                    OrganizationUnitRow,
                    TeamRow,
                    OrganizationMembershipRow,
                    TeamMembershipRow,
                    OrganizationAuditRow,
                )
            }
        assert after == before

    def test_a_partial_reseed_reports_what_it_actually_wrote(
        self, harness: Harness, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        """The count is measured, not predicted: a gap gets filled and reported.

        A row that is *missing* is a gap the seeder fills; a predicted count
        would say "0 events" while it re-created the entry and appended one.
        Measuring the trail before and after cannot drift from what happened.
        """
        team_id = TeamId.parse(SHOWCASE_TEAMS[0].id)
        with session_factory() as session:
            session.execute(
                delete(TeamMembershipRow).where(
                    TeamMembershipRow.team_id == uuid.UUID(SHOWCASE_TEAMS[0].id),
                    TeamMembershipRow.user_id == uuid.UUID(IDS["david"]),
                )
            )
            session.commit()

        again = seed_showcase_organization(session_factory, now=_REFERENCE)

        assert again.organization_created is False
        assert again.audit_events == 1
        members = harness.make(ListTeamMembers).run(
            principal_for("alex"), organization_id=ORG, team_id=team_id
        )
        assert {str(member.user_id) for member in members} == {IDS["sarah"], IDS["david"]}

    def test_reset_then_reseed_restores_the_same_organization(
        self, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        """A rebuild must land on the documented dataset, ids included."""
        with session_factory() as session:
            first = _snapshot(session)
            reset_demo_data(session)
            session.commit()

        with session_factory() as session:
            assert _count(session, OrganizationRow) == 0
            seed_showcase_data(session, now=_REFERENCE)
            session.commit()
        seed_showcase_organization(session_factory, now=_REFERENCE)

        with session_factory() as session:
            assert _snapshot(session) == first

    def test_the_organization_cannot_be_seeded_before_its_users(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        with pytest.raises(RuntimeError, match="showcase users are missing"):
            seed_showcase_organization(session_factory, now=_REFERENCE)


class TestAuthorizationBoundaries:
    """The seeded roles must mean what the matrix says, through the use cases."""

    def test_an_admin_can_reshape_the_structure(self, harness: Harness, showcase: None) -> None:
        units = {
            str(unit.slug): unit.id
            for unit in harness.make(ListOrganizationUnits).run(
                principal_for("alex"), organization_id=ORG
            )
        }
        team = harness.make(CreateTeam).run(
            principal_for("sarah"),
            organization_id=ORG,
            unit_id=units["platform"],
            name="Developer Experience",
            slug="developer-experience",
        )
        assert str(team.slug) == "developer-experience"

    def test_a_plain_member_cannot(self, harness: Harness, showcase: None) -> None:
        units = {
            str(unit.slug): unit.id
            for unit in harness.make(ListOrganizationUnits).run(
                principal_for("alex"), organization_id=ORG
            )
        }
        with pytest.raises(AccessDenied):
            harness.make(CreateTeam).run(
                principal_for("marcus"),
                organization_id=ORG,
                unit_id=units["product"],
                name="Shadow Team",
                slug="shadow-team",
            )

    def test_the_security_administrator_is_read_only(
        self, harness: Harness, showcase: None
    ) -> None:
        """Separation of duties is real: the security admin cannot reshape teams."""
        units = {
            str(unit.slug): unit.id
            for unit in harness.make(ListOrganizationUnits).run(
                principal_for("alex"), organization_id=ORG
            )
        }
        with pytest.raises(AccessDenied):
            harness.make(CreateTeam).run(
                principal_for("emily"),
                organization_id=ORG,
                unit_id=units["security"],
                name="Purple Team",
                slug="purple-team",
            )
        # ... but they can read the trail, which is the capability they do hold.
        page = harness.make(ListOrganizationAuditEvents).run(
            principal_for("emily"), organization_id=ORG, limit=10, offset=0
        )
        assert page.total > 0

    def test_a_member_cannot_read_the_audit_trail(self, harness: Harness, showcase: None) -> None:
        with pytest.raises(AccessDenied):
            harness.make(ListOrganizationAuditEvents).run(
                principal_for("marcus"), organization_id=ORG, limit=10, offset=0
            )

    def test_an_administrative_role_grants_no_note_content(
        self, harness: Harness, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        """The invariant that keeps the demo honest.

        Sarah administers the organization; that must not open Alex's private
        note. Content access is decided by the notes policy alone.
        """
        with session_factory() as session:
            note_id = session.execute(
                select(NoteRow.id).where(NoteRow.title == "Quarterly Goals")
            ).scalar_one()

        with pytest.raises(ResourceNotFound):
            harness.make(GetNote).run(principal_for("sarah"), note_id=NoteId(str(note_id)))

        # And the owner still reads it, so the refusal is about the caller.
        note = harness.make(GetNote).run(principal_for("alex"), note_id=NoteId(str(note_id)))
        assert str(note.title) == "Quarterly Goals"


def key_for(user_id: str) -> str:
    """Map a user id back to its showcase persona key, so assertions read."""
    return next(spec.key for spec in SHOWCASE_USERS if spec.id == str(user_id))


def _snapshot(session: Session) -> dict[str, object]:
    """The dataset's identity, in a form two runs must agree on exactly."""
    return {
        "organizations": sorted(
            (str(row.id), str(row.slug), str(row.name))
            for row in session.execute(select(OrganizationRow)).scalars()
        ),
        "units": sorted(
            (str(row.id), str(row.slug), str(row.name), str(row.parent_id))
            for row in session.execute(select(OrganizationUnitRow)).scalars()
        ),
        "teams": sorted(
            (str(row.id), str(row.slug), str(row.name), str(row.unit_id))
            for row in session.execute(select(TeamRow)).scalars()
        ),
        "members": sorted(
            (str(row.organization_id), str(row.user_id), str(row.role), str(row.manager_user_id))
            for row in session.execute(select(OrganizationMembershipRow)).scalars()
        ),
        "team_members": sorted(
            (str(row.team_id), str(row.user_id), str(row.role))
            for row in session.execute(select(TeamMembershipRow)).scalars()
        ),
    }
