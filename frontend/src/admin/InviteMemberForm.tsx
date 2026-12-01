import { useEffect, useState } from "react";

import type { MemberInviteInput, Membership, OrganizationRole } from "../api/types";
import { MEMBER_TITLE_MAX_LENGTH } from "../api/types";
import { assignableRoles, ROLE_LABELS, type InviteCandidates } from "./helpers";

interface InviteMemberFormProps {
  /** The current roster: an existing member is not an invite candidate. */
  members: Membership[];
  /** The caller's own role, which bounds the roles on offer. */
  callerRole: OrganizationRole;
  userLabel: (userId: string) => string;
  /** The accounts the caller may invite, walked page by page. */
  loadCandidates: () => Promise<InviteCandidates>;
  invite: (input: MemberInviteInput) => Promise<Membership>;
  onInvited: (membership: Membership) => void;
  onCancel: () => void;
}

/**
 * Invite an existing user into the organization.
 *
 * The server adds a user who already has an account; nothing here creates one or
 * sends mail, and the copy says so rather than promising an invitation email.
 *
 * Two lists are bounded by server rules rather than by taste:
 * - the role select offers only roles at or below the caller's own rank, because
 *   the server refuses anything above it;
 * - the manager select offers only active members, because the server refuses a
 *   manager who is not in the organization.
 */
export function InviteMemberForm({
  members,
  callerRole,
  userLabel,
  loadCandidates,
  invite,
  onInvited,
  onCancel,
}: InviteMemberFormProps) {
  const [candidates, setCandidates] = useState<InviteCandidates | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [userId, setUserId] = useState("");
  const [role, setRole] = useState<OrganizationRole>("org_member");
  const [title, setTitle] = useState("");
  const [managerId, setManagerId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    loadCandidates()
      .then((loaded) => {
        if (!cancelled) setCandidates(loaded);
      })
      .catch((cause: unknown) => {
        if (cancelled) return;
        // Unknown is not empty: say the list failed rather than showing "no one
        // to invite" to an administrator looking at an empty select.
        setCandidates(null);
        setLoadError(cause instanceof Error ? cause.message : "Could not load users.");
      });
    return () => {
      cancelled = true;
    };
  }, [loadCandidates]);

  const roles = assignableRoles(callerRole);
  const memberIds = new Set(members.map((member) => member.user_id));
  const invitable = (candidates?.items ?? []).filter((user) => !memberIds.has(user.id));
  // A truncated walk means the "everyone is already a member" line would be a
  // claim about accounts this console never saw, so it needs a complete list.
  const truncated = candidates !== null && !candidates.complete;
  const managers = members.filter((member) => member.status === "active");

  const onSubmit = () => {
    if (!userId) return;
    setBusy(true);
    setError(null);
    const input: MemberInviteInput = { user_id: userId, role };
    const trimmedTitle = title.trim();
    if (trimmedTitle) input.title = trimmedTitle;
    if (managerId) input.manager_user_id = managerId;
    void invite(input)
      .then((membership) => {
        setUserId("");
        setTitle("");
        setManagerId("");
        onInvited(membership);
      })
      .catch((cause: unknown) => {
        setError(cause instanceof Error ? cause.message : "Could not add that member.");
      })
      .finally(() => setBusy(false));
  };

  return (
    <form
      className="admin__invite"
      aria-label="Invite a member"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit();
      }}
    >
      <p className="admin__invite-title">
        Add an existing user to this organization
        <span className="admin__muted"> It does not create an account.</span>
      </p>

      {loadError ? (
        <p className="admin__error" role="alert">
          Could not load users: {loadError}
        </p>
      ) : candidates === null ? (
        <p className="admin__muted">Loading users…</p>
      ) : invitable.length === 0 && !truncated ? (
        <p className="admin__muted">Every user on the platform is already a member.</p>
      ) : (
        <div className="admin__invite-fields">
          {truncated ? (
            <p className="admin__muted">
              Showing the first {candidates.items.length} accounts — the list is
              capped, so an account missing here may still exist.
            </p>
          ) : null}
          <label className="admin__invite-field">
            <span>User</span>
            <select
              className="admin__input"
              aria-label="User to invite"
              value={userId}
              disabled={busy}
              onChange={(event) => setUserId(event.target.value)}
            >
              <option value="">Select a user…</option>
              {invitable.map((user) => (
                <option key={user.id} value={user.id}>
                  {`${user.display_name} (${user.email})`}
                </option>
              ))}
            </select>
          </label>

          <label className="admin__invite-field">
            <span>Role</span>
            <select
              className="admin__input"
              aria-label="Role for the new member"
              value={role}
              disabled={busy}
              onChange={(event) => setRole(event.target.value as OrganizationRole)}
            >
              {roles.map((option) => (
                <option key={option} value={option}>
                  {ROLE_LABELS[option]}
                </option>
              ))}
            </select>
          </label>

          <label className="admin__invite-field">
            <span>Title (optional)</span>
            <input
              className="admin__input"
              aria-label="Title for the new member"
              placeholder="e.g. Staff Engineer"
              value={title}
              maxLength={MEMBER_TITLE_MAX_LENGTH}
              disabled={busy}
              onChange={(event) => setTitle(event.target.value)}
            />
          </label>

          <label className="admin__invite-field">
            <span>Reports to (optional)</span>
            <select
              className="admin__input"
              aria-label="Manager for the new member"
              value={managerId}
              disabled={busy}
              onChange={(event) => setManagerId(event.target.value)}
            >
              <option value="">No manager</option>
              {managers.map((member) => (
                <option key={member.id} value={member.user_id}>
                  {userLabel(member.user_id)}
                </option>
              ))}
            </select>
          </label>
        </div>
      )}

      {error ? (
        <p className="admin__error" role="alert">
          {error}
        </p>
      ) : null}

      <div className="admin__invite-actions">
        <button type="submit" className="button" disabled={busy || !userId}>
          Add to organization
        </button>
        <button
          type="button"
          className="button button--ghost"
          disabled={busy}
          onClick={onCancel}
        >
          Cancel
        </button>
      </div>
    </form>
  );
}
