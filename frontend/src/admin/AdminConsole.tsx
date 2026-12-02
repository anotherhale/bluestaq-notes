import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { NotesApi } from "../api/client";
import { ApiError } from "../api/errors";
import type {
  MemberInviteInput,
  Membership,
  MembershipList,
  Organization,
  OrganizationList,
  OrganizationRole,
  OrgUnitCreateInput,
  OrgUnitList,
  OrgUnitRenameInput,
  TeamCreateInput,
  TeamList,
  TeamMembership,
  TeamRenameInput,
  TeamRole,
} from "../api/types";
import { Banner } from "../components/Banner";
import { EmptyState } from "../components/EmptyState";
import { AdminOrgChart } from "./AdminOrgChart";
import { AdminMembers } from "./AdminMembers";
import { AdminAuditLog } from "./AdminAuditLog";
import {
  collectInviteCandidates,
  hasCapability,
  organizationStatusLabel,
  ROLE_LABELS,
  type LifecycleAction,
} from "./helpers";

interface AdminConsoleProps {
  api: NotesApi;
  /** The current user's id, used to resolve member display names. */
  currentUserId: string | null;
  /** Whether the deployment offers CAC login, enabling the association form. */
  cacEnabled?: boolean | undefined;
  /** Resolve a user id to a display name (falls back to a short id). */
  userLabel: (userId: string) => string;
}

type Tab = "members" | "structure" | "audit";

/**
 * The administration console.
 *
 * It is the tenant-admin surface the backend was built for: it lists the
 * organizations the caller belongs to, and for a selected organization shows
 * its member directory (with role management), its structure (units and
 * teams), and — for callers holding `view_audit` — its administrative audit
 * trail. Every write is gated by the caller's *server-computed* capabilities,
 * and the server remains the sole authority — the console merely avoids
 * offering controls that are guaranteed to be rejected. The audit tab is shown
 * only when the selected organization grants `view_audit`, because the server
 * answers a member without it with 403.
 *
 * All reads are scoped server-side to organizations the caller belongs to; the
 * console never filters unauthorized data because it never receives any.
 */
