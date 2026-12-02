"""Organization administration use cases.

Every use case here follows the same shape:

1. resolve the caller's membership in the target organization;
2. ask the :class:`OrganizationAuthorizationProvider` for an explicit decision on
   the capability the operation needs;
3. perform the domain operation; 4. commit through the unit of work.

Two conventions are load-bearing and easy to get wrong:

* **404 vs 403.** A caller with *no* membership gets ``ResourceNotFound`` so the
  API cannot be used to enumerate other tenants' organizations. A caller who is
  a member but lacks the capability gets ``AccessDenied`` (403), because
  revealing "you are not allowed" to a known member leaks nothing.
* **The last administrator cannot be removed.** Demoting or deprovisioning the
  final active admin would strand the organization with nobody able to manage
  it, so that is rejected as an ``InvalidInput``.
"""

from __future__ import annotations

from dataclasses import dataclass

from notes_service.application.errors import AccessDenied, InvalidInput, ResourceNotFound
from notes_service.application.ports.organization_audit import AuditQuery
from notes_service.application.ports.organization_authorization import (
    OrganizationAuthorizationProvider,
)
from notes_service.application.ports.repositories import UnitOfWork
from notes_service.application.use_cases.base import UseCase
from notes_service.application.use_cases.tenant_access import actionable_organization_ids
from notes_service.domain.identity.principal import Principal
from notes_service.domain.identity.value_objects import UserId
from notes_service.domain.organization.audit import AuditAction, OrganizationAuditEvent
from notes_service.domain.organization.entities import (
    Organization,
    OrganizationMembership,
    OrganizationUnit,
    Team,
    TeamMembership,
)
from notes_service.domain.organization.value_objects import (
    MembershipStatus,
    OrganizationId,
    OrganizationMembershipId,
    OrganizationRole,
    OrganizationStatus,
    OrganizationUnitId,
    OrgPermission,
    OrgUnitType,
    Slug,
    TeamId,
    TeamRole,
    capabilities_for,
)

# Policy denials that mean the caller has no standing in this tenant at all.
# These are surfaced as 404 rather than 403 so that a caller cannot distinguish
# "you are not a member" from "this organization does not exist" (ADR-008).
_NO_STANDING_DENIALS = frozenset(
    {
        "organization_not_operational",
        "not_a_member",
        "membership_suspended",
        "membership_deprovisioned",
        "membership_wrong_organization",
    }
)


