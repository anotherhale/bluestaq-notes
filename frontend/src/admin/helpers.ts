/**
 * Pure presentation helpers for the admin console.
 *
 * No React, no DOM, no fetching — exactly like `board/layout.ts`, so the
 * decision rules that matter (which roles may be offered, how a status reads)
 * are unit-testable in isolation and cannot drift into the components.
 */

import type {
  MembershipStatus,
  OrganizationRole,
  OrganizationStatus,
  OrgCapability,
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
