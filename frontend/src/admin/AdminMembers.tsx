import { useState } from "react";

import type { Membership, OrganizationRole } from "../api/types";
import { EmptyState } from "../components/EmptyState";
import {
  assignableRoles,
  isDeprovisioned,
  LIFECYCLE_LABELS,
  lifecycleActions,
  membershipStatusLabel,
  ROLE_LABELS,
  type LifecycleAction,
} from "./helpers";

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
}: AdminMembersProps) {
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [pendingActionId, setPendingActionId] = useState<string | null>(null);

  if (members.length === 0) {
    return (
      <EmptyState title="No members">
        This organization has no members yet.
      </EmptyState>
    );
  }

  const options = assignableRoles(callerRole);

  return (
    <table className="admin__table">
      <thead>
        <tr>
          <th scope="col">Member</th>
          <th scope="col">Role</th>
          <th scope="col">Status</th>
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
          return (
            <tr key={member.id} className="admin__row">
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
                </div>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
