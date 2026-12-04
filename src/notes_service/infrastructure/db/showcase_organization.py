"""The showcase organization: one tenant, five units, five teams, six members.

The showcase dataset in :mod:`notes_service.infrastructure.db.showcase_content`
answers "what does a populated workspace look like?". It says nothing about the
*administrative* product: organizations, units, teams, roles and the audit
trail all start empty, so the admin console opens on "no organizations" and the
seven personas have no organizational standing at all.

This module fills that in for the same seven people, and it does so **through
the application use cases** rather than by writing rows:

* every organization, unit, team, membership and team membership is created by
  the same use case the HTTP API calls, so the domain invariants (a team must
  live in a unit of its own organization, an invited manager must already be a
  member, a role may not be granted above the actor's own) are enforced, not
  bypassed;
* every one of those calls writes its own audit event, so the audit tab shows a
  real trail produced by the product. Nothing here fabricates an event, an
  invitation state or a status the domain cannot reach;
* the actor for the whole bootstrap is the organization owner, which is what
  the audit trail will attribute the setup to.

Roles follow the *authorization matrix* in
:mod:`notes_service.domain.organization.value_objects`, not job titles. In this
build ``ORG_SECURITY_ADMIN`` and ``ORG_AUDITOR`` are both read-only over
structure and membership (they hold ``view_organization`` and ``view_audit``
only), so the security administrator persona cannot reshape teams. That is the
product's real separation of duties and the demo shows it rather than papering
over it.

James Wilson is deliberately **not** an organization member. The product models
an external collaborator through note sharing, not through a guest membership
role: there is no such role in the domain. He keeps his shared notes and has no
organizational standing, which is exactly the boundary worth demonstrating.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from notes_service.application.ports.organization_audit import AuditQuery
from notes_service.application.use_cases.authorization_policy import DefaultAuthorizationProvider
from notes_service.application.use_cases.organization import (
    AddTeamMember,
    CreateOrganization,
    CreateOrganizationUnit,
    CreateTeam,
    InviteOrganizationMember,
)
from notes_service.application.use_cases.organization_policy import (
    DefaultOrganizationAuthorizationProvider,
)
from notes_service.domain.identity.principal import Principal
from notes_service.domain.identity.value_objects import Email, UserId
from notes_service.domain.organization.value_objects import (
    OrganizationId,
    OrganizationRole,
    OrganizationUnitId,
    OrgUnitType,
    Slug,
    TeamId,
    TeamRole,
)
from notes_service.infrastructure.db.showcase_content import SHOWCASE_USERS
from notes_service.infrastructure.db.uow import SqlAlchemyUnitOfWork

#: Stable ids, in the same documented spirit as the persona ids: a curl example
#: or a screenshot caption can name the tenant without a lookup, and a reset
#: followed by a reseed produces the same ids rather than fresh random ones.
ORGANIZATION_ID = "b0000000-0000-4000-8000-000000000001"
ORGANIZATION_SLUG = "bluestaq-technologies"
ORGANIZATION_NAME = "Bluestaq Technologies"

#: The persona who owns the organization and performs the whole bootstrap.
OWNER_KEY = "alex"
OWNER_TITLE = "VP Engineering"


@dataclass(frozen=True, slots=True)
class ShowcaseUnit:
    """One unit of the organization tree.

    ``parent`` names another unit *by slug*, so the table reads top-down and the
    seeder can create parents before children without repeating ids.
    """

    id: str
    slug: str
    name: str
    unit_type: OrgUnitType
    parent: str | None = None


@dataclass(frozen=True, slots=True)
class ShowcaseTeam:
    id: str
    slug: str
    name: str
    unit: str


@dataclass(frozen=True, slots=True)
class ShowcaseMembership:
    """One organization membership, keyed by showcase persona."""

    key: str
    role: OrganizationRole
    title: str
    manager: str | None = None


@dataclass(frozen=True, slots=True)
class ShowcaseTeamMembership:
    """One team roster entry.

    ``team`` names a team *inside* ``unit``: a team slug is unique per unit, not
    per organization, so the unit is part of the key rather than an assumption.
    """

    team: str
    unit: str
    key: str
    role: TeamRole


# Parent-first: a unit is created after its parent, and the seeder relies on
# this order rather than sorting a graph.
SHOWCASE_UNITS: tuple[ShowcaseUnit, ...] = (
    ShowcaseUnit(
        id="c0000000-0000-4000-8000-000000000001",
        slug="engineering",
        name="Engineering",
        unit_type=OrgUnitType.DIVISION,
    ),
    ShowcaseUnit(
        id="c0000000-0000-4000-8000-000000000002",
        slug="platform",
        name="Platform",
        unit_type=OrgUnitType.DEPARTMENT,
        parent="engineering",
    ),
    ShowcaseUnit(
        id="c0000000-0000-4000-8000-000000000003",
        slug="architecture",
        name="Architecture",
        unit_type=OrgUnitType.DEPARTMENT,
        parent="engineering",
    ),
    ShowcaseUnit(
        id="c0000000-0000-4000-8000-000000000004",
        slug="product",
        name="Product",
        unit_type=OrgUnitType.DEPARTMENT,
    ),
    ShowcaseUnit(
        id="c0000000-0000-4000-8000-000000000005",
        slug="security",
        name="Security & Compliance",
        unit_type=OrgUnitType.DEPARTMENT,
    ),
    ShowcaseUnit(
        id="c0000000-0000-4000-8000-000000000006",
        slug="executive",
        name="Executive",
        unit_type=OrgUnitType.DEPARTMENT,
    ),
    # A squadron is represented as a branch unit, not a second authorization
    # taxonomy: unit type is descriptive, and the team below it uses the same
    # team model as every other team.
    ShowcaseUnit(
        id="c0000000-0000-4000-8000-000000000007",
        slug="squadron",
        name="71st Space Operations Squadron",
        unit_type=OrgUnitType.BRANCH,
    ),
    ShowcaseUnit(
        id="c0000000-0000-4000-8000-000000000008",
        slug="design",
        name="Design",
        unit_type=OrgUnitType.DEPARTMENT,
    ),
    ShowcaseUnit(
        id="c0000000-0000-4000-8000-000000000009",
        slug="operations",
        name="Operations",
        unit_type=OrgUnitType.DEPARTMENT,
    ),
)

SHOWCASE_TEAMS: tuple[ShowcaseTeam, ...] = (
    ShowcaseTeam(
        id="d0000000-0000-4000-8000-000000000001",
        slug="platform-engineering",
        name="Platform Engineering",
        unit="platform",
    ),
    ShowcaseTeam(
        id="d0000000-0000-4000-8000-000000000002",
        slug="architecture-infrastructure",
        name="Architecture & Infrastructure",
        unit="architecture",
    ),
    ShowcaseTeam(
        id="d0000000-0000-4000-8000-000000000003",
        slug="product-management",
        name="Product Management",
        unit="product",
    ),
    ShowcaseTeam(
        id="d0000000-0000-4000-8000-000000000004",
        slug="security-compliance",
        name="Security & Compliance",
        unit="security",
    ),
    ShowcaseTeam(
        id="d0000000-0000-4000-8000-000000000005",
        slug="executive-leadership",
        name="Executive Leadership",
        unit="executive",
    ),
    ShowcaseTeam(
        id="d0000000-0000-4000-8000-000000000006",
        slug="squadron-operations",
        name="Squadron Operations",
        unit="squadron",
    ),
    ShowcaseTeam(
        id="d0000000-0000-4000-8000-000000000007",
        slug="design",
        name="Design & Research",
        unit="design",
    ),
    ShowcaseTeam(
        id="d0000000-0000-4000-8000-000000000008",
        slug="operations",
        name="Operations",
        unit="operations",
    ),
)

#: The owner is created *by* :class:`CreateOrganization`, so the owner is not
#: listed here; everyone else is invited afterwards, managers included.
SHOWCASE_MEMBERSHIPS: tuple[ShowcaseMembership, ...] = (
    ShowcaseMembership(
        key="sarah", role=OrganizationRole.ORG_ADMIN, title="Principal Engineer", manager="alex"
    ),
    ShowcaseMembership(
        key="emily",
        role=OrganizationRole.ORG_SECURITY_ADMIN,
        title="Security Engineer",
        manager="alex",
    ),
    ShowcaseMembership(
        key="olivia",
        role=OrganizationRole.ORG_AUDITOR,
        title="Engineering Manager",
        manager="alex",
    ),
    ShowcaseMembership(
        key="marcus", role=OrganizationRole.ORG_MEMBER, title="Product Manager", manager="alex"
    ),
    # David reports to Sarah, so the reporting line has a second level and the
    # org chart is not a single star.
    ShowcaseMembership(
        key="david", role=OrganizationRole.ORG_MEMBER, title="Senior Engineer", manager="sarah"
    ),
    ShowcaseMembership(
        key="priya",
        role=OrganizationRole.ORG_MEMBER,
        title="Operations Lead",
        manager="alex",
    ),
)

#: Sarah, David and Olivia each sit on two teams, so "member of several teams"
#: is visible in the demo rather than only supported by the schema.
SHOWCASE_TEAM_MEMBERSHIPS: tuple[ShowcaseTeamMembership, ...] = (
    ShowcaseTeamMembership(
        team="executive-leadership", unit="executive", key="alex", role=TeamRole.TEAM_LEAD
    ),
    ShowcaseTeamMembership(
        team="executive-leadership", unit="executive", key="olivia", role=TeamRole.TEAM_MEMBER
    ),
    ShowcaseTeamMembership(
        team="platform-engineering", unit="platform", key="sarah", role=TeamRole.TEAM_LEAD
    ),
    ShowcaseTeamMembership(
        team="platform-engineering", unit="platform", key="david", role=TeamRole.TEAM_MEMBER
    ),
    ShowcaseTeamMembership(
        team="architecture-infrastructure",
        unit="architecture",
        key="david",
        role=TeamRole.TEAM_LEAD,
    ),
    ShowcaseTeamMembership(
        team="architecture-infrastructure",
        unit="architecture",
        key="sarah",
        role=TeamRole.TEAM_MEMBER,
    ),
    ShowcaseTeamMembership(
        team="product-management", unit="product", key="marcus", role=TeamRole.TEAM_LEAD
    ),
    ShowcaseTeamMembership(
        team="product-management", unit="product", key="olivia", role=TeamRole.TEAM_MEMBER
    ),
    ShowcaseTeamMembership(
        team="security-compliance", unit="security", key="emily", role=TeamRole.TEAM_LEAD
    ),
    ShowcaseTeamMembership(
        team="security-compliance", unit="security", key="sarah", role=TeamRole.TEAM_MEMBER
    ),
    ShowcaseTeamMembership(
        team="squadron-operations", unit="squadron", key="sarah", role=TeamRole.TEAM_LEAD
    ),
    ShowcaseTeamMembership(
        team="squadron-operations", unit="squadron", key="david", role=TeamRole.TEAM_MEMBER
    ),
    ShowcaseTeamMembership(
        team="operations", unit="operations", key="priya", role=TeamRole.TEAM_LEAD
    ),
    ShowcaseTeamMembership(
        team="operations", unit="operations", key="david", role=TeamRole.TEAM_MEMBER
    ),
    ShowcaseTeamMembership(team="design", unit="design", key="olivia", role=TeamRole.TEAM_LEAD),
    ShowcaseTeamMembership(team="design", unit="design", key="marcus", role=TeamRole.TEAM_MEMBER),
)


@dataclass(frozen=True, slots=True)
class SeededOrganization:
    """What the seeder created, and what it found already there."""

    organization_id: OrganizationId
    organization_created: bool
    units: int
    teams: int
    members: int
    team_memberships: int
    #: Events this run actually appended, measured by counting the trail before
    #: and after rather than predicted from the dataset. A predicted count is
    #: wrong for a partial seed — an organization that already exists but is
    #: missing a team — which is exactly when an operator reads the number.
    audit_events: int


class _SteppingClock:
    """A clock that advances one second per read.

    Only audit timestamps come from the clock (entity timestamps are stamped by
    the domain), so this keeps the trail strictly ordered with no ties, and
    keeps it deterministic for a given reference time. The trail is *not*
    backdated: the seed really did run now, and claiming a multi-week history
    would be fabrication the audit tab would then present as fact.
    """

    def __init__(self, start: datetime) -> None:
        self._next = start

    def now(self) -> datetime:
        current = self._next
        self._next = current + timedelta(seconds=1)
        return current


class _Harness:
    """Builds the organization use cases over one session factory.

    Mirrors the composition root: the same two authorization providers the API
    uses, so the seed cannot pass a check the product would fail.
    """

    def __init__(self, session_factory: sessionmaker[Session], clock: _SteppingClock) -> None:
        self._session_factory = session_factory
        self._clock = clock

    def uow(self) -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(self._session_factory)

    def make(self, cls: type[Any]) -> Any:
        return cls(
            uow_factory=self.uow,
            authorization=DefaultAuthorizationProvider(),
            organization_authorization=DefaultOrganizationAuthorizationProvider(),
            clock=self._clock,
        )


def seed_showcase_organization(
    session_factory: sessionmaker[Session], *, now: datetime | None = None
) -> SeededOrganization:
    """Create the showcase organization if it is missing; return what exists.

    Idempotent by natural key: the organization by slug, a unit or team by its
    slug inside its parent, a membership by (organization, user), a team
    membership by (team, user). Nothing is updated if it already exists, so a
    demo operator's hand-made changes survive a reseed.

    The users must already be seeded: a membership names a user id and the use
    case refuses an unknown one, which is the same rule the API applies.
    """
    reference = now or datetime.now(UTC)
    if reference.tzinfo is None:
        # ``--now`` accepts whatever ISO-8601 the operator types; a naive value
        # must not reach a timezone-aware column. Mirrors ``build_showcase_dataset``.
        reference = reference.replace(tzinfo=UTC)

    harness = _Harness(session_factory, _SteppingClock(reference))
    principals = _load_principals(harness)
    owner = principals[OWNER_KEY]

    with harness.uow() as uow:
        existing = uow.organizations.get_by_slug(Slug(ORGANIZATION_SLUG))
    created = existing is None
    if existing is None:
        view = harness.make(CreateOrganization).run(
            owner,
            name=ORGANIZATION_NAME,
            slug=ORGANIZATION_SLUG,
            title=OWNER_TITLE,
            organization_id=OrganizationId.parse(ORGANIZATION_ID),
        )
        organization_id = view.organization.id
    else:
        organization_id = existing.id

    # A brand-new organization already appended its own ``organization.created``,
    # so it starts from zero rather than from the trail it just began.
    baseline = 0 if created else _audit_event_count(harness, organization_id)
    units = _seed_units(harness, owner, organization_id)
    teams = _seed_teams(harness, owner, organization_id, units)
    members = _seed_memberships(harness, owner, organization_id, principals)
    team_memberships = _seed_team_memberships(harness, owner, organization_id, teams, principals)
    written = _audit_event_count(harness, organization_id) - baseline

    return SeededOrganization(
        organization_id=organization_id,
        organization_created=created,
        units=len(units),
        teams=len(teams),
        members=members,
        team_memberships=team_memberships,
        audit_events=written,
    )


def _audit_event_count(harness: _Harness, organization_id: OrganizationId) -> int:
    """The size of the organization's trail, counted rather than paged."""
    with harness.uow() as uow:
        return uow.organization_audit.count(organization_id, query=AuditQuery())


