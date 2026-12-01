import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import type { NotesApi } from "../api/client";
import { ApiError } from "../api/errors";
import type { AuditQuery } from "../api/types";
import { FAKE_ALICE, FAKE_BOB, FakeApiClient } from "../test/fakeApiClient";
import { AdminAuditLog } from "./AdminAuditLog";

function labels() {
  return (userId: string) => {
    const known: Record<string, string> = {
      [FAKE_ALICE]: "Alice",
      [FAKE_BOB]: "Bob",
    };
    return known[userId] ?? userId.slice(0, 8);
  };
}

function setup(
  client: FakeApiClient,
  organizationId: string,
  canExport = true,
): ReturnType<typeof render> {
  return render(
    <AdminAuditLog
      api={client}
      organizationId={organizationId}
      userLabel={labels()}
      canExport={canExport}
    />,
  );
}

/**
 * The event table, scoped so assertions do not collide with the identical text
 * in the filter `<select>` options (e.g. "Member invited" appears in both).
 */
async function table(): Promise<HTMLElement> {
  return screen.findByRole("table");
}

describe("AdminAuditLog", () => {
  it("renders seeded events with labels, actor names and metadata", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const org = client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
    client.seedAuditEvent({
      organizationId: org.id,
      actorUserId: FAKE_ALICE,
      action: "member.invited",
      resourceType: "membership",
      resourceId: "m-1",
      occurredAt: "2026-11-14T09:00:00Z",
    });
    client.seedAuditEvent({
      organizationId: org.id,
      actorUserId: FAKE_BOB,
      action: "member.role_changed",
      resourceType: "membership",
      resourceId: "m-2",
      occurredAt: "2026-11-14T10:00:00Z",
      metadata: { previous_role: "org_member" },
    });

    setup(client, org.id);

    const grid = within(await table());
    expect(grid.getByText("Member invited")).toBeInTheDocument();
    expect(grid.getByText("Member role changed")).toBeInTheDocument();
    expect(grid.getByText("Alice")).toBeInTheDocument();
    expect(grid.getByText("Bob")).toBeInTheDocument();
    expect(grid.getByText(/previous role: org_member/)).toBeInTheDocument();

    // The trail is newest-first (server contract). Assert order, not just
    // presence: the seed is oldest-first, so rendering in seed order would pass
    // a presence check while showing the trail backwards.
    const actions = grid
      .getAllByRole("row")
      .slice(1) // drop the header row
      .map((row) => within(row).getAllByRole("cell")[1]?.textContent);
    expect(actions).toEqual(["Member role changed", "Member invited"]);
  });

  it("filters by action server-side (the fake applies the query, not the UI)", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const org = client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
    client.seedAuditEvent({ organizationId: org.id, actorUserId: FAKE_ALICE, action: "member.invited" });
    client.seedAuditEvent({ organizationId: org.id, actorUserId: FAKE_ALICE, action: "team.created" });

    setup(client, org.id);
    const grid = within(await table());
    expect(grid.getByText("Member invited")).toBeInTheDocument();
    expect(grid.getByText("Team created")).toBeInTheDocument();

    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("Action"), "team.created");

    await waitFor(() => {
      expect(
        within(screen.getByRole("table")).queryByText("Member invited"),
      ).not.toBeInTheDocument();
    });
    expect(within(screen.getByRole("table")).getByText("Team created")).toBeInTheDocument();
  });

  it("filters by actor id server-side", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const org = client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_BOB, role: "org_admin" },
      ],
    });
    client.seedAuditEvent({ organizationId: org.id, actorUserId: FAKE_ALICE, action: "member.invited" });
    client.seedAuditEvent({ organizationId: org.id, actorUserId: FAKE_BOB, action: "team.created" });

    setup(client, org.id);
    expect(within(await table()).getByText("Member invited")).toBeInTheDocument();

    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Actor user id"), FAKE_BOB);

    await waitFor(() => {
      expect(
        within(screen.getByRole("table")).queryByText("Member invited"),
      ).not.toBeInTheDocument();
    });
    expect(within(screen.getByRole("table")).getByText("Team created")).toBeInTheDocument();
  });

  it("shows the empty state when the org has no events", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const org = client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });

    setup(client, org.id);

    await waitFor(() => {
      expect(screen.getByText("No audit events")).toBeInTheDocument();
    });
  });

  it("shows a permission message on a 403 from the server", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    // org_member has view_organization but NOT view_audit.
    const org = client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_member" }] });

    setup(client, org.id);

    expect(
      await screen.findByText(/do not have permission to view the audit trail/i),
    ).toBeInTheDocument();
  });

  it("shows a not-found message on a 404 (non-member)", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const org = client.seedOrganization({ members: [{ userId: FAKE_BOB, role: "org_owner" }] });

    setup(client, org.id);

    expect(await screen.findByText(/could not be found/i)).toBeInTheDocument();
  });

  it("pages through a trail larger than one page", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const org = client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
    for (let i = 0; i < 60; i += 1) {
      client.seedAuditEvent({
        organizationId: org.id,
        actorUserId: FAKE_ALICE,
        action: "member.invited",
        resourceId: `m-${i}`,
      });
    }

    setup(client, org.id);

    expect(await screen.findByText(/1–50 of 60/)).toBeInTheDocument();
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText(/51–60 of 60/)).toBeInTheDocument();
  });

  it("records an audit event when a real mutation succeeds (transaction invariant)", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const org = client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });

    expect((await client.listAuditEvents(org.id)).items).toHaveLength(0);

    await client.createOrgUnit(org.id, {
      name: "Research",
      slug: "research",
      unit_type: "department",
      parent_id: null,
    });
    const after = await client.listAuditEvents(org.id);
    expect(after.items).toHaveLength(1);
    expect(after.items[0]?.action).toBe("unit.created");
    expect(after.items[0]?.actor_user_id).toBe(FAKE_ALICE);
  });

  it("reports meta.total as the filtered-set size, not the page size", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const org = client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
    for (let i = 0; i < 5; i += 1) {
      client.seedAuditEvent({ organizationId: org.id, actorUserId: FAKE_ALICE, action: "member.invited" });
    }
    const page = await client.listAuditEvents(org.id, { limit: 2, offset: 0 });
    expect(page.items).toHaveLength(2);
    expect(page.meta.total).toBe(5);
  });

  it("surfaces a generic message for a non-ApiError failure", async () => {
    const failing = {
      listAuditEvents: () => Promise.reject(new Error("boom")),
    } as unknown as NotesApi;
    render(<AdminAuditLog api={failing} organizationId="org-x" userLabel={labels()} canExport />);
    expect(await screen.findByText(/could not load the audit trail/i)).toBeInTheDocument();
  });

  it("maps a 403 ApiError to the permission message via describe()", async () => {
    const failing = {
      listAuditEvents: () =>
        Promise.reject(new ApiError({ message: "nope", status: 403, code: "forbidden" })),
    } as unknown as NotesApi;
    render(<AdminAuditLog api={failing} organizationId="org-x" userLabel={labels()} canExport />);
    expect(
      await screen.findByText(/do not have permission to view the audit trail/i),
    ).toBeInTheDocument();
  });

  it("does not also render the empty state when an error is shown", async () => {
    const failing = {
      listAuditEvents: () => Promise.reject(new Error("boom")),
    } as unknown as NotesApi;
    render(<AdminAuditLog api={failing} organizationId="org-x" userLabel={labels()} canExport />);
    expect(await screen.findByText(/could not load the audit trail/i)).toBeInTheDocument();
    // The banner is the whole story; "No audit events" would misdescribe a
    // failure as an empty trail.
    expect(screen.queryByText("No audit events")).not.toBeInTheDocument();
  });

  it("re-queries on dismiss rather than revealing a misleading empty state", async () => {
    // Hiding the banner alone would fall through to "No audit events", which
    // says "nothing happened" about a read that failed. Dismiss must retry.
    let attempts = 0;
    const failingOnce = {
      listAuditEvents: () => {
        attempts += 1;
        return Promise.reject(new Error("boom"));
      },
    } as unknown as NotesApi;
    render(<AdminAuditLog api={failingOnce} organizationId="org-x" userLabel={labels()} canExport />);
    expect(await screen.findByText(/could not load the audit trail/i)).toBeInTheDocument();
    expect(attempts).toBe(1);

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: /dismiss message/i }));

    await waitFor(() => expect(attempts).toBe(2));
    // Still failing, so the error remains and the empty state never appears.
    expect(await screen.findByText(/could not load the audit trail/i)).toBeInTheDocument();
    expect(screen.queryByText("No audit events")).not.toBeInTheDocument();
  });

  it("ignores a stale response that resolves after a newer filter request", async () => {
    // Two in-flight requests: the first (empty filter, slow) must not overwrite
    // the second (team.created filter, fast). Guards the request-token logic.
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const org = client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
    client.seedAuditEvent({ organizationId: org.id, actorUserId: FAKE_ALICE, action: "member.invited" });
    client.seedAuditEvent({ organizationId: org.id, actorUserId: FAKE_ALICE, action: "team.created" });

    const resolvers: Array<() => void> = [];
    const gated: NotesApi = {
      listAuditEvents: (_org: string, query?: AuditQuery) =>
        new Promise((resolve) => {
          resolvers.push(() =>
            resolve({
              items: query?.action === "team.created" ? [
                {
                  id: "e2",
                  organization_id: org.id,
                  actor_user_id: FAKE_ALICE,
                  action: "team.created",
                  resource_type: "team",
                  resource_id: "t-1",
                  result: "success",
                  metadata: {},
                  occurred_at: "2026-11-14T10:00:00Z",
                },
              ] : [
                {
                  id: "e1",
                  organization_id: org.id,
                  actor_user_id: FAKE_ALICE,
                  action: "member.invited",
                  resource_type: "membership",
                  resource_id: "m-1",
                  result: "success",
                  metadata: {},
                  occurred_at: "2026-11-14T09:00:00Z",
                },
              ],
              meta: { total: 1, limit: 50, offset: 0 },
            }),
          );
        }),
    } as unknown as NotesApi;

    render(<AdminAuditLog api={gated} organizationId={org.id} userLabel={labels()} canExport />);
    // Initial request (unfiltered) is in flight.
    await waitFor(() => expect(resolvers).toHaveLength(1));

    const user = userEvent.setup();
    await user.selectOptions(screen.getByLabelText("Action"), "team.created");
    // Filter change fires a second request.
    await waitFor(() => expect(resolvers).toHaveLength(2));

    // Resolve the *newer* request first, then the stale one.
    resolvers[1]?.();
    resolvers[0]?.();

    // The stale (unfiltered) response must be discarded; the filtered page wins.
    expect(await screen.findByRole("table")).toBeInTheDocument();
    expect(within(screen.getByRole("table")).getByText("Team created")).toBeInTheDocument();
    expect(within(screen.getByRole("table")).queryByText("Member invited")).not.toBeInTheDocument();
  });

  describe("CSV export", () => {
    it("hides the export control when the caller lacks export_audit", async () => {
      const client = new FakeApiClient();
      client.selectIdentity(FAKE_ALICE);
      const org = client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
      client.seedAuditEvent({ organizationId: org.id, actorUserId: FAKE_ALICE, action: "member.invited" });

      // An auditor may read the trail but not pull a bulk extract.
      setup(client, org.id, false);

      await table();
      expect(screen.queryByRole("button", { name: /export csv/i })).not.toBeInTheDocument();
    });

    it("downloads the trail and confirms the row count on success", async () => {
      const client = new FakeApiClient();
      client.selectIdentity(FAKE_ALICE);
      const org = client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
      client.seedAuditEvent({ organizationId: org.id, actorUserId: FAKE_ALICE, action: "member.invited" });
      client.seedAuditEvent({ organizationId: org.id, actorUserId: FAKE_ALICE, action: "team.created" });

      const clicks: HTMLAnchorElement[] = [];
      const createObjectURL = vi.fn(() => "blob:fake-url");
      Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() });
      const clickSpy = vi
        .spyOn(HTMLAnchorElement.prototype, "click")
        .mockImplementation(function (this: HTMLAnchorElement) {
          clicks.push(this);
        });

      setup(client, org.id, true);
      await table();

      const user = userEvent.setup();
      await user.click(screen.getByRole("button", { name: /export csv/i }));

      expect(await screen.findByText(/exported 2 events/i)).toBeInTheDocument();
      expect(clicks).toHaveLength(1);
      expect(clicks[0]?.download).toBe(`audit-events-${org.id}.csv`);

      clickSpy.mockRestore();
    });

    it("warns that the file is the newest slice when the export is truncated", async () => {
      const client = new FakeApiClient();
      client.selectIdentity(FAKE_ALICE);
      const org = client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
      client.seedAuditEvent({ organizationId: org.id, actorUserId: FAKE_ALICE, action: "team.created" });

      Object.assign(URL, { createObjectURL: vi.fn(() => "blob:x"), revokeObjectURL: vi.fn() });
      vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

      // Truncation is a server-side cap; drive it through a stub rather than
      // seeding 10k events, and assert the *notice* names the newest slice.
      const truncatedApi = {
        listAuditEvents: client.listAuditEvents.bind(client),
        exportAuditEvents: async () => ({
          blob: new Blob(["a,b\r\n"], { type: "text/csv" }),
          rowCount: 10000,
          truncated: true,
          filename: "audit-events.csv",
        }),
      } as unknown as NotesApi;

      render(
        <AdminAuditLog api={truncatedApi} organizationId={org.id} userLabel={labels()} canExport />,
      );
      await table();

      const user = userEvent.setup();
      await user.click(screen.getByRole("button", { name: /export csv/i }));

      expect(
        await screen.findByText(/newest 10,000 events.*larger than the export limit/i),
      ).toBeInTheDocument();
    });

    it("surfaces a 403 on export without leaking the viewer error", async () => {
      const client = new FakeApiClient();
      client.selectIdentity(FAKE_ALICE);
      const org = client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
      client.seedAuditEvent({ organizationId: org.id, actorUserId: FAKE_ALICE, action: "member.invited" });

      const deniedApi = {
        listAuditEvents: client.listAuditEvents.bind(client),
        exportAuditEvents: () =>
          Promise.reject(new ApiError({ message: "nope", status: 403, code: "forbidden" })),
      } as unknown as NotesApi;

      render(<AdminAuditLog api={deniedApi} organizationId={org.id} userLabel={labels()} canExport />);
      await table();

      const user = userEvent.setup();
      await user.click(screen.getByRole("button", { name: /export csv/i }));

      expect(
        await screen.findByText(/do not have permission to export the audit trail/i),
      ).toBeInTheDocument();
    });

    it("exports exactly the current filters, not the visible page", async () => {
      const client = new FakeApiClient();
      client.selectIdentity(FAKE_ALICE);
      const org = client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
      client.seedAuditEvent({ organizationId: org.id, actorUserId: FAKE_ALICE, action: "member.invited" });
      client.seedAuditEvent({ organizationId: org.id, actorUserId: FAKE_ALICE, action: "team.created" });

      let seenQuery: AuditQuery | undefined;
      const spyApi = {
        listAuditEvents: client.listAuditEvents.bind(client),
        exportAuditEvents: async (_org: string, query?: AuditQuery) => {
          seenQuery = query;
          return {
            blob: new Blob(["x"], { type: "text/csv" }),
            rowCount: 1,
            truncated: false,
            filename: "audit-events.csv",
          };
        },
      } as unknown as NotesApi;

      Object.assign(URL, { createObjectURL: vi.fn(() => "blob:x"), revokeObjectURL: vi.fn() });
      vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

      render(<AdminAuditLog api={spyApi} organizationId={org.id} userLabel={labels()} canExport />);
      await table();

      const user = userEvent.setup();
      await user.selectOptions(screen.getByLabelText("Action"), "team.created");
      await user.click(screen.getByRole("button", { name: /export csv/i }));

      await waitFor(() => expect(seenQuery).toBeDefined());
      expect(seenQuery?.action).toBe("team.created");
      // Paging must not be forwarded: the export is the whole filtered set.
      expect(seenQuery?.limit).toBeUndefined();
      expect(seenQuery?.offset).toBeUndefined();
    });
  });
});