class OrganizationUseCase(UseCase):
    """Base class adding organization authorization helpers.

    Accepts the organization authorization provider in addition to the shared
    dependencies, so the two policies stay independent and separately
    replaceable.
    """

    def __init__(
        self,
        *,
        organization_authorization: OrganizationAuthorizationProvider,
        **kwargs: object,
    ) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self._org_authorization = organization_authorization

    def _require_permission(
        self,
        *,
        organization: Organization,
        membership: OrganizationMembership | None,
        permission: OrgPermission,
    ) -> OrganizationMembership:
        """Return the membership when allowed; raise 404/403 otherwise.

        ``membership is None`` means the caller is not a member at all, which
        must be indistinguishable from "organization does not exist".
        """
        if membership is None:
            raise ResourceNotFound("organization not found")
        decision = self._org_authorization.decide(
            organization=organization, membership=membership, permission=permission
        )
        if not decision.allowed:
            # Denials that mean "you have no standing here at all" are reported
            # as 404 so a caller cannot probe for the existence of a tenant they
            # cannot see. Only a caller with real standing who merely lacks this
            # capability gets a 403 (ADR-008).
            if decision.reason in _NO_STANDING_DENIALS:
                raise ResourceNotFound("organization not found")
            raise AccessDenied("not permitted to perform this organization action")
        return membership

    def _load_organization(
        self, uow: UnitOfWork, *, organization_id: OrganizationId, principal: Principal
    ) -> tuple[Organization, OrganizationMembership | None]:
        """Load the organization and the caller's membership, or 404.

        The membership lookup is scoped by organization id, so a membership in a
        different organization can never be returned here.
        """
        organization = uow.organizations.get(organization_id)
        if organization is None:
            raise ResourceNotFound("organization not found")
        membership = uow.organization_memberships.get_for_user(organization_id, principal.user_id)
        return organization, membership

    @staticmethod
    def _assert_not_last_admin(
        uow: UnitOfWork, organization_id: OrganizationId, target: OrganizationMembership
    ) -> None:
        """Refuse an operation that would leave the organization with no admin.

        Any path that removes administrative authority (demote, suspend,
        deprovision) must funnel through this, otherwise an organization can be
        stranded with no one able to administer it.
        """
        if (
            target.role.is_administrative
            and target.grants_access
            and uow.organization_memberships.count_active_admins(organization_id) <= 1
        ):
            raise InvalidInput("cannot remove the last administrator of the organization")

    def _record(
        self,
        uow: UnitOfWork,
        *,
        organization_id: OrganizationId,
        principal: Principal,
        action: AuditAction,
        resource_type: str,
        resource_id: object,
        correlation_id: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> None:
        """Append an audit event inside the mutation's own transaction.

        Called *before* ``commit`` at every admin mutation, so the event and the
        change it describes share one transaction: neither can land without the
        other. ``occurred_at`` comes from the injected clock rather than
        ``datetime.now`` so a test can pin it, matching how the rest of the use
        cases treat time.
        """
        uow.organization_audit.add(
            OrganizationAuditEvent.create(
                organization_id=organization_id,
                actor_user_id=principal.user_id,
                action=action,
                resource_type=resource_type,
                resource_id=str(resource_id),
                occurred_at=self._clock.now(),
                correlation_id=correlation_id,
                metadata=metadata,
            )
        )


# -- read models -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OrganizationView:
    """Read model returned to the API for one organization."""

    organization: Organization
    membership: OrganizationMembership
    capabilities: frozenset[OrgPermission]


# -- organization lifecycle ------------------------------------------------


class CreateOrganization(OrganizationUseCase):
    """Create a new organization and make the caller its owner.

    Bootstrapping is the one operation that does not require an existing
    membership — the creator's owner membership is created in the same
    transaction, so no organization can exist without an owner.
    """

    def run(
        self,
        principal: Principal,
        *,
        name: str,
        slug: str,
        title: str | None = None,
        correlation_id: str | None = None,
        organization_id: OrganizationId | None = None,
    ) -> OrganizationView:
        with self._uow_factory() as uow:
            parsed_slug = Slug(slug)
            if uow.organizations.slug_exists(parsed_slug):
                raise InvalidInput("organization slug is already taken")
            organization = Organization.create(
                slug=parsed_slug, name=name, organization_id=organization_id
            )
            uow.organizations.add(organization)
            membership = OrganizationMembership.grant(
                organization_id=organization.id,
                user_id=str(principal.user_id),
                role=OrganizationRole.ORG_OWNER,
                title=title,
            )
            uow.organization_memberships.add(membership)
            # The creator is the actor of their own bootstrap; there is no prior
            # membership to resolve, so the event is written directly here.
            self._record(
                uow,
                organization_id=organization.id,
                principal=principal,
                action=AuditAction.ORGANIZATION_CREATED,
                resource_type="organization",
                resource_id=organization.id,
                correlation_id=correlation_id,
                metadata={"slug": str(organization.slug)},
            )
            uow.commit()
            return OrganizationView(
                organization=organization,
                membership=membership,
                capabilities=frozenset(OrgPermission),
            )


class ListMyOrganizations(OrganizationUseCase):
    """List the organizations the caller can currently act in.

    Filters through :func:`actionable_organization_ids` rather than membership
    rows alone, so a suspended or archived tenant is omitted here exactly as
    ``GetOrganization`` refuses it. Listing it would advertise capabilities that
    every other call then denies.
    """

    def run(self, principal: Principal) -> list[OrganizationView]:
        with self._uow_factory() as uow:
            actionable = actionable_organization_ids(uow, user_id=principal.user_id)
            if not actionable:
                return []
            organizations = uow.organizations.list_for_user(principal.user_id)
            views: list[OrganizationView] = []
            for organization in organizations:
                if organization.id not in actionable:
                    continue
                membership = uow.organization_memberships.get_for_user(
                    organization.id, principal.user_id
                )
                if membership is None:
                    continue
                views.append(
                    OrganizationView(
                        organization=organization,
                        membership=membership,
                        capabilities=capabilities_for(membership.role),
                    )
                )
            return views


class GetOrganization(OrganizationUseCase):
    """Fetch one organization the caller belongs to."""

    def run(self, principal: Principal, *, organization_id: OrganizationId) -> OrganizationView:
        with self._uow_factory() as uow:
            organization, membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            member = self._require_permission(
                organization=organization,
                membership=membership,
                permission=OrgPermission.VIEW_ORGANIZATION,
            )
            return OrganizationView(
                organization=organization,
                membership=member,
                capabilities=capabilities_for(member.role),
            )


class UpdateOrganization(OrganizationUseCase):
    """Rename an organization (and optionally change its status)."""

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        name: str | None = None,
        status: str | None = None,
        expected_version: int | None = None,
        correlation_id: str | None = None,
    ) -> OrganizationView:
        with self._uow_factory() as uow:
            organization, membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            member = self._require_permission(
                organization=organization,
                membership=membership,
                permission=OrgPermission.MANAGE_ORGANIZATION,
            )
            changes: dict[str, str] = {}
            if name is not None:
                changes["name"] = name
                organization.rename(name=name)
            if status is not None:
                changes["status"] = status
                organization.change_status(status=OrganizationStatus(status))
            uow.organizations.save(organization, expected_version=expected_version)
            self._record(
                uow,
                organization_id=organization.id,
                principal=principal,
                action=AuditAction.ORGANIZATION_UPDATED,
                resource_type="organization",
                resource_id=organization.id,
                correlation_id=correlation_id,
                metadata=changes,
            )
            uow.commit()
            return OrganizationView(
                organization=organization,
                membership=member,
                capabilities=capabilities_for(member.role),
            )


