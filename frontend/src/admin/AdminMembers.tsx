import { useState } from "react";

import type { Membership, OrganizationRole } from "../api/types";
import { EmptyState } from "../components/EmptyState";
import {
  assignableRoles,
  isDeprovisioned,
  membershipStatusLabel,
  ROLE_LABELS,
} from "./helpers";

interface AdminMembersProps {
  members: Membership[];
  /** The caller's own role in this organization. */
  callerRole: OrganizationRole;
  currentUserId: string | null;
  /** Whether the caller holds `manage_roles`; gates the role controls. */
  canManageRoles: boolean;
  userLabel: (userId: string) => string;
  onRoleChange: (membership: Membership, role: OrganizationRole) => Promise<void>;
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
  userLabel,
  onRoleChange,
}: AdminMembersProps) {
  const [pendingId, setPendingId] = useState<string | null>(null);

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
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