def _load_principals(harness: _Harness) -> dict[str, Principal]:
    """Build a principal for every showcase persona, from the seeded user rows."""
    principals: dict[str, Principal] = {}
    with harness.uow() as uow:
        for spec in SHOWCASE_USERS:
            user = uow.users.get(UserId(spec.id))
            if user is None:
                raise RuntimeError(
                    "showcase users are missing: seed the showcase dataset before its organization"
                )
            principals[spec.key] = Principal(
                user_id=UserId(spec.id),
                email=Email(str(user.email)),
                display_name=user.display_name,
                provider="demo",
                subject=spec.id,
            )
    return principals


def _seed_units(
    harness: _Harness,
    owner: Principal,
    organization_id: OrganizationId,
) -> dict[str, OrganizationUnitId]:
    """Create the missing units, parent-first, and return slug -> id."""
    with harness.uow() as uow:
        by_slug = {
            str(unit.slug): unit.id
            for unit in uow.organization_units.list_for_organization(organization_id)
        }
    for spec in SHOWCASE_UNITS:
        if spec.slug in by_slug:
            continue
        unit = harness.make(CreateOrganizationUnit).run(
            owner,
            organization_id=organization_id,
            name=spec.name,
            slug=spec.slug,
            unit_type=spec.unit_type,
            parent_id=by_slug[spec.parent] if spec.parent else None,
            unit_id=OrganizationUnitId.parse(spec.id),
        )
        by_slug[spec.slug] = unit.id
    return by_slug