# -- units -----------------------------------------------------------------


class CreateOrganizationUnit(OrganizationUseCase):
    """Create a unit (division/department/branch/program) in an organization."""

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        name: str,
        slug: str,
        unit_type: OrgUnitType = OrgUnitType.DEPARTMENT,
        parent_id: OrganizationUnitId | None = None,
        correlation_id: str | None = None,
        unit_id: OrganizationUnitId | None = None,
    ) -> OrganizationUnit:
        with self._uow_factory() as uow:
            organization, membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            self._require_permission(
                organization=organization,
                membership=membership,
                permission=OrgPermission.MANAGE_UNITS,
            )
            if parent_id is not None:
                parent = uow.organization_units.get(parent_id)
                # A parent from another organization must not be attachable.
                if parent is None or str(parent.organization_id) != str(organization.id):
                    raise InvalidInput("parent unit does not exist in this organization")
                parent_path = uow.organization_units.ancestor_path(parent_id)
                parent_path.append(parent_id)
            else:
                parent_path = []
            unit = OrganizationUnit.create(
                organization_id=organization.id,
                name=name,
                slug=slug,
                unit_type=unit_type,
                parent_id=parent_id,
                unit_id=unit_id,
            )
            unit.assert_can_attach_to(
                parent_id=parent_id, parent_path=parent_path[:-1] if parent_id else []
            )
            if uow.organization_units.slug_exists(organization.id, unit.slug):
                raise InvalidInput("a unit with this slug already exists in the organization")
            uow.organization_units.add(unit)
            self._record(
                uow,
                organization_id=organization.id,
                principal=principal,
                action=AuditAction.UNIT_CREATED,
                resource_type="unit",
                resource_id=unit.id,
                correlation_id=correlation_id,
                metadata={"slug": str(unit.slug), "unit_type": unit.unit_type.value},
            )
            uow.commit()
            return unit


class ListOrganizationUnits(OrganizationUseCase):
    """List the units of an organization the caller belongs to."""

    def run(
        self, principal: Principal, *, organization_id: OrganizationId
    ) -> list[OrganizationUnit]:
        with self._uow_factory() as uow:
            organization, membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            self._require_permission(
                organization=organization,
                membership=membership,
                permission=OrgPermission.VIEW_ORGANIZATION,
            )
            return uow.organization_units.list_for_organization(organization.id)


class MoveOrganizationUnit(OrganizationUseCase):
    """Re-parent a unit, rejecting cycles and depth violations."""

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        unit_id: OrganizationUnitId,
        parent_id: OrganizationUnitId | None,
        correlation_id: str | None = None,
    ) -> OrganizationUnit:
        with self._uow_factory() as uow:
            organization, membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            self._require_permission(
                organization=organization,
                membership=membership,
                permission=OrgPermission.MANAGE_UNITS,
            )
            unit = uow.organization_units.get(unit_id)
            if unit is None or str(unit.organization_id) != str(organization.id):
                raise ResourceNotFound("unit not found")
            parent_path: list[OrganizationUnitId] = []
            if parent_id is not None:
                parent = uow.organization_units.get(parent_id)
                if parent is None or str(parent.organization_id) != str(organization.id):
                    raise InvalidInput("parent unit does not exist in this organization")
                parent_path = uow.organization_units.ancestor_path(parent_id)
                parent_path.append(parent_id)
            unit.move_to(parent_id=parent_id, parent_path=parent_path)
            uow.organization_units.save(unit)
            self._record(
                uow,
                organization_id=organization.id,
                principal=principal,
                action=AuditAction.UNIT_MOVED,
                resource_type="unit",
                resource_id=unit.id,
                correlation_id=correlation_id,
                metadata={"parent_id": str(parent_id) if parent_id else ""},
            )
            uow.commit()
            return unit


class RenameOrganizationUnit(OrganizationUseCase):
    """Change a unit's display name.

    The slug is deliberately untouched: it is the stable handle other records and
    links resolve through, so renaming a department must not silently repoint
    them. Two units may therefore share a name, which is a display concern, while
    slugs stay unique -- the same split the organization itself already has.
    """

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        unit_id: OrganizationUnitId,
        name: str,
        correlation_id: str | None = None,
    ) -> OrganizationUnit:
        with self._uow_factory() as uow:
            organization, membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            self._require_permission(
                organization=organization,
                membership=membership,
                permission=OrgPermission.MANAGE_UNITS,
            )
            unit = uow.organization_units.get(unit_id)
            if unit is None or str(unit.organization_id) != str(organization.id):
                raise ResourceNotFound("unit not found")
            previous = str(unit.name)
            unit.rename(name=name)
            uow.organization_units.save(unit)
            self._record(
                uow,
                organization_id=organization.id,
                principal=principal,
                action=AuditAction.UNIT_RENAMED,
                resource_type="unit",
                resource_id=unit.id,
                correlation_id=correlation_id,
                metadata={
                    "slug": str(unit.slug),
                    "previous_name": previous,
                    "name": str(unit.name),
                },
            )
            uow.commit()
            return unit


