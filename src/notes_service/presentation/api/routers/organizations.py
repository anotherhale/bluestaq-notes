"""Organization administration endpoints under ``/api/v1/organizations``.

This is the enterprise tenant-management surface: the organization hierarchy
(units, teams, memberships) and the admin actions that maintain it. Every
endpoint delegates its authorization decision to the application layer, which
resolves the caller's membership and checks the required ``OrgPermission``.
The router therefore never decides who may do what; it only maps HTTP to use
cases.

Tenant isolation is structural: an organization the caller does not belong to
is reported as 404 (not 403), so organization ids cannot be probed. A caller
who *is* a member but lacks the capability gets 403 from the application layer.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response, status

from notes_service.application.errors import InvalidInput, ResourceNotFound
from notes_service.application.ports.organization_audit import AuditQuery
from notes_service.domain.errors import ValidationError
from notes_service.domain.identity.value_objects import ExternalIdentityId, UserId
from notes_service.domain.organization.audit import AuditAction, AuditResult
from notes_service.domain.organization.audit_export import to_csv
from notes_service.domain.organization.value_objects import (
    OrganizationId,
    OrganizationMembershipId,
    OrganizationUnitId,
    TeamId,
)
from notes_service.infrastructure.identity.cac.subject import extract_identity_reference
from notes_service.presentation.dependencies import (
    ContainerDep,
    CorrelationIdDep,
    PrincipalDep,
    RateLimitDep,
)
from notes_service.presentation.schemas import (
    AuditEventListResponse,
    AuditEventResponse,
    CacIdentityLinkRequest,
    ExternalIdentityLinkRequest,
    ExternalIdentityListResponse,
    ExternalIdentityResponse,
    MemberInviteRequest,
    MemberManagerRequest,
    MemberRoleChangeRequest,
    MembershipListResponse,
    MembershipResponse,
    OrganizationCreateRequest,
    OrganizationListResponse,
    OrganizationResponse,
    OrganizationUnitCreateRequest,
    OrganizationUnitListResponse,
    OrganizationUnitMoveRequest,
    OrganizationUnitRenameRequest,
    OrganizationUnitResponse,
    OrganizationUpdateRequest,
    PageMeta,
    TeamCreateRequest,
    TeamListResponse,
    TeamMemberAddRequest,
    TeamMembershipListResponse,
    TeamMembershipResponse,
    TeamRenameRequest,
    TeamResponse,
    UnlinkExternalIdentityResponse,
)

router = APIRouter(prefix="/organizations", tags=["organizations"])


def _page(items: Sequence[object]) -> PageMeta:
    """These listings are unpaginated, so the meta describes the full set."""
    return PageMeta(total=len(items), limit=len(items), offset=0)


# -- organizations ---------------------------------------------------------


@router.get(
    "",
    response_model=OrganizationListResponse,
    summary="List the organizations the caller belongs to",
    dependencies=[RateLimitDep],
)
def list_my_organizations(
    principal: PrincipalDep, container: ContainerDep
) -> OrganizationListResponse:
    views = container.list_my_organizations().run(principal)
    items = [OrganizationResponse.from_view(view) for view in views]
    return OrganizationListResponse(items=items, meta=_page(items))


@router.post(
    "",
    response_model=OrganizationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an organization owned by the caller",
    dependencies=[RateLimitDep],
)
def create_organization(
    payload: OrganizationCreateRequest,
    principal: PrincipalDep,
    container: ContainerDep,
    correlation_id: CorrelationIdDep,
) -> OrganizationResponse:
    view = container.create_organization().run(
        principal,
        name=payload.name,
        slug=payload.slug,
        title=payload.title,
        correlation_id=correlation_id,
    )
    return OrganizationResponse.from_view(view)


@router.get(
    "/{organization_id}",
    response_model=OrganizationResponse,
    summary="Get one organization the caller belongs to",
    dependencies=[RateLimitDep],
)
def get_organization(
    organization_id: UUID, principal: PrincipalDep, container: ContainerDep
) -> OrganizationResponse:
    view = container.get_organization().run(
        principal, organization_id=OrganizationId(str(organization_id))
    )
    return OrganizationResponse.from_view(view)


@router.patch(
    "/{organization_id}",
    response_model=OrganizationResponse,
    summary="Rename or change the status of an organization",
    dependencies=[RateLimitDep],
)
def update_organization(
    organization_id: UUID,
    payload: OrganizationUpdateRequest,
    principal: PrincipalDep,
    container: ContainerDep,
    correlation_id: CorrelationIdDep,
) -> OrganizationResponse:
    view = container.update_organization().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        name=payload.name,
        status=payload.status.value if payload.status else None,
        expected_version=payload.version,
        correlation_id=correlation_id,
    )
    return OrganizationResponse.from_view(view)


# -- organization units ----------------------------------------------------


@router.get(
    "/{organization_id}/units",
    response_model=OrganizationUnitListResponse,
    summary="List the units of an organization",
    dependencies=[RateLimitDep],
)
def list_organization_units(
    organization_id: UUID, principal: PrincipalDep, container: ContainerDep
) -> OrganizationUnitListResponse:
    units = container.list_organization_units().run(
        principal, organization_id=OrganizationId(str(organization_id))
    )
    items = [OrganizationUnitResponse.from_domain(unit) for unit in units]
    return OrganizationUnitListResponse(items=items, meta=_page(items))


@router.post(
    "/{organization_id}/units",
    response_model=OrganizationUnitResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a unit (division, department, ...) in an organization",
    dependencies=[RateLimitDep],
)
def create_organization_unit(
    organization_id: UUID,
    payload: OrganizationUnitCreateRequest,
    principal: PrincipalDep,
    container: ContainerDep,
    correlation_id: CorrelationIdDep,
) -> OrganizationUnitResponse:
    unit = container.create_organization_unit().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        name=payload.name,
        slug=payload.slug,
        unit_type=payload.unit_type,
        parent_id=OrganizationUnitId(str(payload.parent_id)) if payload.parent_id else None,
        correlation_id=correlation_id,
    )
    return OrganizationUnitResponse.from_domain(unit)


@router.patch(
    "/{organization_id}/units/{unit_id}/parent",
    response_model=OrganizationUnitResponse,
    summary="Re-parent a unit (null promotes it to the organization root)",
    dependencies=[RateLimitDep],
)
def move_organization_unit(
    organization_id: UUID,
    unit_id: UUID,
    payload: OrganizationUnitMoveRequest,
    principal: PrincipalDep,
    container: ContainerDep,
    correlation_id: CorrelationIdDep,
) -> OrganizationUnitResponse:
    unit = container.move_organization_unit().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        unit_id=OrganizationUnitId(str(unit_id)),
        parent_id=OrganizationUnitId(str(payload.parent_id)) if payload.parent_id else None,
        correlation_id=correlation_id,
    )
    return OrganizationUnitResponse.from_domain(unit)


@router.patch(
    "/{organization_id}/units/{unit_id}",
    response_model=OrganizationUnitResponse,
    summary="Rename a unit (the slug, a stable handle, is unchanged)",
    dependencies=[RateLimitDep],
)
def rename_organization_unit(
    organization_id: UUID,
    unit_id: UUID,
    payload: OrganizationUnitRenameRequest,
    principal: PrincipalDep,
    container: ContainerDep,
    correlation_id: CorrelationIdDep,
) -> OrganizationUnitResponse:
    unit = container.rename_organization_unit().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        unit_id=OrganizationUnitId(str(unit_id)),
        name=payload.name,
        correlation_id=correlation_id,
    )
    return OrganizationUnitResponse.from_domain(unit)


# -- teams -----------------------------------------------------------------


@router.get(
    "/{organization_id}/teams",
    response_model=TeamListResponse,
    summary="List the teams of an organization",
    dependencies=[RateLimitDep],
)
def list_teams(
    organization_id: UUID, principal: PrincipalDep, container: ContainerDep
) -> TeamListResponse:
    teams = container.list_teams().run(
        principal, organization_id=OrganizationId(str(organization_id))
    )
    items = [TeamResponse.from_domain(team) for team in teams]
    return TeamListResponse(items=items, meta=_page(items))


@router.post(
    "/{organization_id}/teams",
    response_model=TeamResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a team inside an organization unit",
    dependencies=[RateLimitDep],
)
def create_team(
    organization_id: UUID,
    payload: TeamCreateRequest,
    principal: PrincipalDep,
    container: ContainerDep,
    correlation_id: CorrelationIdDep,
) -> TeamResponse:
    team = container.create_team().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        unit_id=OrganizationUnitId(str(payload.unit_id)),
        name=payload.name,
        slug=payload.slug,
        parent_team_id=TeamId(str(payload.parent_team_id)) if payload.parent_team_id else None,
        correlation_id=correlation_id,
    )
    return TeamResponse.from_domain(team)


@router.patch(
    "/{organization_id}/teams/{team_id}",
    response_model=TeamResponse,
    summary="Rename a team (the slug, a stable handle, is unchanged)",
    dependencies=[RateLimitDep],
)
def rename_team(
    organization_id: UUID,
    team_id: UUID,
    payload: TeamRenameRequest,
    principal: PrincipalDep,
    container: ContainerDep,
    correlation_id: CorrelationIdDep,
) -> TeamResponse:
    team = container.rename_team().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        team_id=TeamId(str(team_id)),
        name=payload.name,
        correlation_id=correlation_id,
    )
    return TeamResponse.from_domain(team)


# -- memberships -----------------------------------------------------------


@router.get(
    "/{organization_id}/members",
    response_model=MembershipListResponse,
    summary="List the members of an organization",
    dependencies=[RateLimitDep],
)
def list_organization_members(
    organization_id: UUID,
    principal: PrincipalDep,
    container: ContainerDep,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> MembershipListResponse:
    """One page of the organization roster, with the set's exact size.

    Paged rather than whole-set: there is no per-organization member cap, so an
    unpaged read is a database read and a response body any member can grow
    without bound. ``meta.total`` is the counted roster size, not ``len(items)``;
    a page-derived total cannot distinguish a complete roster from a truncated
    one.
    """
    page = container.list_organization_members().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        limit=limit,
        offset=offset,
    )
    items = [MembershipResponse.from_domain(member) for member in page.items]
    return MembershipListResponse(
        items=items, meta=PageMeta(total=page.total, limit=limit, offset=offset)
    )


@router.post(
    "/{organization_id}/members",
    response_model=MembershipResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Invite an existing user into the organization",
    dependencies=[RateLimitDep],
)
def invite_organization_member(
    organization_id: UUID,
    payload: MemberInviteRequest,
    principal: PrincipalDep,
    container: ContainerDep,
    correlation_id: CorrelationIdDep,
) -> MembershipResponse:
    membership = container.invite_organization_member().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        user_id=UserId(str(payload.user_id)),
        role=payload.role,
        manager_user_id=UserId(str(payload.manager_user_id)) if payload.manager_user_id else None,
        title=payload.title,
        correlation_id=correlation_id,
    )
    return MembershipResponse.from_domain(membership)


@router.patch(
    "/{organization_id}/members/{membership_id}/role",
    response_model=MembershipResponse,
    summary="Change a member's organization role",
    dependencies=[RateLimitDep],
)
def change_member_role(
    organization_id: UUID,
    membership_id: UUID,
    payload: MemberRoleChangeRequest,
    principal: PrincipalDep,
    container: ContainerDep,
    correlation_id: CorrelationIdDep,
) -> MembershipResponse:
    membership = container.change_member_role().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        membership_id=OrganizationMembershipId(str(membership_id)),
        role=payload.role,
        correlation_id=correlation_id,
    )
    return MembershipResponse.from_domain(membership)


@router.patch(
    "/{organization_id}/members/{membership_id}/manager",
    response_model=MembershipResponse,
    summary="Set or clear a member's reporting line",
    dependencies=[RateLimitDep],
)
def set_member_manager(
    organization_id: UUID,
    membership_id: UUID,
    payload: MemberManagerRequest,
    principal: PrincipalDep,
    container: ContainerDep,
    correlation_id: CorrelationIdDep,
) -> MembershipResponse:
    membership = container.set_member_manager().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        membership_id=OrganizationMembershipId(str(membership_id)),
        manager_user_id=UserId(str(payload.manager_user_id)) if payload.manager_user_id else None,
        correlation_id=correlation_id,
    )
    return MembershipResponse.from_domain(membership)


@router.get(
    "/{organization_id}/audit-events",
    response_model=AuditEventListResponse,
    summary="Read the organization's administrative audit trail (view_audit)",
    dependencies=[RateLimitDep],
)
def list_organization_audit_events(
    organization_id: UUID,
    principal: PrincipalDep,
    container: ContainerDep,
    action: Annotated[AuditAction | None, Query(description="Only this action.")] = None,
    actor_user_id: Annotated[
        UUID | None, Query(description="Only events performed by this user.")
    ] = None,
    resource_type: Annotated[
        str | None, Query(max_length=32, description="Only this resource type.")
    ] = None,
    result: Annotated[AuditResult | None, Query(description="Only this outcome.")] = None,
    correlation_id: Annotated[
        str | None, Query(max_length=128, description="Only events sharing this correlation id.")
    ] = None,
    since: Annotated[
        datetime | None, Query(description="Only events at or after this instant (inclusive).")
    ] = None,
    until: Annotated[
        datetime | None, Query(description="Only events strictly before this instant.")
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200, description="Page size.")] = 50,
    offset: Annotated[int, Query(ge=0, description="Events to skip, newest first.")] = 0,
) -> AuditEventListResponse:
    """Return a filtered, paged slice of the tenant's audit trail.

    Gated on ``view_audit``: ORG_AUDITOR and ORG_SECURITY_ADMIN hold it for
    exactly this purpose. A non-member gets 404 (no tenant enumeration); a member
    without the capability gets 403.

    ``total`` is the size of the *filtered* set, so a caller can tell a complete
    answer from a capped page. ``since`` is inclusive and ``until`` exclusive, so
    a caller can page a window without double-counting the boundary event.
    """
    query = AuditQuery(
        actor_user_id=str(actor_user_id) if actor_user_id else None,
        action=action,
        resource_type=resource_type,
        result=result,
        correlation_id=correlation_id,
        since=since,
        until=until,
    )
    page = container.list_organization_audit_events().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        query=query,
        limit=limit,
        offset=offset,
    )
    items = [AuditEventResponse.from_domain(event) for event in page.items]
    return AuditEventListResponse(
        items=items, meta=PageMeta(total=page.total, limit=limit, offset=offset)
    )


@router.get(
    "/{organization_id}/audit-events/export",
    response_class=Response,
    responses={
        200: {
            "content": {"text/csv": {}},
            "description": "The filtered audit trail as RFC 4180 CSV.",
        }
    },
    summary="Export the organization's audit trail as CSV (export_audit)",
    dependencies=[RateLimitDep],
)
def export_organization_audit_events(
    organization_id: UUID,
    principal: PrincipalDep,
    container: ContainerDep,
    correlation_id: CorrelationIdDep,
    action: Annotated[AuditAction | None, Query(description="Only this action.")] = None,
    actor_user_id: Annotated[
        UUID | None, Query(description="Only events performed by this user.")
    ] = None,
    resource_type: Annotated[
        str | None, Query(max_length=32, description="Only this resource type.")
    ] = None,
    result: Annotated[AuditResult | None, Query(description="Only this outcome.")] = None,
    correlation_match: Annotated[
        str | None,
        Query(
            alias="correlation_id",
            max_length=128,
            description="Only events sharing this correlation id.",
        ),
    ] = None,
    since: Annotated[
        datetime | None, Query(description="Only events at or after this instant (inclusive).")
    ] = None,
    until: Annotated[
        datetime | None, Query(description="Only events strictly before this instant.")
    ] = None,
) -> Response:
    """Export a filtered slice of the tenant's audit trail as a CSV download.

    Gated on ``export_audit``, which is *not* implied by ``view_audit``: an
    auditor may read the trail on screen, but only an owner or admin may pull a
    bulk extract out of the system. The same ADR-008 split applies to refusals: a
    non-member gets 404, a member without the capability gets 403.

    Accepts the same filters as the viewer so a caller can export exactly what
    they were looking at. The export is capped at ``MAX_AUDIT_EXPORT_ROWS``; when
    the trail is larger, ``X-Audit-Export-Truncated: true`` and
    ``X-Audit-Export-Rows`` tell the caller they have the newest slice rather than
    the whole thing (never a silent truncation).

    Exporting is itself recorded in the trail (``audit.exported``), with the
    filter used and the row count, so taking the data out is as auditable as
    changing it.
    """
    query = AuditQuery(
        actor_user_id=str(actor_user_id) if actor_user_id else None,
        action=action,
        resource_type=resource_type,
        result=result,
        correlation_id=correlation_match,
        since=since,
        until=until,
    )
    export = container.export_organization_audit_events().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        query=query,
        correlation_id=correlation_id,
    )
    body = to_csv(export.items)
    headers = {
        "Content-Disposition": f'attachment; filename="audit-events-{organization_id}.csv"',
        "X-Audit-Export-Rows": str(export.total),
        "X-Audit-Export-Truncated": "true" if export.truncated else "false",
    }
    return Response(content=body.encode("utf-8"), media_type="text/csv", headers=headers)


@router.get(
    "/{organization_id}/members/{user_id}/identities",
    response_model=ExternalIdentityListResponse,
    summary="List the external IdP identities linked to a member (NEX-091)",
    dependencies=[RateLimitDep],
)
def list_member_identities(
    organization_id: UUID,
    user_id: UUID,
    principal: PrincipalDep,
    container: ContainerDep,
) -> ExternalIdentityListResponse:
    identities = container.list_user_external_identities().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        user_id=UserId(str(user_id)),
    )
    return ExternalIdentityListResponse(
        items=[ExternalIdentityResponse.from_domain(i) for i in identities]
    )


@router.post(
    "/{organization_id}/members/{user_id}/identities",
    response_model=ExternalIdentityResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Link an external IdP identity to a member (enables OIDC login)",
    dependencies=[RateLimitDep],
)
def link_member_identity(
    organization_id: UUID,
    user_id: UUID,
    payload: ExternalIdentityLinkRequest,
    principal: PrincipalDep,
    container: ContainerDep,
) -> ExternalIdentityResponse:
    if payload.provider.strip().lower() == container.settings.cac_provider_name:
        # A CAC subject is derived from the certificate with a deployment pepper.
        # Accepting a caller-supplied subject here would let an operator store a
        # link that can never be produced by a real certificate, and would make
        # the protected mapping look configurable from the outside.
        raise InvalidInput(
            "CAC identities must be associated through the member's cac-identity endpoint"
        )
    identity = container.link_external_identity().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        user_id=UserId(str(user_id)),
        provider=payload.provider,
        subject=payload.subject,
    )
    return ExternalIdentityResponse.from_domain(identity)


@router.post(
    "/{organization_id}/members/{user_id}/cac-identity",
    response_model=ExternalIdentityResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Associate a CAC identity with a member (admin-managed)",
    dependencies=[RateLimitDep],
)
def link_member_cac_identity(
    organization_id: UUID,
    user_id: UUID,
    payload: CacIdentityLinkRequest,
    principal: PrincipalDep,
    container: ContainerDep,
) -> ExternalIdentityResponse:
    """Associate a verified CAC identity with an existing tenant member.

    The operator supplies the member's EDIPI; this boundary immediately turns it
    into the same opaque subject the CAC login adapter derives, and delegates the
    authorization and audit rules to the existing identity-linking use case. No
    user is created and no permission is changed: the association only says which
    existing account a verified certificate may authenticate as.
    """
    settings = container.settings
    hasher = container.cac_identity_hasher
    if not settings.auth_cac_enabled or hasher is None:
        # A deployment without CAC must not advertise an association surface.
        raise ResourceNotFound("not found")

    try:
        reference = extract_identity_reference(payload.edipi, pattern=settings.cac_edipi_pattern)
    except ValidationError as exc:
        # Never echo the submitted value; it is a person identifier.
        raise InvalidInput("invalid CAC identity reference") from exc

    identity = container.link_external_identity().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        user_id=UserId(str(user_id)),
        provider=settings.cac_provider_name,
        subject=hasher.opaque_subject(reference),
    )
    return ExternalIdentityResponse.from_domain(identity)


@router.delete(
    "/{organization_id}/members/{user_id}/identities/{identity_id}",
    response_model=UnlinkExternalIdentityResponse,
    summary="Unlink an IdP identity from a member (revokes its live sessions)",
    dependencies=[RateLimitDep],
)
def unlink_member_identity(
    organization_id: UUID,
    user_id: UUID,
    identity_id: UUID,
    principal: PrincipalDep,
    container: ContainerDep,
) -> UnlinkExternalIdentityResponse:
    # The link id is addressed rather than the (provider, subject) pair: an IdP
    # subject is opaque and routinely contains "/", "@" or "+", which a path
    # segment cannot carry unescaped.
    revoked = container.unlink_external_identity().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        user_id=UserId(str(user_id)),
        identity_id=ExternalIdentityId(str(identity_id)),
    )
    return UnlinkExternalIdentityResponse(sessions_revoked=revoked)


@router.post(
    "/{organization_id}/members/{membership_id}/suspend",
    response_model=MembershipResponse,
    summary="Suspend a member (reversible: removes all authority)",
    dependencies=[RateLimitDep],
)
def suspend_member(
    organization_id: UUID,
    membership_id: UUID,
    principal: PrincipalDep,
    container: ContainerDep,
    correlation_id: CorrelationIdDep,
) -> MembershipResponse:
    membership = container.suspend_member().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        membership_id=OrganizationMembershipId(str(membership_id)),
        correlation_id=correlation_id,
    )
    return MembershipResponse.from_domain(membership)


@router.post(
    "/{organization_id}/members/{membership_id}/reactivate",
    response_model=MembershipResponse,
    summary="Reactivate a suspended member (inverse of suspend)",
    dependencies=[RateLimitDep],
)
def reactivate_member(
    organization_id: UUID,
    membership_id: UUID,
    principal: PrincipalDep,
    container: ContainerDep,
    correlation_id: CorrelationIdDep,
) -> MembershipResponse:
    membership = container.reactivate_member().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        membership_id=OrganizationMembershipId(str(membership_id)),
        correlation_id=correlation_id,
    )
    return MembershipResponse.from_domain(membership)


@router.post(
    "/{organization_id}/members/{membership_id}/deprovision",
    response_model=MembershipResponse,
    summary="Deprovision a member (terminal offboarding)",
    dependencies=[RateLimitDep],
)
def deprovision_member(
    organization_id: UUID,
    membership_id: UUID,
    principal: PrincipalDep,
    container: ContainerDep,
    correlation_id: CorrelationIdDep,
) -> MembershipResponse:
    membership = container.deprovision_member().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        membership_id=OrganizationMembershipId(str(membership_id)),
        correlation_id=correlation_id,
    )
    return MembershipResponse.from_domain(membership)


# -- team memberships ------------------------------------------------------


@router.get(
    "/{organization_id}/teams/{team_id}/members",
    response_model=TeamMembershipListResponse,
    summary="List the members of one team",
    dependencies=[RateLimitDep],
)
def list_team_members(
    organization_id: UUID,
    team_id: UUID,
    principal: PrincipalDep,
    container: ContainerDep,
) -> TeamMembershipListResponse:
    members = container.list_team_members().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        team_id=TeamId(str(team_id)),
    )
    items = [TeamMembershipResponse.from_domain(member) for member in members]
    return TeamMembershipListResponse(items=items, meta=_page(items))


@router.post(
    "/{organization_id}/teams/{team_id}/members",
    response_model=TeamMembershipResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add an existing organization member to a team",
    dependencies=[RateLimitDep],
)
def add_team_member(
    organization_id: UUID,
    team_id: UUID,
    payload: TeamMemberAddRequest,
    principal: PrincipalDep,
    container: ContainerDep,
    correlation_id: CorrelationIdDep,
) -> TeamMembershipResponse:
    membership = container.add_team_member().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        team_id=TeamId(str(team_id)),
        user_id=UserId(str(payload.user_id)),
        role=payload.role,
        correlation_id=correlation_id,
    )
    return TeamMembershipResponse.from_domain(membership)


@router.delete(
    "/{organization_id}/teams/{team_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a person from a team",
    dependencies=[RateLimitDep],
)
def remove_team_member(
    organization_id: UUID,
    team_id: UUID,
    user_id: UUID,
    principal: PrincipalDep,
    container: ContainerDep,
    correlation_id: CorrelationIdDep,
) -> Response:
    container.remove_team_member().run(
        principal,
        organization_id=OrganizationId(str(organization_id)),
        team_id=TeamId(str(team_id)),
        user_id=UserId(str(user_id)),
        correlation_id=correlation_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