def _seed_teams(
    harness: _Harness,
    owner: Principal,
    organization_id: OrganizationId,
    units: dict[str, OrganizationUnitId],
) -> dict[tuple[str, str], TeamId]:
    """Create the missing teams and return (unit slug, team slug) -> id.

    A team slug is unique per *unit*, not per organization, so the unit is part
    of the key: keying by slug alone would skip a team whose slug a different
    unit already used, and would then add its roster to the wrong team.
    """
    with harness.uow() as uow:
        by_key = {
            (str(team.unit_id), str(team.slug)): team.id
            for team in uow.teams.list_for_organization(organization_id)
        }
    by_unit_slug = {str(unit_id): slug for slug, unit_id in units.items()}
    for spec in SHOWCASE_TEAMS:
        unit_id = units[spec.unit]
        key = (str(unit_id), spec.slug)
        if key in by_key:
            continue
        team = harness.make(CreateTeam).run(
            owner,
            organization_id=organization_id,
            unit_id=unit_id,
            name=spec.name,
            slug=spec.slug,
            team_id=TeamId.parse(spec.id),
        )
        by_key[key] = team.id
    # A team in a unit the demo did not create belongs to whoever made it, so it
    # is left out of the map rather than keyed under a slug that is not ours.
    return {
        (by_unit_slug[unit_id], slug): team_id
        for (unit_id, slug), team_id in by_key.items()
        if unit_id in by_unit_slug
    }