# -- teams -----------------------------------------------------------------


class CreateTeam(OrganizationUseCase):
    """Create a team inside a unit of an organization."""

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        unit_id: OrganizationUnitId,
        name: str,
        slug: str,
        parent_team_id: TeamId | None = None,
        correlation_id: str | None = None,
        team_id: TeamId | None = None,
    ) -> Team:
        with self._uow_factory() as uow:
            organization, membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            self._require_permission(
                organization=organization,
                membership=membership,
                permission=OrgPermission.MANAGE_TEAMS,
            )
            unit = uow.organization_units.get(unit_id)
            if unit is None or str(unit.organization_id) != str(organization.id):
                raise InvalidInput("unit does not exist in this organization")
            team = Team.create(
                organization_id=organization.id,
                unit_id=unit.id,
                name=name,
                slug=slug,
                parent_team_id=parent_team_id,
                team_id=team_id,
            )
            if uow.teams.slug_exists(unit.id, team.slug):
                raise InvalidInput("a team with this slug already exists in the unit")
            if parent_team_id is not None:
                parent_team = uow.teams.get(parent_team_id)
                if parent_team is None or str(parent_team.organization_id) != str(organization.id):
                    raise InvalidInput("parent team does not exist in this organization")
                path = uow.teams.ancestor_path(parent_team_id)
                path.append(parent_team_id)
                team.set_parent(parent_team_id=parent_team_id, parent_path=path[:-1])
            uow.teams.add(team)
            self._record(
                uow,
                organization_id=organization.id,
                principal=principal,
                action=AuditAction.TEAM_CREATED,
                resource_type="team",
                resource_id=team.id,
                correlation_id=correlation_id,
                metadata={"slug": str(team.slug), "unit_id": str(unit.id)},
            )
            uow.commit()
            return team


class ListTeams(OrganizationUseCase):
    """List teams in an organization, optionally restricted to one unit."""

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        unit_id: OrganizationUnitId | None = None,
    ) -> list[Team]:
        with self._uow_factory() as uow:
            organization, membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            self._require_permission(
                organization=organization,
                membership=membership,
                permission=OrgPermission.VIEW_ORGANIZATION,
            )
            if unit_id is not None:
                return uow.teams.list_for_unit(unit_id)
            return uow.teams.list_for_organization(organization.id)


class RenameTeam(OrganizationUseCase):
    """Change a team's display name; the slug stays as the stable handle."""

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        team_id: TeamId,
        name: str,
        correlation_id: str | None = None,
    ) -> Team:
        with self._uow_factory() as uow:
            organization, membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            self._require_permission(
                organization=organization,
                membership=membership,
                permission=OrgPermission.MANAGE_TEAMS,
            )
            team = uow.teams.get(team_id)
            if team is None or str(team.organization_id) != str(organization.id):
                raise ResourceNotFound("team not found")
            previous = str(team.name)
            team.rename(name=name)
            uow.teams.save(team)
            self._record(
                uow,
                organization_id=organization.id,
                principal=principal,
                action=AuditAction.TEAM_RENAMED,
                resource_type="team",
                resource_id=team.id,
                correlation_id=correlation_id,
                metadata={
                    "slug": str(team.slug),
                    "previous_name": previous,
                    "name": str(team.name),
                },
            )
            uow.commit()
            return team


# -- memberships -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MemberView:
    """A member with their organization membership and team memberships."""

    membership: OrganizationMembership
    team_memberships: list[TeamMembership]


class InviteOrganizationMember(OrganizationUseCase):
    """Add a person to the organization with an org role."""

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        user_id: UserId,
        role: OrganizationRole = OrganizationRole.ORG_MEMBER,
        manager_user_id: UserId | None = None,
        title: str | None = None,
        correlation_id: str | None = None,
    ) -> OrganizationMembership:
        with self._uow_factory() as uow:
            organization, membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            actor = self._require_permission(
                organization=organization,
                membership=membership,
                permission=OrgPermission.MANAGE_MEMBERSHIPS,
            )
            self._assert_may_assign_role(actor=actor, role=role)
            if uow.users.get(user_id) is None:
                raise InvalidInput("user does not exist")
            if uow.organization_memberships.get_for_user(organization.id, user_id) is not None:
                raise InvalidInput("user is already a member of this organization")
            if manager_user_id is not None and (
                uow.organization_memberships.get_for_user(organization.id, manager_user_id) is None
            ):
                raise InvalidInput("manager is not a member of this organization")
            new_membership = OrganizationMembership.grant(
                organization_id=organization.id,
                user_id=str(user_id),
                role=role,
                manager_user_id=str(manager_user_id) if manager_user_id else None,
                title=title,
            )
            uow.organization_memberships.add(new_membership)
            self._record(
                uow,
                organization_id=organization.id,
                principal=principal,
                action=AuditAction.MEMBER_INVITED,
                resource_type="membership",
                resource_id=new_membership.id,
                correlation_id=correlation_id,
                metadata={"user_id": str(user_id), "role": role.value},
            )
            uow.commit()
            return new_membership

    @staticmethod
    def _assert_may_assign_role(*, actor: OrganizationMembership, role: OrganizationRole) -> None:
        """Prevent privilege escalation: you may not grant a role above your own."""
        if not actor.role.at_least(role):
            raise AccessDenied("cannot assign a role more privileged than your own")


