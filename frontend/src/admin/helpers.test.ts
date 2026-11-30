import { describe, expect, it } from "vitest";

import {
  assignableRoles,
  AUDIT_ACTION_LABELS,
  AUDIT_ACTION_ORDER,
  AUDIT_RESULT_LABELS,
  describeMetadata,
  hasCapability,
  isDeprovisioned,
  LIFECYCLE_LABELS,
  lifecycleActions,
  membershipStatusLabel,
  organizationStatusLabel,
  UNIT_TYPE_LABELS,
  UNIT_TYPE_ORDER,
} from "./helpers";

describe("assignableRoles", () => {
  it("lets an owner assign every role", () => {
    expect(assignableRoles("org_owner")).toEqual([
      "org_owner",
      "org_admin",
      "org_security_admin",
      "org_auditor",
      "org_member",
    ]);
  });

  it("never offers an administrator the owner role", () => {
    expect(assignableRoles("org_admin")).not.toContain("org_owner");
    expect(assignableRoles("org_admin")).toContain("org_admin");
  });

  it("offers a member only the member role", () => {
    expect(assignableRoles("org_member")).toEqual(["org_member"]);
  });

  it("is monotonic: a lower role's set is a subset of a higher role's set", () => {
    const auditor = new Set(assignableRoles("org_auditor"));
    const admin = new Set(assignableRoles("org_admin"));
    for (const role of auditor) expect(admin.has(role)).toBe(true);
  });
});

describe("hasCapability", () => {
  it("reports membership in the capability list", () => {
    expect(hasCapability(["view_organization", "manage_roles"], "manage_roles")).toBe(true);
    expect(hasCapability(["view_organization"], "manage_roles")).toBe(false);
  });

  it("is false for an empty capability list", () => {
    expect(hasCapability([], "view_organization")).toBe(false);
  });
});

describe("status labels", () => {
  it("labels organization statuses", () => {
    expect(organizationStatusLabel("active")).toBe("Active");
    expect(organizationStatusLabel("suspended")).toBe("Suspended");
    expect(organizationStatusLabel("archived")).toBe("Archived");
  });

  it("labels membership statuses", () => {
    expect(membershipStatusLabel("active")).toBe("Active");
    expect(membershipStatusLabel("suspended")).toBe("Suspended");
    expect(membershipStatusLabel("deprovisioned")).toBe("Deprovisioned");
  });

  it("treats only deprovisioned as terminal", () => {
    expect(isDeprovisioned("deprovisioned")).toBe(true);
    expect(isDeprovisioned("suspended")).toBe(false);
    expect(isDeprovisioned("active")).toBe(false);
  });
});

describe("lifecycleActions", () => {
  it("offers suspend and deprovision for an active member", () => {
    expect(lifecycleActions("active")).toEqual(["suspend", "deprovision"]);
  });

  it("offers reactivate and deprovision for a suspended member", () => {
    expect(lifecycleActions("suspended")).toEqual(["reactivate", "deprovision"]);
  });

  it("offers nothing for a deprovisioned member (terminal)", () => {
    expect(lifecycleActions("deprovisioned")).toEqual([]);
  });

  it("labels every action", () => {
    expect(LIFECYCLE_LABELS.suspend).toBe("Suspend");
    expect(LIFECYCLE_LABELS.reactivate).toBe("Reactivate");
    expect(LIFECYCLE_LABELS.deprovision).toBe("Deprovision");
  });
});

describe("unit type labels", () => {
  it("labels every unit type and keeps a stable order", () => {
    expect(UNIT_TYPE_ORDER).toEqual(["division", "department", "branch", "program"]);
    for (const type of UNIT_TYPE_ORDER) {
      expect(UNIT_TYPE_LABELS[type]).toBeTruthy();
    }
  });
});

describe("audit helpers", () => {
  it("labels every audit action in the filter order", () => {
    // The filter list is derived from the label map, so they must agree.
    expect(AUDIT_ACTION_ORDER).toEqual(Object.keys(AUDIT_ACTION_LABELS));
    for (const action of AUDIT_ACTION_ORDER) {
      expect(AUDIT_ACTION_LABELS[action]).toBeTruthy();
    }
  });

  it("labels both audit results", () => {
    expect(AUDIT_RESULT_LABELS.success).toBe("Success");
    expect(AUDIT_RESULT_LABELS.denied).toBe("Denied");
  });

  it("renders metadata as de-snake-cased key/value pairs", () => {
    expect(describeMetadata({ previous_role: "org_member", new_role: "org_admin" })).toBe(
      "previous role: org_member, new role: org_admin",
    );
  });

  it("renders empty metadata as the empty string", () => {
    expect(describeMetadata({})).toBe("");
  });
});
