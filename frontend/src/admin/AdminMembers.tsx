import { Fragment, useState } from "react";

import type {
  ExternalIdentity,
  MemberInviteInput,
  Membership,
  OrganizationRole,
} from "../api/types";
import { EmptyState } from "../components/EmptyState";
import {
  assignableRoles,
  canManageIdentityLinks,
  isDeprovisioned,
  LIFECYCLE_LABELS,
  lifecycleActions,
  membershipStatusLabel,
  ROLE_LABELS,
  type InviteCandidates,
  type LifecycleAction,
} from "./helpers";
import { InviteMemberForm } from "./InviteMemberForm";
import { MemberIdentitiesPanel } from "./MemberIdentities";

interface AdminMembersProps {
  members: Membership[];
  /** The caller's own role in this organization. */
  callerRole: OrganizationRole;
  currentUserId: string | null;
  /** Whether the caller holds `manage_roles`; gates the role controls. */
  canManageRoles: boolean;
  /** Whether the caller holds `manage_memberships`; gates lifecycle controls. */
  canManageMemberships: boolean;
  userLabel: (userId: string) => string;
  onRoleChange: (membership: Membership, role: OrganizationRole) => Promise<void>;
  onLifecycleAction: (membership: Membership, action: LifecycleAction) => Promise<void>;
  /** Set or clear a member's reporting line. `manage_memberships`. */
  onManagerChange: (membership: Membership, managerUserId: string | null) => Promise<void>;
  /** Read a member's linked IdP identities. `manage_memberships`. */
  onListIdentities?: (member: Membership) => Promise<ExternalIdentity[]>;
  /** Link an IdP identity to a member. `manage_memberships`, no rank gap. */
  onLinkIdentity?: (
    member: Membership,
    provider: string,
    subject: string,
  ) => Promise<ExternalIdentity>;
  /** Associate a CAC with a member by EDIPI. `manage_memberships`, no rank gap. */
  onLinkCacIdentity?:
    | ((member: Membership, edipi: string) => Promise<ExternalIdentity>)
    | undefined;
  /** Whether CAC is configured, so the EDIPI association form is offered. */
  cacEnabled?: boolean | undefined;
  /** Unlink an identity, returning the sessions revoked. */
  onUnlinkIdentity?: (member: Membership, identityId: string) => Promise<number>;
  /** Add an existing user to the organization. `manage_memberships`. */
  onInviteMember?: (input: MemberInviteInput) => Promise<Membership>;
  /** Every account the caller may invite, for the invite candidate picker. */
  loadInviteCandidates?: () => Promise<InviteCandidates>;
}

/**
 * The member directory.
 *
 * A caller without `manage_roles` sees the same roster but with the role shown
 * as static text and no selector — the console does not present a control that
 * the server would reject. The list of *assignable* roles is bounded by the
 * caller's own rank so an administrator is never offered "Owner".
 */
