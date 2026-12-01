/**
 * Pure presentation helpers for the admin console.
 *
 * No React, no DOM, no fetching — exactly like `board/layout.ts`, so the
 * decision rules that matter (which roles may be offered, how a status reads)
 * are unit-testable in isolation and cannot drift into the components.
 */

import type {
  Agent,
  AgentCapability,
  ApprovalRequest,
  ApprovalStatus,
  AuditAction,
  AuditResult,
  MembershipStatus,
  OrganizationRole,
  OrganizationStatus,
  OrgCapability,
  OrgUnitType,
  User,
  UserList,
  UserListQuery,
} from "../api/types";
import { SENSITIVE_AGENT_CAPABILITIES } from "../api/types";
import { ApiError } from "../api/errors";

/** Administrative rank, mirroring `OrganizationRole.rank` on the server. */
const ROLE_RANK: Record<OrganizationRole, number> = {
  org_member: 1,
  org_auditor: 2,
  org_security_admin: 3,
  org_admin: 4,
  org_owner: 5,
};

/** Human labels, in a fixed display order (most privileged first). */
export const ROLE_LABELS: Record<OrganizationRole, string> = {
  org_owner: "Owner",
  org_admin: "Administrator",
  org_security_admin: "Security admin",
  org_auditor: "Auditor",
  org_member: "Member",
};

export const ROLE_ORDER: OrganizationRole[] = [
  "org_owner",
  "org_admin",
  "org_security_admin",
  "org_auditor",
  "org_member",
];

/**
 * Roles an actor may assign to someone else.
 *
 * The server refuses to let anyone assign a role above their own, so the
 * console offers only roles at or below the actor's rank. This is a *display*
 * convenience, not the enforcement — the server still decides. It exists so the
 * UI never invites an action that is guaranteed to fail.
 */
export function assignableRoles(actorRole: OrganizationRole): OrganizationRole[] {
  const ceiling = ROLE_RANK[actorRole];
  return ROLE_ORDER.filter((role) => ROLE_RANK[role] <= ceiling);
}

/** Whether the actor holds a capability (the console's gating unit). */
export function hasCapability(
  capabilities: readonly OrgCapability[],
  capability: OrgCapability,
): boolean {
  return capabilities.includes(capability);
}

/**
 * Whether an actor may link or unlink an external identity for a target member.
 *
 * Linking is a takeover route, so the server refuses to manage the links of an
 * account whose role outranks the actor's (`403`). The console applies the same
 * rank test so it never offers the control that would be refused. Reading a
 * member's links has no rank guard: `manage_memberships` alone is enough.
 */
export function canManageIdentityLinks(
  actorRole: OrganizationRole,
  targetRole: OrganizationRole,
): boolean {
  return ROLE_RANK[targetRole] <= ROLE_RANK[actorRole];
}

/** A short, human status label for an organization. */
export function organizationStatusLabel(status: OrganizationStatus): string {
  switch (status) {
    case "active":
      return "Active";
    case "suspended":
      return "Suspended";
    case "archived":
      return "Archived";
  }
}

/** A short, human status label for a membership. */
export function membershipStatusLabel(status: MembershipStatus): string {
  switch (status) {
    case "active":
      return "Active";
    case "suspended":
      return "Suspended";
    case "deprovisioned":
      return "Deprovisioned";
  }
}

/** True when a membership is in a terminal, no-access state. */
export function isDeprovisioned(status: MembershipStatus): boolean {
  return status === "deprovisioned";
}

/** A membership lifecycle action the console can offer. */
export type LifecycleAction = "suspend" | "reactivate" | "deprovision";

/**
 * The lifecycle actions that make sense for a membership in a given state.
 *
 * Mirrors the server's domain transitions (`OrganizationMembership`):
 * - `active` → may be suspended or deprovisioned;
 * - `suspended` → may be reactivated or deprovisioned;
 * - `deprovisioned` → terminal, no action is offered (reactivate would be a
 *   rejected state change, so the console does not present it).
 *
 * The caller's capability is applied separately by the component, so this
 * function answers only "what transitions does the *state* permit".
 */
export function lifecycleActions(status: MembershipStatus): LifecycleAction[] {
  switch (status) {
    case "active":
      return ["suspend", "deprovision"];
    case "suspended":
      return ["reactivate", "deprovision"];
    case "deprovisioned":
      return [];
  }
}

/** Human label for a lifecycle action button. */
export const LIFECYCLE_LABELS: Record<LifecycleAction, string> = {
  suspend: "Suspend",
  reactivate: "Reactivate",
  deprovision: "Deprovision",
};

/** The unit types the console offers when creating a unit, with labels. */
export const UNIT_TYPE_LABELS: Record<OrgUnitType, string> = {
  division: "Division",
  department: "Department",
  branch: "Branch",
  program: "Program",
};

export const UNIT_TYPE_ORDER: OrgUnitType[] = [
  "division",
  "department",
  "branch",
  "program",
];

