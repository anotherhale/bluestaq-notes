import { describe, expect, it } from "vitest";

import { ApiError } from "../api/errors";
import { FAKE_ALICE, FAKE_BOB, FAKE_CAROL, FakeApiClient } from "./fakeApiClient";

/**
 * The fake mirrors the server's invite contract (`InviteOrganizationMember`):
 * `manage_memberships`, a role ceiling, and three 422 state checks. These tests
 * pin that mirror, because the UI is only meaningfully tested against a
 * backend-shaped client.
 */
function setup(
  role: "org_owner" | "org_admin" | "org_member" = "org_owner",
) {
  const client = new FakeApiClient();
  client.selectIdentity(FAKE_ALICE);
  const org = client.seedOrganization({
    members: [
      { userId: FAKE_ALICE, role },
      { userId: FAKE_BOB, role: "org_member" },
    ],
  });
  return { client, org };
}

async function expectStatus(promise: Promise<unknown>, status: number) {
  await expect(promise).rejects.toBeInstanceOf(ApiError);
  await promise.catch((error: ApiError) => expect(error.status).toBe(status));
}

describe("FakeApiClient inviteMember", () => {
  it("adds an existing user and returns the created membership", async () => {
    const { client, org } = setup();

    const created = await client.inviteMember(org.id, {
      user_id: FAKE_CAROL,
      role: "org_auditor",
      title: "Staff Engineer",
    });

    expect(created).toMatchObject({
      organization_id: org.id,
      user_id: FAKE_CAROL,
      role: "org_auditor",
      status: "active",
      title: "Staff Engineer",
      manager_user_id: null,
    });
    const roster = await client.listMembers(org.id);
    expect(roster.items.map((m) => m.user_id)).toContain(FAKE_CAROL);
  });

  it("records a member.invited audit event on success", async () => {
    const { client, org } = setup();
    await client.inviteMember(org.id, { user_id: FAKE_CAROL, role: "org_member" });

    const invited = (await client.listAuditEvents(org.id, { action: "member.invited" })).items;
    expect(invited).toHaveLength(1);
    expect(invited[0]?.metadata).toMatchObject({ user_id: FAKE_CAROL, role: "org_member" });
  });

  it("refuses a caller without manage_memberships (403)", async () => {
    const { client, org } = setup("org_member");
    client.selectIdentity(FAKE_BOB);

    await expectStatus(
      client.inviteMember(org.id, { user_id: FAKE_CAROL, role: "org_member" }),
      403,
    );
  });

  it("refuses a role above the caller's own rank (403)", async () => {
    const { client, org } = setup("org_admin");

    await expectStatus(
      client.inviteMember(org.id, { user_id: FAKE_CAROL, role: "org_owner" }),
      403,
    );
    const roster = await client.listMembers(org.id);
    expect(roster.items.map((m) => m.user_id)).not.toContain(FAKE_CAROL);
  });

  it("allows a role equal to the caller's own rank", async () => {
    const { client, org } = setup("org_admin");

    const created = await client.inviteMember(org.id, {
      user_id: FAKE_CAROL,
      role: "org_admin",
    });
    expect(created.role).toBe("org_admin");
  });

  it("refuses a user who is already a member (422)", async () => {
    const { client, org } = setup();

    await expectStatus(
      client.inviteMember(org.id, { user_id: FAKE_BOB, role: "org_member" }),
      422,
    );
  });

  it("refuses an unknown user (422)", async () => {
    const { client, org } = setup();

    await expectStatus(
      client.inviteMember(org.id, { user_id: "no-such-user", role: "org_member" }),
      422,
    );
  });

  it("refuses a manager who is not a member (422)", async () => {
    const { client, org } = setup();

    await expectStatus(
      client.inviteMember(org.id, {
        user_id: FAKE_CAROL,
        role: "org_member",
        manager_user_id: FAKE_CAROL,
      }),
      422,
    );
  });

  it("accepts a manager who is a member", async () => {
    const { client, org } = setup();

    const created = await client.inviteMember(org.id, {
      user_id: FAKE_CAROL,
      role: "org_member",
      manager_user_id: FAKE_BOB,
    });
    expect(created.manager_user_id).toBe(FAKE_BOB);
  });

  it("reports an organization the caller is not in as 404, not 403", async () => {
    const { org } = setup();
    const other = new FakeApiClient();
    other.selectIdentity(FAKE_CAROL);

    await expectStatus(
      other.inviteMember(org.id, { user_id: FAKE_BOB, role: "org_member" }),
      404,
    );
  });

  it("writes no audit event when the invite is refused", async () => {
    const { client, org } = setup("org_admin");

    await expectStatus(
      client.inviteMember(org.id, { user_id: FAKE_CAROL, role: "org_owner" }),
      403,
    );
    const refused = await client.listAuditEvents(org.id, { action: "member.invited" });
    expect(refused.items).toHaveLength(0);
  });
});

describe("FakeApiClient listUsers paging", () => {
  it("returns the requested window and the unpaged total", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);

    const page = await client.listUsers({ limit: 2, offset: 1 });

    expect(page.items.map((user) => user.id)).toEqual([FAKE_BOB, FAKE_CAROL]);
    expect(page.meta).toEqual({ total: 3, limit: 2, offset: 1 });
  });

  it("defaults to the server's 20-account window", async () => {
    // The server's `DEFAULT_PAGE_SIZE`; the fake must not hand back everything,
    // or a client that forgets to page would look correct in tests only.
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);

    const page = await client.listUsers();

    expect(page.meta.limit).toBe(20);
    expect(page.meta.offset).toBe(0);
  });

  it("returns an empty page past the end instead of wrapping", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);

    const page = await client.listUsers({ limit: 100, offset: 99 });

    expect(page.items).toHaveLength(0);
    expect(page.meta.total).toBe(3);
  });
});