@dataclass(frozen=True, slots=True)
class OrganizationMemberPage:
    """One page of an organization's roster plus the set's exact size.

    ``total`` is counted, never ``len(items)``. There is no per-organization
    member cap, so an unpaged read grows with the tenant; and a page-derived
    total cannot tell a complete roster from the first 50 of 300, which is
    exactly the judgement a paged consumer has to make.
    """

    items: list[OrganizationMembership]
    total: int


class ListOrganizationMembers(OrganizationUseCase):
    """List a page of the members of an organization.

    Bounded and paged for the same reason the agent listing is: an owner can
    invite members in a loop, so an unpaged read is a database read and a
    response body that any authenticated member can grow without bound. The
    window is ``(created_at, id)`` so pages are disjoint.
    """

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        limit: int = 50,
        offset: int = 0,
    ) -> OrganizationMemberPage:
        with self._uow_factory() as uow:
            organization, membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            self._require_permission(
                organization=organization,
                membership=membership,
                permission=OrgPermission.VIEW_ORGANIZATION,
            )
            items = uow.organization_memberships.list_for_organization(
                organization.id, limit=limit, offset=offset
            )
            total = uow.organization_memberships.count_for_organization(organization.id)
            return OrganizationMemberPage(items=items, total=total)


class ChangeMemberRole(OrganizationUseCase):
    """Change a member's organization role, guarding the last administrator."""

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        membership_id: OrganizationMembershipId,
        role: OrganizationRole,
        correlation_id: str | None = None,
    ) -> OrganizationMembership:
        with self._uow_factory() as uow:
            organization, actor_membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            actor = self._require_permission(
                organization=organization,
                membership=actor_membership,
                permission=OrgPermission.MANAGE_ROLES,
            )
            target = uow.organization_memberships.get(membership_id)
            if target is None or str(target.organization_id) != str(organization.id):
                raise ResourceNotFound("membership not found")
            InviteOrganizationMember._assert_may_assign_role(actor=actor, role=role)
            previous_role = target.role
            # Demoting the final active admin would strand the organization.
            if not role.is_administrative:
                self._assert_not_last_admin(uow, organization.id, target)
            target.change_role(role=role)
            uow.organization_memberships.save(target)
            self._record(
                uow,
                organization_id=organization.id,
                principal=principal,
                action=AuditAction.MEMBER_ROLE_CHANGED,
                resource_type="membership",
                resource_id=target.id,
                correlation_id=correlation_id,
                metadata={
                    "user_id": str(target.user_id),
                    "from_role": previous_role.value,
                    "to_role": role.value,
                },
            )
            uow.commit()
            return target


class SetMemberManager(OrganizationUseCase):
    """Set or clear a member's reporting line inside the organization.

    The manager must be an active member of the *same* organization, and the new
    relationship must not create a reporting cycle. Both are checked here rather
    than in the domain because they require the other memberships.
    """

    MAX_REPORTING_DEPTH = 32

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        membership_id: OrganizationMembershipId,
        manager_user_id: UserId | None,
        correlation_id: str | None = None,
    ) -> OrganizationMembership:
        with self._uow_factory() as uow:
            organization, actor_membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            self._require_permission(
                organization=organization,
                membership=actor_membership,
                permission=OrgPermission.MANAGE_MEMBERSHIPS,
            )
            target = uow.organization_memberships.get(membership_id)
            if target is None or str(target.organization_id) != str(organization.id):
                raise ResourceNotFound("membership not found")
            if manager_user_id is not None:
                manager = uow.organization_memberships.get_for_user(
                    organization.id, manager_user_id
                )
                if manager is None or not manager.grants_access:
                    raise InvalidInput("manager is not an active member of this organization")
                self._assert_no_reporting_cycle(
                    uow=uow,
                    organization_id=organization.id,
                    member_user_id=target.user_id,
                    manager_user_id=str(manager_user_id),
                )
            target.assign_manager(manager_user_id=str(manager_user_id) if manager_user_id else None)
            uow.organization_memberships.save(target)
            self._record(
                uow,
                organization_id=organization.id,
                principal=principal,
                action=AuditAction.MEMBER_MANAGER_CHANGED,
                resource_type="membership",
                resource_id=target.id,
                correlation_id=correlation_id,
                metadata={
                    "user_id": str(target.user_id),
                    "manager_user_id": str(manager_user_id) if manager_user_id else "",
                },
            )
            uow.commit()
            return target

    def _assert_no_reporting_cycle(
        self,
        *,
        uow: UnitOfWork,
        organization_id: OrganizationId,
        member_user_id: str,
        manager_user_id: str,
    ) -> None:
        """Walk the manager chain; reject if it reaches the member again."""
        seen = {member_user_id}
        current: str | None = manager_user_id
        hops = 0
        while current is not None:
            if current in seen:
                raise InvalidInput("this reporting line would create a cycle")
            seen.add(current)
            hops += 1
            if hops > self.MAX_REPORTING_DEPTH:
                raise InvalidInput("reporting line is too deep")
            membership = uow.organization_memberships.get_for_user(organization_id, UserId(current))
            current = membership.manager_user_id if membership else None