/** Human labels for every audit action, in the same dotted form the API uses. */
export const AUDIT_ACTION_LABELS: Record<AuditAction, string> = {
  "organization.created": "Organization created",
  "organization.updated": "Organization updated",
  "unit.created": "Unit created",
  "unit.moved": "Unit moved",
  "unit.renamed": "Unit renamed",
  "team.created": "Team created",
  "team.renamed": "Team renamed",
  "team_member.added": "Team member added",
  "team_member.removed": "Team member removed",
  "member.invited": "Member invited",
  "member.role_changed": "Member role changed",
  "member.manager_changed": "Member manager changed",
  "member.suspended": "Member suspended",
  "member.reactivated": "Member reactivated",
  "member.deprovisioned": "Member deprovisioned",
  "audit.exported": "Audit trail exported",
};

/**
 * The actions the console offers as a filter, in a stable display order.
 *
 * Derived from the label map rather than hand-listed, so a new `AuditAction`
 * cannot be silently missing from the filter. The map is typed as a `Record`
 * over the union, so adding an action without a label is already a compile
 * error; deriving the list keeps the filter in step with that map.
 */
export const AUDIT_ACTION_ORDER: AuditAction[] = Object.keys(
  AUDIT_ACTION_LABELS,
) as AuditAction[];

/** Human label for an audit outcome. */
export const AUDIT_RESULT_LABELS: Record<AuditResult, string> = {
  success: "Success",
  denied: "Denied",
};

/**
 * Render an event's `metadata` map as a compact, human-readable suffix.
 *
 * The map is action-specific (e.g. `{previous_role: "org_member"}`). Keys are
 * de-snake-cased for display and the pairs joined with `, `; an empty map
 * yields the empty string so the caller can render nothing. Values are shown
 * verbatim — the server guarantees this map holds no note content or secrets.
 */
export function describeMetadata(metadata: Record<string, string>): string {
  return Object.entries(metadata)
    .map(([key, value]) => `${key.replace(/_/g, " ")}: ${value}`)
    .join(", ");
}


// -- agent approvals ------------------------------------------------------

/** Human labels for each approval state, in the order a queue reads them. */
export const APPROVAL_STATUS_LABELS: Record<ApprovalStatus, string> = {
  pending: "Pending",
  approved: "Approved",
  denied: "Denied",
  revoked: "Revoked",
  expired: "Expired",
};

export const APPROVAL_STATUS_ORDER: ApprovalStatus[] = [
  "pending",
  "approved",
  "denied",
  "revoked",
  "expired",
];

/** Human labels for the capabilities an approval can gate. */
export const AGENT_CAPABILITY_LABELS: Record<AgentCapability, string> = {
  search_notes: "Search notes",
  read_note: "Read a note",
  create_note: "Create a note",
  update_note: "Update a note",
  append_to_note: "Append to a note",
  list_shared_notes: "List shared notes",
  list_teams: "List teams",
  share_note: "Share a note",
  revoke_share: "Revoke a share",
  delete_note: "Delete a note",
  org_search: "Organization-wide search",
};

/**
 * Whether an approval is a two-person request still awaiting its second
 * signature.
 *
 * The server does not send `required_approvals`, but the aggregate's behaviour
 * is unambiguous: a two-signature request keeps `status: "pending"` after the
 * first signature (one signature is a partial approval, not an approval) while
 * setting `decided_by_user_id`. A one-signature request that has any decision
 * is `approved`/`denied`, never still pending. So "pending AND already decided
 * by someone" can only mean "one of two signatures is in" — see
 * `domain/agent/entities.py::ApprovalRequest.approve`.
 */
export function isAwaitingSecondSignature(approval: ApprovalRequest): boolean {
  return approval.status === "pending" && approval.decided_by_user_id !== null;
}

/**
 * A one-line description of what still has to happen, for the queue and the
 * detail panel. Distinguishes the states a reviewer must not confuse: a request
 * nobody has signed, one half-signed by a first approver, and a finished one.
 */
export function approvalProgressLabel(approval: ApprovalRequest): string {
  if (isAwaitingSecondSignature(approval)) {
    return "Awaiting a second approver";
  }
  switch (approval.status) {
    case "pending":
      return "Awaiting a decision";
    case "approved":
      return approval.consumed_at ? "Approved and used" : "Approved";
    case "denied":
      return "Denied";
    case "revoked":
      return "Revoked before use";
    case "expired":
      return "Expired";
  }
}

/**
 * Whether the UI should offer Approve/Deny for this approval to the given caller.
 *
 * This is a *display* decision only — the server is the enforcement point and
 * refuses an ineligible decision regardless. The rule mirrors the server's:
 * - a pending request nobody has signed, or a one-signature request, is decidable
 *   by the owner (the caller who can see the agent at all);
 * - a half-signed two-person request is decidable by a *different* human, which
 *   the client cannot verify (it never sees other users' capabilities), so the
 *   UI offers it and lets the server refuse a wrong second signature.
 *
 * A decided/revoked/expired/consumed request offers nothing.
 */
