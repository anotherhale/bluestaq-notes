/**
 * Pure presentation helpers for the admin console.
 *
 * No React, no DOM, no fetching — exactly like `board/layout.ts`, so the
 * decision rules that matter (which roles may be offered, how a status reads)
 * are unit-testable in isolation and cannot drift into the components.
 */

import type {
  AuditAction,
  AuditResult,
  MembershipStatus,
  OrganizationRole,
  OrganizationStatus,
  OrgCapability,
  OrgUnitType,
} from "../api/types";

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
  "team.created": "Team created",
  "team_member.added": "Team member added",
  "team_member.removed": "Team member removed",
  "member.invited": "Member invited",
  "member.role_changed": "Member role changed",
  "member.manager_changed": "Member manager changed",
  "member.suspended": "Member suspended",
  "member.reactivated": "Member reactivated",
  "member.deprovisioned": "Member deprovisioned",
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