class SuspendMember(OrganizationUseCase):
    """Suspend a member: a reversible pause that removes all authority."""

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        membership_id: OrganizationMembershipId,
        correlation_id: str | None = None,
    ) -> OrganizationMembership:
        with self._uow_factory() as uow:
            organization, actor_membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            self._require_permission(
                organization=organization,
                membership=actor_membership,
                permission=OrgPermission.MANAGE_MEMBERSHIPS,
            )
            target = uow.organization_memberships.get(membership_id)
            if target is None or str(target.organization_id) != str(organization.id):
                raise ResourceNotFound("membership not found")
            self._assert_not_last_admin(uow, organization.id, target)
            target.suspend()
            uow.organization_memberships.save(target)
            self._record(
                uow,
                organization_id=organization.id,
                principal=principal,
                action=AuditAction.MEMBER_SUSPENDED,
                resource_type="membership",
                resource_id=target.id,
                correlation_id=correlation_id,
                metadata={"user_id": str(target.user_id)},
            )
            uow.commit()
            return target


class ReactivateMember(OrganizationUseCase):
    """Lift a suspension, restoring the member's authority.

    Suspension is documented as a reversible pause, so it needs an inverse.
    Deprovisioned memberships stay terminal: offboarding is not undone here.
    """

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        membership_id: OrganizationMembershipId,
        correlation_id: str | None = None,
    ) -> OrganizationMembership:
        with self._uow_factory() as uow:
            organization, actor_membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            self._require_permission(
                organization=organization,
                membership=actor_membership,
                permission=OrgPermission.MANAGE_MEMBERSHIPS,
            )
            target = uow.organization_memberships.get(membership_id)
            if target is None or str(target.organization_id) != str(organization.id):
                raise ResourceNotFound("membership not found")
            if target.status is MembershipStatus.DEPROVISIONED:
                # Offboarding is terminal, so this is a rejected state change, not
                # a permission failure: the caller may well be allowed to manage
                # memberships. Report it as invalid input rather than a 403.
                raise InvalidInput("a deprovisioned membership cannot be reactivated")
            if not target.grants_access:
                target.reactivate()
                uow.organization_memberships.save(target)
                # The event is inside the branch because it records *this*
                # transition: a reactivation of an already-active member changes
                # nothing, so it must not appear in the trail as if it had.
                self._record(
                    uow,
                    organization_id=organization.id,
                    principal=principal,
                    action=AuditAction.MEMBER_REACTIVATED,
                    resource_type="membership",
                    resource_id=target.id,
                    correlation_id=correlation_id,
                    metadata={"user_id": str(target.user_id)},
                )
                uow.commit()
            return target


class DeprovisionMember(OrganizationUseCase):
    """Deprovision a member: terminal offboarding, clearing the reporting line."""

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        membership_id: OrganizationMembershipId,
        correlation_id: str | None = None,
    ) -> OrganizationMembership:
        with self._uow_factory() as uow:
            organization, actor_membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            self._require_permission(
                organization=organization,
                membership=actor_membership,
                permission=OrgPermission.MANAGE_MEMBERSHIPS,
            )
            target = uow.organization_memberships.get(membership_id)
            if target is None or str(target.organization_id) != str(organization.id):
                raise ResourceNotFound("membership not found")
            self._assert_not_last_admin(uow, organization.id, target)
            target.deprovision()
            uow.organization_memberships.save(target)
            self._record(
                uow,
                organization_id=organization.id,
                principal=principal,
                action=AuditAction.MEMBER_DEPROVISIONED,
                resource_type="membership",
                resource_id=target.id,
                correlation_id=correlation_id,
                metadata={"user_id": str(target.user_id)},
            )
            uow.commit()
            return target


# -- team memberships ------------------------------------------------------


