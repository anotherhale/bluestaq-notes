import { describe, expect, it } from "vitest";

import { ApiError } from "../api/errors";
import type { Agent, ApprovalRequest } from "../api/types";
import {
  AGENT_CAPABILITY_LABELS,
  approvalProgressLabel,
  APPROVAL_STATUS_LABELS,
  APPROVAL_STATUS_ORDER,
  assignableRoles,
  AUDIT_ACTION_LABELS,
  AUDIT_ACTION_ORDER,
  AUDIT_RESULT_LABELS,
  canDecide,
  canRevoke,
  collectInviteCandidates,
  describeMetadata,
  hasCapability,
  INVITE_CANDIDATE_MAX_PAGES,
  INVITE_CANDIDATE_PAGE_SIZE,
  isAwaitingSecondSignature,
  isDeprovisioned,
  LIFECYCLE_LABELS,
  lifecycleActions,
  membershipStatusLabel,
  organizationStatusLabel,
  openableCapabilities,
  resolveOpenCapability,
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

// -- agent approvals ------------------------------------------------------

/** A minimal approval for exercising the pure display helpers. */
function approval(overrides: Partial<ApprovalRequest> = {}): ApprovalRequest {
  return {
    id: "approval-1",
    agent_id: "agent-1",
    capability: "delete_note",
    resource_ref: "note:1",
    status: "pending",
    requested_at: "2026-11-14T12:00:00Z",
    decided_at: null,
    decided_by_user_id: null,
    reason: null,
    expires_at: null,
    consumed_at: null,
    revoked_at: null,
    revoked_by_user_id: null,
    revoke_reason: null,
    ...overrides,
  };
}

describe("isAwaitingSecondSignature", () => {
  it("is true only for a pending request that already has a first signature", () => {
    // One of two signatures in: still pending, but decided_by is set.
    expect(
      isAwaitingSecondSignature(approval({ status: "pending", decided_by_user_id: "u1" })),
    ).toBe(true);
  });

  it("is false for a pending request nobody has signed", () => {
    expect(isAwaitingSecondSignature(approval({ status: "pending" }))).toBe(false);
  });

  it("is false once the request is approved or denied", () => {
    expect(
      isAwaitingSecondSignature(
        approval({ status: "approved", decided_by_user_id: "u1" }),
      ),
    ).toBe(false);
    expect(
      isAwaitingSecondSignature(approval({ status: "denied", decided_by_user_id: "u1" })),
    ).toBe(false);
  });
});

describe("approvalProgressLabel", () => {
  it("names each state distinctly", () => {
    expect(approvalProgressLabel(approval({ status: "pending" }))).toBe("Awaiting a decision");
    expect(
      approvalProgressLabel(approval({ status: "pending", decided_by_user_id: "u1" })),
    ).toBe("Awaiting a second approver");
    expect(approvalProgressLabel(approval({ status: "approved" }))).toBe("Approved");
    expect(
      approvalProgressLabel(approval({ status: "approved", consumed_at: "2026-11-14T12:05:00Z" })),
    ).toBe("Approved and used");
    expect(approvalProgressLabel(approval({ status: "denied" }))).toBe("Denied");
    expect(approvalProgressLabel(approval({ status: "revoked" }))).toBe("Revoked before use");
    expect(approvalProgressLabel(approval({ status: "expired" }))).toBe("Expired");
  });
});

describe("canDecide / canRevoke", () => {
  it("offers a decision only while pending", () => {
    expect(canDecide(approval({ status: "pending" }))).toBe(true);
    expect(canDecide(approval({ status: "approved" }))).toBe(false);
    expect(canDecide(approval({ status: "denied" }))).toBe(false);
  });

  it("offers revoke only for an approved, unspent request", () => {
    expect(canRevoke(approval({ status: "approved" }))).toBe(true);
    expect(
      canRevoke(approval({ status: "approved", consumed_at: "2026-11-14T12:05:00Z" })),
    ).toBe(false);
    expect(canRevoke(approval({ status: "pending" }))).toBe(false);
    expect(canRevoke(approval({ status: "denied" }))).toBe(false);
  });
});

describe("approval label maps", () => {
  it("has a label for every status and every capability, with no gaps", () => {
    for (const status of APPROVAL_STATUS_ORDER) {
      expect(APPROVAL_STATUS_LABELS[status]).toBeTruthy();
    }
    for (const label of Object.values(AGENT_CAPABILITY_LABELS)) {
      expect(label).toBeTruthy();
    }
  });
});

describe("openableCapabilities / resolveOpenCapability", () => {
  function agent(capabilities: Agent["capabilities"]): Agent {
    return {
      id: "agent-1",
      display_name: "A",
      runtime_identity: "svc-a",
      capabilities,
      status: "active",
      max_token_ttl_seconds: 900,
      version: 1,
      created_at: "2026-11-14T12:00:00Z",
      updated_at: "2026-11-14T12:00:00Z",
      revoked_at: null,
    };
  }

  it("lists only the sensitive capabilities the agent actually holds", () => {
    expect(openableCapabilities(agent(["read_note", "share_note", "delete_note"]))).toEqual([
      "share_note",
      "delete_note",
    ]);
    expect(openableCapabilities(agent(["read_note", "create_note"]))).toEqual([]);
  });

  it("keeps a selection the agent can actually open", () => {
    expect(resolveOpenCapability(agent(["share_note", "delete_note"]), "delete_note")).toBe(
      "delete_note",
    );
  });

  it("falls back to the first openable capability when the selection is not held", () => {
    // This is the display/submit divergence the resolver exists to prevent.
    expect(resolveOpenCapability(agent(["share_note"]), "delete_note")).toBe("share_note");
  });

  it("returns null when the agent holds no sensitive capability", () => {
    expect(resolveOpenCapability(agent(["read_note"]), "delete_note")).toBeNull();
  });
});

describe("collectInviteCandidates", () => {
  const users = (from: number, count: number) =>
    Array.from({ length: count }, (_, index) => ({
      id: `user-${from + index}`,
      email: `user-${from + index}@example.test`,
      display_name: `User ${from + index}`,
    }));

  /** A pager over `total` accounts that records every window it was asked for. */
  const pager = (total: number) => {
    const windows: { limit: number; offset: number }[] = [];
    const fetchPage = async (query: { limit?: number; offset?: number }) => {
      const limit = query.limit ?? 20;
      const offset = query.offset ?? 0;
      windows.push({ limit, offset });
      const remaining = Math.max(0, total - offset);
      return {
        items: users(offset, Math.min(limit, remaining)),
        meta: { total, limit, offset },
      };
    };
    return { fetchPage, windows };
  };

  it("asks for the server's largest window", async () => {
    const { fetchPage, windows } = pager(3);
    await collectInviteCandidates(fetchPage);
    expect(windows[0]?.limit).toBe(INVITE_CANDIDATE_PAGE_SIZE);
  });

  it("walks every page until the server's total is reached", async () => {
    // 250 accounts is three windows: the default 20 would have shown only 8%
    // of them, which is the defect this walk exists to prevent.
    const total = 250;
    const { fetchPage, windows } = pager(total);

    const result = await collectInviteCandidates(fetchPage);

    expect(result.complete).toBe(true);
    expect(result.items).toHaveLength(total);
    expect(result.items[total - 1]?.id).toBe(`user-${total - 1}`);
    expect(windows.map((window) => window.offset)).toEqual(
      Array.from({ length: Math.ceil(total / INVITE_CANDIDATE_PAGE_SIZE) }, (_, page) => {
        return page * INVITE_CANDIDATE_PAGE_SIZE;
      }),
    );
  });

  it("stops at the page cap and reports the list as incomplete", async () => {
    const { fetchPage, windows } = pager(5000);

    const result = await collectInviteCandidates(fetchPage);

    expect(windows).toHaveLength(INVITE_CANDIDATE_MAX_PAGES);
    expect(result.complete).toBe(false);
    expect(result.items).toHaveLength(INVITE_CANDIDATE_MAX_PAGES * INVITE_CANDIDATE_PAGE_SIZE);
  });

  it("treats an empty page as the end even when total disagrees", async () => {
    const fetchPage = async () => ({
      items: [],
      meta: { total: 999, limit: INVITE_CANDIDATE_PAGE_SIZE, offset: 0 },
    });

    const result = await collectInviteCandidates(fetchPage);

    expect(result).toEqual({ items: [], complete: true });
  });

  it("keeps walking when a short page does not reach the total", async () => {
    const windows: number[] = [];
    const fetchPage = async (query: { limit?: number; offset?: number }) => {
      const offset = query.offset ?? 0;
      windows.push(offset);
      const size = offset === 0 ? 3 : 7;
      return {
        items: users(offset, Math.min(size, 10 - offset)),
        meta: { total: 10, limit: query.limit ?? 20, offset },
      };
    };

    const result = await collectInviteCandidates(fetchPage);

    expect(result.items).toHaveLength(10);
    expect(result.complete).toBe(true);
    expect(windows).toEqual([0, 3]);
  });

  it("keeps an account once when a mid-walk insert shifts the window", async () => {
    // An account registered between page 1 and page 2 shifts the window, so
    // user-2 arrives on both pages. A repeated id is a duplicate <option> and a
    // duplicate React key; the walk must also keep advancing by rows consumed.
    const windows: number[] = [];
    const fetchPage = async (query: { limit?: number; offset?: number }) => {
      const offset = query.offset ?? 0;
      windows.push(offset);
      const ids = offset === 0 ? users(0, 3) : [users(2, 1)[0]!, ...users(3, 3)];
      return { items: ids, meta: { total: 6, limit: query.limit ?? 20, offset } };
    };

    const result = await collectInviteCandidates(fetchPage);

    expect(result.items.map((user) => user.id)).toEqual([
      "user-0",
      "user-1",
      "user-2",
      "user-3",
      "user-4",
      "user-5",
    ]);
    expect(result.complete).toBe(true);
    expect(windows).toEqual([0, 3]);
  });

  it("advances the offset by rows consumed, so a de-duplicated row cannot rewind the walk", async () => {
    // An account registered at the front between requests shifts the window, so
    // page 2 repeats user-2 and the walk sees 10 rows for 9 distinct accounts.
    // Rows kept (5) < rows consumed (6) when page 3 is requested; advancing by
    // rows kept would ask for offset 5, which this pager does not serve, so the
    // walk would end early and still report complete.
    const windows: number[] = [];
    const byOffset: Record<number, ReturnType<typeof users>> = {
      0: users(0, 3),
      3: [users(2, 1)[0]!, ...users(3, 2)],
      6: users(5, 3),
      9: users(8, 1),
    };
    const fetchPage = async (query: { limit?: number; offset?: number }) => {
      const offset = query.offset ?? 0;
      windows.push(offset);
      return {
        items: byOffset[offset] ?? [],
        meta: { total: 10, limit: query.limit ?? 20, offset },
      };
    };

    const result = await collectInviteCandidates(fetchPage);

    expect(windows).toEqual([0, 3, 6, 9]);
    expect(result.items.map((user) => user.id)).toEqual(users(0, 9).map((user) => user.id));
    expect(result.complete).toBe(true);
  });

  it("adopts the window the server actually serves when it clamps the request", async () => {
    // Both page bounds are configuration, so a deployment may lower the maximum
    // below the 100 this walk asks for. The next request must use the window the
    // server reported, or every page would keep asking for a size it refused.
    const windows: number[] = [];
    const fetchPage = async (query: { limit?: number; offset?: number }) => {
      const offset = query.offset ?? 0;
      windows.push(query.limit ?? 20);
      const limit = Math.min(query.limit ?? 20, 25);
      return {
        items: users(offset, Math.min(limit, 60 - offset)),
        meta: { total: 60, limit, offset },
      };
    };

    const result = await collectInviteCandidates(fetchPage);

    expect(windows).toEqual([INVITE_CANDIDATE_PAGE_SIZE, 25, 25]);
    expect(result.items).toHaveLength(60);
    expect(result.complete).toBe(true);
  });

  it("falls back to the server's default window when the requested one is refused", async () => {
    // A deployment whose maximum is the default 20 refuses `limit=100` outright
    // (422). Failing here would leave an administrator with "could not load
    // users" on a server that works; one retry without a window does not.
    const windows: { limit?: number; offset?: number }[] = [];
    const fetchPage = async (query: { limit?: number; offset?: number }) => {
      windows.push(query);
      if (query.limit !== undefined) {
        throw new ApiError({ message: "limit: must be at most 20", status: 422 });
      }
      const offset = query.offset ?? 0;
      const limit = 20;
      return {
        items: users(offset, Math.min(limit, 45 - offset)),
        meta: { total: 45, limit, offset },
      };
    };

    const result = await collectInviteCandidates(fetchPage);

    expect(windows[0]).toEqual({ limit: INVITE_CANDIDATE_PAGE_SIZE, offset: 0 });
    expect(result.items).toHaveLength(45);
    expect(result.complete).toBe(true);
  });

  it("does not retry a refusal that is not about the window", async () => {
    let calls = 0;
    const fetchPage = async () => {
      calls += 1;
      throw new ApiError({ message: "forbidden", status: 403 });
    };

    await expect(collectInviteCandidates(fetchPage)).rejects.toThrow("forbidden");
    expect(calls).toBe(1);
  });
});