def _seed_memberships(
    harness: _Harness,
    owner: Principal,
    organization_id: OrganizationId,
    principals: dict[str, Principal],
) -> int:
    """Invite the missing members and return the organization's member count."""
    for spec in SHOWCASE_MEMBERSHIPS:
        user_id = principals[spec.key].user_id
        with harness.uow() as uow:
            existing = uow.organization_memberships.get_for_user(organization_id, user_id)
        if existing is not None:
            continue
        harness.make(InviteOrganizationMember).run(
            owner,
            organization_id=organization_id,
            user_id=user_id,
            role=spec.role,
            manager_user_id=principals[spec.manager].user_id if spec.manager else None,
            title=spec.title,
        )
    with harness.uow() as uow:
        return uow.organization_memberships.count_for_organization(organization_id)


def _seed_team_memberships(
    harness: _Harness,
    owner: Principal,
    organization_id: OrganizationId,
    teams: dict[tuple[str, str], TeamId],
    principals: dict[str, Principal],
) -> int:
    """Add the missing team memberships and return the total for this org."""
    for spec in SHOWCASE_TEAM_MEMBERSHIPS:
        team_id = teams[(spec.unit, spec.team)]
        user_id = principals[spec.key].user_id
        with harness.uow() as uow:
            existing = uow.team_memberships.get_for_user(team_id, user_id)
        if existing is not None:
            continue
        harness.make(AddTeamMember).run(
            owner,
            organization_id=organization_id,
            team_id=team_id,
            user_id=user_id,
            role=spec.role,
        )
    return len(SHOWCASE_TEAM_MEMBERSHIPS)


__all__ = [
    "ORGANIZATION_ID",
    "ORGANIZATION_NAME",
    "ORGANIZATION_SLUG",
    "OWNER_KEY",
    "SHOWCASE_MEMBERSHIPS",
    "SHOWCASE_TEAMS",
    "SHOWCASE_TEAM_MEMBERSHIPS",
    "SHOWCASE_UNITS",
    "SeededOrganization",
    "ShowcaseMembership",
    "ShowcaseTeam",
    "ShowcaseTeamMembership",
    "ShowcaseUnit",
    "seed_showcase_organization",
]