class AddTeamMember(OrganizationUseCase):
    """Add an existing organization member to a team."""

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        team_id: TeamId,
        user_id: UserId,
        role: TeamRole = TeamRole.TEAM_MEMBER,
        correlation_id: str | None = None,
    ) -> TeamMembership:
        with self._uow_factory() as uow:
            organization, actor_membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            self._require_permission(
                organization=organization,
                membership=actor_membership,
                permission=OrgPermission.MANAGE_TEAMS,
            )
            team = uow.teams.get(team_id)
            if team is None or str(team.organization_id) != str(organization.id):
                raise ResourceNotFound("team not found")
            # Team membership never substitutes for organization membership: a
            # non-member must not be able to acquire team access by invitation.
            org_membership = uow.organization_memberships.get_for_user(organization.id, user_id)
            if org_membership is None or not org_membership.grants_access:
                raise InvalidInput("user is not an active member of this organization")
            existing = uow.team_memberships.get_for_user(team.id, user_id)
            if existing is not None:
                # Removal is a soft revoke that keeps the row for audit history,
                # so rejoining a team must revive it rather than be refused: a
                # team is organisation-only, never a tenant boundary.
                if existing.grants_access:
                    raise InvalidInput("user is already a member of this team")
                existing.reactivate(role=role)
                uow.team_memberships.save(existing)
                self._record(
                    uow,
                    organization_id=organization.id,
                    principal=principal,
                    action=AuditAction.TEAM_MEMBER_ADDED,
                    resource_type="team_membership",
                    resource_id=existing.id,
                    correlation_id=correlation_id,
                    metadata={"team_id": str(team.id), "user_id": str(user_id)},
                )
                uow.commit()
                return existing
            membership = TeamMembership.grant(team_id=team.id, user_id=str(user_id), role=role)
            uow.team_memberships.add(membership)
            self._record(
                uow,
                organization_id=organization.id,
                principal=principal,
                action=AuditAction.TEAM_MEMBER_ADDED,
                resource_type="team_membership",
                resource_id=membership.id,
                correlation_id=correlation_id,
                metadata={"team_id": str(team.id), "user_id": str(user_id)},
            )
            uow.commit()
            return membership


class RemoveTeamMember(OrganizationUseCase):
    """Remove a person from a team."""

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        team_id: TeamId,
        user_id: UserId,
        correlation_id: str | None = None,
    ) -> None:
        with self._uow_factory() as uow:
            organization, actor_membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            self._require_permission(
                organization=organization,
                membership=actor_membership,
                permission=OrgPermission.MANAGE_TEAMS,
            )
            team = uow.teams.get(team_id)
            if team is None or str(team.organization_id) != str(organization.id):
                raise ResourceNotFound("team not found")
            membership = uow.team_memberships.get_for_user(team.id, user_id)
            if membership is None:
                raise ResourceNotFound("team membership not found")
            membership.remove()
            uow.team_memberships.save(membership)
            self._record(
                uow,
                organization_id=organization.id,
                principal=principal,
                action=AuditAction.TEAM_MEMBER_REMOVED,
                resource_type="team_membership",
                resource_id=membership.id,
                correlation_id=correlation_id,
                metadata={"team_id": str(team.id), "user_id": str(user_id)},
            )
            uow.commit()


class ListTeamMembers(OrganizationUseCase):
    """List the members of one team."""

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        team_id: TeamId,
    ) -> list[TeamMembership]:
        with self._uow_factory() as uow:
            organization, membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            self._require_permission(
                organization=organization,
                membership=membership,
                permission=OrgPermission.VIEW_ORGANIZATION,
            )
            team = uow.teams.get(team_id)
            if team is None or str(team.organization_id) != str(organization.id):
                raise ResourceNotFound("team not found")
            return uow.team_memberships.list_for_team(team.id)


@dataclass(frozen=True, slots=True)
class OrganizationAuditPage:
    """One page of an organization's audit trail plus the filtered set's size.

    ``total`` is counted, never ``len(items)``: the trail is unbounded, so a
    page-derived total could not tell a complete result from the first 50 of
    thousands.
    """

    items: list[OrganizationAuditEvent]
    total: int


class ListOrganizationAuditEvents(OrganizationUseCase):
    """Read a page of an organization's administrative audit trail.

    Gated on ``VIEW_AUDIT`` -- the capability that existed but had no consumer
    until now. The authorization split is the same as every other org read: a
    non-member gets 404 (no tenant enumeration), a member without the capability
    gets 403.

    The filter is applied server-side so the caller never receives events it did
    not ask for; the response is bounded and paged for the same reason the member
    roster is, since every admin action adds a row.
    """

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        query: AuditQuery | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> OrganizationAuditPage:
        with self._uow_factory() as uow:
            organization, membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            self._require_permission(
                organization=organization,
                membership=membership,
                permission=OrgPermission.VIEW_AUDIT,
            )
            effective = query or AuditQuery()
            items = uow.organization_audit.list_page(
                organization.id, query=effective, limit=limit, offset=offset
            )
            total = uow.organization_audit.count(organization.id, query=effective)
            return OrganizationAuditPage(items=items, total=total)


#: No single export may return more rows than this. The export runs in one
#: request/response, unlike the paged viewer, so an uncapped read on a busy
#: tenant would materialise the entire trail in memory and in one CSV body.
MAX_AUDIT_EXPORT_ROWS = 10_000