export function AdminConsole({
  api,
  currentUserId,
  userLabel,
  cacEnabled = false,
}: AdminConsoleProps) {
  const [organizations, setOrganizations] = useState<Organization[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [loadingOrgs, setLoadingOrgs] = useState(true);
  const [orgError, setOrgError] = useState<string | null>(null);

  const [tab, setTab] = useState<Tab>("members");
  const [members, setMembers] = useState<Membership[]>([]);
  const [units, setUnits] = useState<OrgUnitList["items"]>([]);
  const [teams, setTeams] = useState<TeamList["items"]>([]);
  /** Active team rosters, keyed by team id. */
  const [teamMembers, setTeamMembers] = useState<Record<string, TeamMembership[]>>({});
  /** False when the roster read failed: an unknown roster is not an empty one. */
  const [rostersLoaded, setRostersLoaded] = useState(false);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [actionNotice, setActionNotice] = useState<string | null>(null);

  const loadOrganizations = useCallback(async () => {
    setLoadingOrgs(true);
    setOrgError(null);
    try {
      const result: OrganizationList = await api.listMyOrganizations();
      setOrganizations(result.items);
      setSelectedId((current) => {
        if (current && result.items.some((org) => org.id === current)) return current;
        return result.items[0]?.id ?? null;
      });
    } catch (error) {
      setOrgError(describe(error, "Could not load your organizations."));
    } finally {
      setLoadingOrgs(false);
    }
  }, [api]);

  useEffect(() => {
    void loadOrganizations();
  }, [loadOrganizations]);

  const selected = useMemo(
    () => organizations.find((org) => org.id === selectedId) ?? null,
    [organizations, selectedId],
  );

  // Guards against a stale response: switching organizations mid-load must not
  // let the previous organization's members overwrite the newly selected one.
  const latestRequestedOrg = useRef<string | null>(null);

  const loadDetail = useCallback(
    async (organizationId: string) => {
      latestRequestedOrg.current = organizationId;
      setLoadingDetail(true);
      setDetailError(null);
      setActionNotice(null);
      // Clear the previous organization's data so it cannot flash while the
      // new one loads.
      setMembers([]);
      setUnits([]);
      setTeams([]);
      setTeamMembers({});
      setRostersLoaded(false);
      try {
        const [memberList, unitList, teamList]: [MembershipList, OrgUnitList, TeamList] =
          await Promise.all([
            api.listMembers(organizationId),
            api.listOrgUnits(organizationId),
            api.listTeams(organizationId),
          ]);
        if (latestRequestedOrg.current !== organizationId) return;
        // Show the structure as soon as it arrives; roster reads follow, so a
        // slow or failing roster fetch cannot hide the units and teams.
        setMembers(memberList.items);
        setUnits(unitList.items);
        setTeams(teamList.items);
        // A failed roster read must not be rendered as an empty team: keep the
        // structure visible but say the rosters are unavailable.
        let rosterEntries: Array<readonly [string, TeamMembership[]]>;
        try {
          rosterEntries = await Promise.all(
            teamList.items.map(async (team) => {
              const roster = await api.listTeamMembers(organizationId, team.id);
              return [team.id, roster.items] as const;
            }),
          );
        } catch (error) {
          if (latestRequestedOrg.current !== organizationId) return;
          setDetailError(describe(error, "Could not load team rosters."));
          return;
        }
        if (latestRequestedOrg.current !== organizationId) return;
        setTeamMembers(Object.fromEntries(rosterEntries));
        setRostersLoaded(true);
      } catch (error) {
        if (latestRequestedOrg.current !== organizationId) return;
        setDetailError(describe(error, "Could not load this organization's details."));
      } finally {
        if (latestRequestedOrg.current === organizationId) setLoadingDetail(false);
      }
    },
    [api],
  );

  useEffect(() => {
    if (selected) void loadDetail(selected.id);
  }, [selected, loadDetail]);

  const canManageRoles = selected
    ? hasCapability(selected.caller_capabilities, "manage_roles")
    : false;
  const canManageMemberships = selected
    ? hasCapability(selected.caller_capabilities, "manage_memberships")
    : false;
  const canManageUnits = selected
    ? hasCapability(selected.caller_capabilities, "manage_units")
    : false;
  const canManageTeams = selected
    ? hasCapability(selected.caller_capabilities, "manage_teams")
    : false;
  const canViewAudit = selected
    ? hasCapability(selected.caller_capabilities, "view_audit")
    : false;
  // Export is a distinct capability the server does NOT imply from view_audit:
  // an auditor may read the trail but not walk off with a bulk extract. Gate the
  // button on the caller's own export_audit, not on canViewAudit.
  const canExportAudit = selected
    ? hasCapability(selected.caller_capabilities, "export_audit")
    : false;

  const onRoleChange = useCallback(
    async (membership: Membership, role: OrganizationRole) => {
      if (!selected) return;
      setActionError(null);
      try {
        const updated = await api.changeMemberRole(selected.id, membership.id, { role });
        setMembers((current) =>
          current.map((m) => (m.id === updated.id ? updated : m)),
        );
      } catch (error) {
        setActionError(describe(error, "Could not change that member's role."));
      }
    },
    [api, selected],
  );

  const onLifecycleAction = useCallback(
    async (membership: Membership, action: LifecycleAction) => {
      if (!selected) return;
      setActionError(null);
      try {
        const updated = await applyLifecycle(api, selected.id, membership.id, action);
        setMembers((current) =>
          current.map((m) => (m.id === updated.id ? updated : m)),
        );
      } catch (error) {
        setActionError(describe(error, "Could not update that member."));
      }
    },
    [api, selected],
  );

  const onManagerChange = useCallback(
    async (membership: Membership, managerUserId: string | null) => {
      if (!selected) return;
      setActionError(null);
      try {
        const updated = await api.setMemberManager(selected.id, membership.id, {
          manager_user_id: managerUserId,
        });
        setMembers((current) =>
          current.map((m) => (m.id === updated.id ? updated : m)),
        );
      } catch (error) {
        setActionError(describe(error, "Could not change that member's manager."));
      }
    },
    [api, selected],
  );

  // External identity links: reading and changing them needs
  // `manage_memberships`, and link/unlink are further bounded by the server's
  // rank guard (an admin cannot manage a more privileged account's logins).
  // These rethrow so the panel can show the failure beside the control the user
  // actually used, instead of only in the console-level banner.
  const onListIdentities = useCallback(
    async (membership: Membership) => {
      // Never return an empty list for a read that did not happen: an empty list
      // is a claim that the member has no linked logins.
      if (!selected) throw new Error("No organization is selected.");
      try {
        const list = await api.listMemberIdentities(selected.id, membership.user_id);
        return list.items;
      } catch (error) {
        setActionError(describe(error, "Could not load that member's identities."));
        throw error;
      }
    },
    [api, selected],
  );

  const onLinkIdentity = useCallback(
    async (membership: Membership, provider: string, subject: string) => {
      if (!selected) throw new Error("No organization is selected.");
      setActionError(null);
      try {
        return await api.linkMemberIdentity(selected.id, membership.user_id, {
          provider,
          subject,
        });
      } catch (error) {
        setActionError(describe(error, "Could not link that identity."));
        throw error;
      }
    },
    [api, selected],
  );

  const onLinkCacIdentity = useCallback(
    async (membership: Membership, edipi: string) => {
      if (!selected) throw new Error("No organization is selected.");
      setActionError(null);
      try {
        return await api.linkMemberCacIdentity(selected.id, membership.user_id, { edipi });
      } catch (error) {
        setActionError(describe(error, "Could not associate that CAC."));
        throw error;
      }
    },
    [api, selected],
  );

  const onUnlinkIdentity = useCallback(
    async (membership: Membership, identityId: string) => {
      if (!selected) throw new Error("No organization is selected.");
      setActionError(null);
      try {
        const result = await api.unlinkMemberIdentity(
          selected.id,
          membership.user_id,
          identityId,
        );
        return result.sessions_revoked;
      } catch (error) {
        setActionError(describe(error, "Could not unlink that identity."));
        throw error;
      }
    },
    [api, selected],
  );

  // These handlers surface the error *and rethrow*, so the calling form keeps
  // its input open instead of closing and discarding the user's draft.
  const onCreateUnit = useCallback(
    async (input: OrgUnitCreateInput) => {
      if (!selected) return;
      setActionError(null);
      try {
        const unit = await api.createOrgUnit(selected.id, input);
        setUnits((current) => [...current, unit]);
      } catch (error) {
        setActionError(describe(error, "Could not create that unit."));
        throw error;
      }
    },
    [api, selected],
  );

  const onMoveUnit = useCallback(
    async (unitId: string, parentId: string | null) => {
      if (!selected) return;
      setActionError(null);
      try {
        const updated = await api.moveOrgUnit(selected.id, unitId, { parent_id: parentId });
        setUnits((current) => current.map((u) => (u.id === updated.id ? updated : u)));
      } catch (error) {
        setActionError(describe(error, "Could not move that unit."));
      }
    },
    [api, selected],
  );

  const onCreateTeam = useCallback(
    async (input: TeamCreateInput) => {
      if (!selected) return;
      setActionError(null);
      try {
        const team = await api.createTeam(selected.id, input);
        setTeams((current) => [...current, team]);
        setTeamMembers((current) => ({ ...current, [team.id]: [] }));
      } catch (error) {
        setActionError(describe(error, "Could not create that team."));
        throw error;
      }
    },
    [api, selected],
  );

  const onRenameUnit = useCallback(
    async (unitId: string, input: OrgUnitRenameInput) => {
      if (!selected) return;
      setActionError(null);
      try {
        const updated = await api.renameOrgUnit(selected.id, unitId, input);
        setUnits((current) => current.map((u) => (u.id === updated.id ? updated : u)));
      } catch (error) {
        setActionError(describe(error, "Could not rename that unit."));
        throw error;
      }
    },
    [api, selected],
  );

  const onRenameTeam = useCallback(
    async (teamId: string, input: TeamRenameInput) => {
      if (!selected) return;
      setActionError(null);
      try {
        const updated = await api.renameTeam(selected.id, teamId, input);
        setTeams((current) => current.map((t) => (t.id === updated.id ? updated : t)));
      } catch (error) {
        setActionError(describe(error, "Could not rename that team."));
        throw error;
      }
    },
    [api, selected],
  );

  // Adding an existing user to the organization. Unlike the structure handlers
  // this one does not raise the console banner: the invite form is its only
  // caller and renders the failure beside the fields that caused it, so a banner
  // would say the same thing twice. It still rethrows, so the form keeps what
  // was typed.
  const onInviteMember = useCallback(
    async (input: MemberInviteInput) => {
      if (!selected) throw new Error("No organization is selected.");
      setActionNotice(null);
      const membership = await api.inviteMember(selected.id, input);
      setMembers((current) => [...current, membership]);
      setActionNotice(
        `Added ${userLabel(membership.user_id)} to the organization as ${
          ROLE_LABELS[membership.role]
        }.`,
      );
      return membership;
    },
    [api, selected, userLabel],
  );

  const loadInviteCandidates = useCallback(
    async () => collectInviteCandidates((query) => api.listUsers(query)),
    [api],
  );

  const onAddTeamMember = useCallback(
    async (teamId: string, userId: string, role: TeamRole) => {
      if (!selected) return;
      setActionError(null);
      try {
        const membership = await api.addTeamMember(selected.id, teamId, { user_id: userId, role });
        setTeamMembers((current) => ({
          ...current,
          [teamId]: [...(current[teamId] ?? []), membership],
        }));
      } catch (error) {
        setActionError(describe(error, "Could not add that member to the team."));
        throw error;
      }
    },
    [api, selected],
  );

  const onRemoveTeamMember = useCallback(
    async (teamId: string, userId: string) => {
      if (!selected) return;
      setActionError(null);
      try {
        await api.removeTeamMember(selected.id, teamId, userId);
        setTeamMembers((current) => ({
          ...current,
          [teamId]: (current[teamId] ?? []).filter((m) => m.user_id !== userId),
        }));
      } catch (error) {
        setActionError(describe(error, "Could not remove that member from the team."));
        throw error;
      }
    },
    [api, selected],
  );

  if (loadingOrgs) {
    return <p className="admin__loading">Loading organizations…</p>;
  }

  if (orgError) {
    return (
      <div className="admin">
        <Banner tone="error" onDismiss={() => setOrgError(null)}>
          {orgError}
        </Banner>
        <button type="button" className="button" onClick={() => void loadOrganizations()}>
          Try again
        </button>
      </div>
    );
  }

  if (organizations.length === 0) {
    return (
      <EmptyState title="No organizations">
        You are not a member of any organization yet. An organization administrator can invite
        you.
      </EmptyState>
    );
  }

  return (
    <div className="admin">
      <div className="admin__layout">
        <nav className="admin__orgs" aria-label="Organizations">
          <h2 className="admin__orgs-title">Organizations</h2>
          <ul className="admin__org-list">
            {organizations.map((org) => (
              <li key={org.id}>
                <button
                  type="button"
                  className={`admin__org${org.id === selectedId ? " admin__org--active" : ""}`}
                  aria-current={org.id === selectedId}
                  onClick={() => {
                    setSelectedId(org.id);
                    setTab("members");
                    setActionError(null);
                  }}
                >
                  <span className="admin__org-name">{org.name}</span>
                  <span className={`admin__status admin__status--${org.status}`}>
                    {organizationStatusLabel(org.status)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </nav>

        <section className="admin__detail" aria-live="polite">
          {selected ? (
            <>
              <header className="admin__detail-header">
                <div>
                  <h2 className="admin__detail-title">{selected.name}</h2>
                  <p className="admin__detail-sub">
                    {selected.slug} · Your role: {ROLE_LABELS[selected.caller_role]}
                  </p>
                </div>
                <div className="admin__tabs" role="tablist" aria-label="Administration sections">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={tab === "members"}
                    className={`admin__tab${tab === "members" ? " admin__tab--active" : ""}`}
                    onClick={() => setTab("members")}
                  >
                    Members
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={tab === "structure"}
                    className={`admin__tab${tab === "structure" ? " admin__tab--active" : ""}`}
                    onClick={() => setTab("structure")}
                  >
                    Structure
                  </button>
                  {canViewAudit ? (
                    <button
                      type="button"
                      role="tab"
                      aria-selected={tab === "audit"}
                      className={`admin__tab${tab === "audit" ? " admin__tab--active" : ""}`}
                      onClick={() => setTab("audit")}
                    >
                      Audit log
                    </button>
                  ) : null}
                </div>
              </header>

              {detailError ? (
                <Banner tone="error" onDismiss={() => setDetailError(null)}>
                  {detailError}
                </Banner>
              ) : null}
              {actionError ? (
                <Banner tone="error" onDismiss={() => setActionError(null)}>
                  {actionError}
                </Banner>
              ) : null}
              {actionNotice ? (
                <Banner tone="notice" onDismiss={() => setActionNotice(null)}>
                  {actionNotice}
                </Banner>
              ) : null}

              {loadingDetail ? (
                <p className="admin__loading">Loading details…</p>
              ) : tab === "members" ? (
                <AdminMembers
                  members={members}
                  callerRole={selected.caller_role}
                  currentUserId={currentUserId}
                  canManageRoles={canManageRoles}
                  canManageMemberships={canManageMemberships}
                  userLabel={userLabel}
                  onRoleChange={onRoleChange}
                  onLifecycleAction={onLifecycleAction}
                  onManagerChange={onManagerChange}
                  onListIdentities={onListIdentities}
                  onLinkIdentity={onLinkIdentity}
                  onLinkCacIdentity={onLinkCacIdentity}
                  cacEnabled={cacEnabled}
                  onUnlinkIdentity={onUnlinkIdentity}
                  onInviteMember={onInviteMember}
                  loadInviteCandidates={loadInviteCandidates}
                />
              ) : tab === "structure" ? (
                <AdminOrgChart
                  units={units}
                  teams={teams}
                  teamMembers={teamMembers}
                  rostersLoaded={rostersLoaded}
                  members={members}
                  userLabel={userLabel}
                  canManageUnits={canManageUnits}
                  canManageTeams={canManageTeams}
                  onCreateUnit={onCreateUnit}
                  onMoveUnit={onMoveUnit}
                  onRenameUnit={onRenameUnit}
                  onCreateTeam={onCreateTeam}
                  onRenameTeam={onRenameTeam}
                  onAddTeamMember={onAddTeamMember}
                  onRemoveTeamMember={onRemoveTeamMember}
                />
              ) : (
                <AdminAuditLog
                  api={api}
                  organizationId={selected.id}
                  userLabel={userLabel}
                  canExport={canExportAudit}
                />
              )}
            </>
          ) : (
            <EmptyState title="Select an organization">
              Choose an organization to view its members and structure.
            </EmptyState>
          )}
        </section>
      </div>
    </div>
  );
}

function describe(error: unknown, fallback: string): string {
  if (error instanceof ApiError) {
    if (error.status === 403) return "You do not have permission to do that.";
    if (error.status === 404) return "That organization is no longer available to you.";
    // Everything else (e.g. a 422 rejected state change such as removing the
    // last administrator) is best explained by the server's own message.
    return error.message;
  }
  return fallback;
}

/** Dispatch a lifecycle action to the matching API method. */
function applyLifecycle(
  api: NotesApi,
  organizationId: string,
  membershipId: string,
  action: LifecycleAction,
): Promise<Membership> {
  switch (action) {
    case "suspend":
      return api.suspendMember(organizationId, membershipId);
    case "reactivate":
      return api.reactivateMember(organizationId, membershipId);
    case "deprovision":
      return api.deprovisionMember(organizationId, membershipId);
  }
}