export function canDecide(approval: ApprovalRequest): boolean {
  return approval.status === "pending";
}

/**
 * Whether the UI should offer Revoke. Only a granted-but-unspent approval is
 * revocable; a pending request is denied instead, and a spent one is history.
 */
export function canRevoke(approval: ApprovalRequest): boolean {
  return approval.status === "approved" && approval.consumed_at === null;
}

/**
 * The sensitive capabilities an agent holds and may therefore request approval
 * for. Opening a request for anything else is refused by the server (the agent
 * does not hold the capability, or the capability is not sensitive), so the form
 * offers exactly this intersection.
 */
export function openableCapabilities(agent: Agent): AgentCapability[] {
  return SENSITIVE_AGENT_CAPABILITIES.filter((cap) => agent.capabilities.includes(cap));
}

/**
 * Resolve which capability the open-request form is actually on, given the
 * caller's current selection and the agent's openable set.
 *
 * This exists so the `<select>` and the submit handler cannot disagree. The
 * select shows `options[0]` when the current selection is not openable, so the
 * submit path must resolve the *same* value — otherwise a form displaying "Share
 * a note" submits `delete_note` and the server refuses it with a 422 the reviewer
 * cannot reconcile with what they saw. Returns `null` when the agent has no
 * sensitive capability to request.
 */
export function resolveOpenCapability(
  agent: Agent,
  selected: AgentCapability,
): AgentCapability | null {
  const options = openableCapabilities(agent);
  const first = options[0];
  if (first === undefined) return null;
  return options.includes(selected) ? selected : first;
}

/** The server's `MAX_PAGE_SIZE`, so one invite page is the largest window allowed. */
export const INVITE_CANDIDATE_PAGE_SIZE = 100;

/** Bound on pages walked while collecting invite candidates (1000 accounts). */
export const INVITE_CANDIDATE_MAX_PAGES = 10;

export interface InviteCandidates {
  items: User[];
  /** False when the walk stopped at the page cap, so `items` is only a prefix. */
  complete: boolean;
}

/**
 * Collect every account the caller may invite, page by page.
 *
 * `GET /users` is paged and its default window (20) is smaller than a tenant's
 * roster, so one request would silently hide the 21st account — and a picker
 * that then said "everyone is already a member" would be claiming something it
 * cannot know. The walk stops when the server's `total` is reached, or at
 * `INVITE_CANDIDATE_MAX_PAGES`; in the latter case `complete` is false and the
 * form says the list is a prefix instead of implying it is whole.
 *
 * An account registered between two requests shifts the window forward, so the
 * same account can arrive on two pages; it is kept once (a repeated id is a
 * duplicate `<option>` and a duplicate React key). The offset advances by rows
 * *consumed*, never by rows kept, or a de-duplicated row would rewind the walk.
 *
 * The 100-account page size is the *default* deployment's maximum; both page
 * bounds come from configuration, so the walk adopts whatever window the server
 * actually serves and falls back to its default window if a request is refused
 * as too large. A picker that only worked at one configured maximum would fail
 * closed on any deployment that lowered it.
 */
export async function collectInviteCandidates(
  fetchPage: (query: UserListQuery) => Promise<UserList>,
): Promise<InviteCandidates> {
  const items: User[] = [];
  const seen = new Set<string>();
  let consumed = 0;
  /** The window to ask for; `undefined` means "let the server choose". */
  let windowSize: number | undefined = INVITE_CANDIDATE_PAGE_SIZE;

  for (let page = 0; page < INVITE_CANDIDATE_MAX_PAGES; page += 1) {
    let result: UserList;
    try {
      result = await fetchPage(
        windowSize === undefined ? { offset: consumed } : { limit: windowSize, offset: consumed },
      );
    } catch (cause) {
      // A window above the server's configured maximum is refused; ask again
      // without one, and stop asking for one for the rest of the walk.
      if (page > 0 || windowSize === undefined || !isRefusedWindow(cause)) throw cause;
      windowSize = undefined;
      result = await fetchPage({ offset: consumed });
    }
    // Trust the window the server reports, not the one requested: it may clamp.
    if (windowSize !== undefined && result.meta.limit > 0) windowSize = result.meta.limit;
    consumed += result.items.length;
    for (const user of result.items) {
      if (seen.has(user.id)) continue;
      seen.add(user.id);
      items.push(user);
    }
    if (result.items.length === 0 || consumed >= result.meta.total) {
      return { items, complete: true };
    }
  }
  return { items, complete: false };
}

/** True when the server rejected the requested window as out of range. */
function isRefusedWindow(cause: unknown): boolean {
  return cause instanceof ApiError && (cause.status === 400 || cause.status === 422);
}