@dataclass(frozen=True, slots=True)
class OrganizationAuditExport:
    """A bounded slice of the trail, ready to be serialised to CSV.

    ``truncated`` is reported rather than silently dropped: the export is capped
    at :data:`MAX_AUDIT_EXPORT_ROWS`, and a caller must be able to tell "this is
    the whole trail" from "this is the newest 10,000 rows of a larger trail".
    """

    items: tuple[OrganizationAuditEvent, ...]
    total: int
    truncated: bool


class ExportOrganizationAuditEvents(OrganizationUseCase):
    """Export the audit trail as CSV rows, and record that it was exported.

    Two things separate this from :class:`ListOrganizationAuditEvents`:

    * **A different, stronger capability.** ``EXPORT_AUDIT`` is not implied by
      ``VIEW_AUDIT``; a plain auditor can read the trail on screen but cannot
      pull a bulk extract (see ``ROLE_CAPABILITIES``).
    * **The export is itself audited.** After reading the rows, one
      ``AUDIT_EXPORTED`` event is written and committed -- inside this use
      case's own unit of work -- naming the filter that was exported and the row
      count. The spec requires the export to be audited, not merely gated; a CSV
      is the one operation that takes the whole trail out of the system, so it is
      the one most worth recording. The event is written *after* the read so it
      can carry the row count, and the read filter is recorded so an auditor can
      see *which* slice left the building.
    """

    def run(
        self,
        principal: Principal,
        *,
        organization_id: OrganizationId,
        query: AuditQuery | None = None,
        correlation_id: str | None = None,
    ) -> OrganizationAuditExport:
        with self._uow_factory() as uow:
            organization, membership = self._load_organization(
                uow, organization_id=organization_id, principal=principal
            )
            self._require_permission(
                organization=organization,
                membership=membership,
                permission=OrgPermission.EXPORT_AUDIT,
            )
            effective = query or AuditQuery()
            # One row past the cap is enough to prove truncation; the exact size
            # of an enormous trail is what `count` is for, and it is cheaper than
            # materialising every row to measure it.
            items = uow.organization_audit.list_page(
                organization.id,
                query=effective,
                limit=MAX_AUDIT_EXPORT_ROWS + 1,
                offset=0,
            )
            truncated = len(items) > MAX_AUDIT_EXPORT_ROWS
            returned = tuple(items[:MAX_AUDIT_EXPORT_ROWS])
            # ``row_count`` is what left the building, not what was read: on a
            # truncated export the probe row (cap + 1) is read but not exported,
            # and an audit record that claims 10,001 rows for a 10,000-row file
            # would be wrong about the artefact it is attesting to.
            self._record(
                uow,
                organization_id=organization.id,
                principal=principal,
                action=AuditAction.AUDIT_EXPORTED,
                resource_type="organization",
                resource_id=organization.id,
                correlation_id=correlation_id,
                metadata=_export_metadata(effective, len(returned), truncated),
            )
            uow.commit()
            return OrganizationAuditExport(
                items=returned,
                total=len(returned),
                truncated=truncated,
            )


def _export_metadata(query: AuditQuery, row_count: int, truncated: bool) -> dict[str, str]:
    """The non-empty filter dimensions, for the ``audit.exported`` event.

    Only set filters are recorded, so an unfiltered export is distinguishable at
    a glance from one narrowed to a single action. ``row_count`` is the number of
    rows written to the file; ``truncated`` says whether a larger trail was cut
    short, so the event never implies a complete extract that was not.
    """
    metadata: dict[str, str] = {"row_count": str(row_count)}
    if truncated:
        metadata["truncated"] = "true"
    if query.action is not None:
        metadata["filter_action"] = str(query.action)
    if query.actor_user_id is not None:
        metadata["filter_actor_user_id"] = query.actor_user_id
    if query.resource_type is not None:
        metadata["filter_resource_type"] = query.resource_type
    if query.result is not None:
        metadata["filter_result"] = str(query.result)
    if query.correlation_id is not None:
        metadata["filter_correlation_id"] = query.correlation_id
    if query.since is not None:
        metadata["filter_since"] = query.since.isoformat()
    if query.until is not None:
        metadata["filter_until"] = query.until.isoformat()
    return metadata


__all__ = [
    "MAX_AUDIT_EXPORT_ROWS",
    "AddTeamMember",
    "ChangeMemberRole",
    "CreateOrganization",
    "CreateOrganizationUnit",
    "CreateTeam",
    "DeprovisionMember",
    "ExportOrganizationAuditEvents",
    "GetOrganization",
    "InviteOrganizationMember",
    "ListMyOrganizations",
    "ListOrganizationAuditEvents",
    "ListOrganizationMembers",
    "ListOrganizationUnits",
    "ListTeamMembers",
    "ListTeams",
    "MemberView",
    "MoveOrganizationUnit",
    "OrganizationAuditExport",
    "OrganizationAuditPage",
    "OrganizationUseCase",
    "OrganizationView",
    "RemoveTeamMember",
    "SetMemberManager",
    "SuspendMember",
    "UpdateOrganization",
]