export function AdminMembers({
  members,
  callerRole,
  currentUserId,
  canManageRoles,
  canManageMemberships,
  userLabel,
  onRoleChange,
  onLifecycleAction,
  onManagerChange,
  onListIdentities,
  onLinkIdentity,
  onLinkCacIdentity,
  cacEnabled = false,
  onUnlinkIdentity,
  onInviteMember,
  loadInviteCandidates,
}: AdminMembersProps) {
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [pendingActionId, setPendingActionId] = useState<string | null>(null);
  const [pendingManagerId, setPendingManagerId] = useState<string | null>(null);
  const [expandedUserId, setExpandedUserId] = useState<string | null>(null);
  const [inviteOpen, setInviteOpen] = useState(false);
  const identitiesAvailable = Boolean(
    onListIdentities && onLinkIdentity && onUnlinkIdentity,
  );
  // Inviting is a membership write, so it follows manage_memberships exactly as
  // the lifecycle actions do.
  const canInvite = Boolean(
    canManageMemberships && onInviteMember && loadInviteCandidates,
  );

  const inviteForm =
    inviteOpen && canInvite && onInviteMember && loadInviteCandidates ? (
      <InviteMemberForm
        members={members}
        callerRole={callerRole}
        userLabel={userLabel}
        // The caller's identity, not a wrapper: the form re-walks the roster
        // whenever this function's identity changes, so a fresh arrow on every
        // parent render would re-issue the whole paged walk.
        loadCandidates={loadInviteCandidates}
        invite={(input) => onInviteMember(input)}
        onInvited={() => setInviteOpen(false)}
        onCancel={() => setInviteOpen(false)}
      />
    ) : null;

  const inviteToolbar = canInvite ? (
    <div className="admin__roster-toolbar">
      <button
        type="button"
        className="button"
        aria-expanded={inviteOpen}
        onClick={() => setInviteOpen((open) => !open)}
      >
        {inviteOpen ? "Close" : "Add member"}
      </button>
    </div>
  ) : null;

  if (members.length === 0) {
    return (
      <>
        {inviteToolbar}
        {inviteForm}
        <EmptyState title="No members">
          This organization has no members yet.
        </EmptyState>
      </>
    );
  }

  const options = assignableRoles(callerRole);
  // Only active members of this organization may be a manager (server rule).
  const managerCandidates = members.filter((m) => m.status === "active");

  return (
    <>
      {inviteToolbar}
      {inviteForm}
      <table className="admin__table">
        <thead>
          <tr>
            <th scope="col">Member</th>
            <th scope="col">Role</th>
            <th scope="col">Status</th>
            <th scope="col">Reports to</th>
            <th scope="col">Actions</th>
          </tr>
        </thead>
        <tbody>
          {members.map((member) => {
            const isSelf = member.user_id === currentUserId;
            const deprovisioned = isDeprovisioned(member.status);
            // A role change on a deprovisioned member is meaningless, and the
            // caller cannot change their own role through this roster.
            const editable = canManageRoles && !isSelf && !deprovisioned;
            const busy = pendingId === member.id;
            // Lifecycle actions never apply to the caller's own row; otherwise
            // they follow the membership state and the caller's capability.
            const actions = canManageMemberships && !isSelf ? lifecycleActions(member.status) : [];
            const actionBusy = pendingActionId === member.id;
            const expanded = expandedUserId === member.user_id;
            return (
              <Fragment key={member.id}>
                <tr className="admin__row">
                <td>
                  <span className="admin__member-name">{userLabel(member.user_id)}</span>
                  {member.title ? (
                    <span className="admin__member-title">{member.title}</span>
                  ) : null}
                  {isSelf ? <span className="admin__badge">You</span> : null}
                </td>
                <td>
                  {editable ? (
                    <select
                      className="admin__select"
                      aria-label={`Role for ${userLabel(member.user_id)}`}
                      value={member.role}
                      disabled={busy}
                      onChange={(event) => {
                        const role = event.target.value as OrganizationRole;
                        if (role === member.role) return;
                        setPendingId(member.id);
                        void onRoleChange(member, role).finally(() => setPendingId(null));
                      }}
                    >
                      {options.map((role) => (
                        <option key={role} value={role}>
                          {ROLE_LABELS[role]}
                        </option>
                      ))}
                    </select>
                  ) : (
                    <span className="admin__role-static">{ROLE_LABELS[member.role]}</span>
                  )}
                </td>
                <td>
                  <span className={`admin__status admin__status--${member.status}`}>
                    {membershipStatusLabel(member.status)}
                  </span>
                </td>
                <td>
                  <ManagerCell
                    member={member}
                    candidates={managerCandidates.filter((m) => m.user_id !== member.user_id)}
                    editable={canManageMemberships && !isSelf && !deprovisioned}
                    busy={pendingManagerId === member.id}
                    userLabel={userLabel}
                    onChange={(managerUserId) => {
                      setPendingManagerId(member.id);
                      void onManagerChange(member, managerUserId).finally(() =>
                        setPendingManagerId(null),
                      );
                    }}
                  />
                </td>
                <td>
                  <div className="admin__actions">
                    {actions.map((action) => {
                      // Deprovisioning is terminal, so it needs an explicit
                      // confirmation; suspend/reactivate are reversible.
                      const confirmText =
                        action === "deprovision"
                          ? `Deprovision ${userLabel(member.user_id)}? This cannot be undone.`
                          : null;
                      return (
                        <button
                          key={action}
                          type="button"
                          className={`button admin__action admin__action--${action}`}
                          disabled={actionBusy || busy}
                          onClick={() => {
                            if (confirmText && !window.confirm(confirmText)) return;
                            setPendingActionId(member.id);
                            void onLifecycleAction(member, action).finally(() =>
                              setPendingActionId(null),
                            );
                          }}
                        >
                          {LIFECYCLE_LABELS[action]}
                        </button>
                      );
                    })}
                    {actions.length === 0 ? <span className="admin__muted">—</span> : null}
                    {canManageMemberships && identitiesAvailable ? (
                      <button
                        type="button"
                        className="button admin__action"
                        aria-expanded={expanded}
                        aria-label={`Identities for ${userLabel(member.user_id)}`}
                        onClick={() =>
                          setExpandedUserId(expanded ? null : member.user_id)
                        }
                      >
                        {expanded ? "Hide identities" : "Identities"}
                      </button>
                    ) : null}
                  </div>
                </td>
                </tr>
                {expanded && onListIdentities && onLinkIdentity && onUnlinkIdentity ? (
                  <tr className="admin__row-detail">
                    <td colSpan={5}>
                      <MemberIdentitiesPanel
                        member={member}
                        userLabel={userLabel}
                        canEdit={canManageIdentityLinks(callerRole, member.role)}
                        load={onListIdentities}
                        link={onLinkIdentity}
                        linkCac={onLinkCacIdentity}
                        cacEnabled={cacEnabled}
                        unlink={onUnlinkIdentity}
                      />
                    </td>
                  </tr>
                ) : null}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </>
  );
}

interface ManagerCellProps {
  member: Membership;
  candidates: Membership[];
  editable: boolean;
  busy: boolean;
  userLabel: (userId: string) => string;
  onChange: (managerUserId: string | null) => void;
}

/**
 * A member's reporting line. The select is only offered to a caller who may
 * manage memberships; everyone else sees the current manager (or "—") as text.
 * Clearing the line sends `null`, which the server treats as "remove manager".
 */
function ManagerCell({ member, candidates, editable, busy, userLabel, onChange }: ManagerCellProps) {
  if (!editable) {
    return member.manager_user_id ? (
      <span className="admin__manager-static">{userLabel(member.manager_user_id)}</span>
    ) : (
      <span className="admin__muted">—</span>
    );
  }
  const current = member.manager_user_id;
  // A manager who is no longer active is not a valid *choice*, but the current
  // line must still be shown, or the control would silently read "None" and
  // misrepresent who the member actually reports to.
  const orphanedManager =
    current !== null && !candidates.some((c) => c.user_id === current) ? current : null;
  return (
    <select
      className="admin__select"
      aria-label={`Manager for ${userLabel(member.user_id)}`}
      value={current ?? ""}
      disabled={busy}
      onChange={(event) => {
        const value = event.target.value;
        const next = value === "" ? null : value;
        if (next === current) return;
        onChange(next);
      }}
    >
      <option value="">— None —</option>
      {orphanedManager ? (
        <option value={orphanedManager}>{userLabel(orphanedManager)} (inactive)</option>
      ) : null}
      {candidates.map((candidate) => (
        <option key={candidate.user_id} value={candidate.user_id}>
          {userLabel(candidate.user_id)}
        </option>
      ))}
    </select>
  );
}
