import { describe, expect, it } from "vitest";

import { ApiError } from "../api/errors";
import { FAKE_ALICE, FAKE_BOB, FAKE_CAROL, FakeApiClient } from "./fakeApiClient";

/**
 * External identity links in the fake client.
 *
 * The fake is what proves the console works against a *correct* backend, so its
 * authorization and conflict rules have to mirror the server's check order:
 * organization membership (404), `manage_memberships` (403), target exists and
 * is a member (404), then the rank guard (403). Identity linking is a takeover
 * route, so getting this wrong in the fake would let a regression through.
 */
function seed(role: "org_owner" | "org_admin" | "org_member" = "org_owner") {
  const client = new FakeApiClient();
  client.selectIdentity(FAKE_ALICE);
  const org = client.seedOrganization({
    members: [
      { userId: FAKE_ALICE, role },
      { userId: FAKE_BOB, role: "org_member" },
      { userId: FAKE_CAROL, role: "org_member" },
    ],
  });
  return { client, org };
}

function expectApiError(fn: () => Promise<unknown>, status: number) {
  return fn().then(
    () => {
      throw new Error(`expected a ${status}, but the call resolved`);
    },
    (error: unknown) => {
      expect(error).toBeInstanceOf(ApiError);
      expect((error as ApiError).status).toBe(status);
    },
  );
}

describe("external identity links (fake client parity)", () => {
  it("lists only the target member's links", async () => {
    const { client, org } = seed();
    client.seedExternalIdentity(FAKE_BOB, "okta", "bob@idp");
    client.seedExternalIdentity(FAKE_CAROL, "okta", "carol@idp");

    const { items } = await client.listMemberIdentities(org.id, FAKE_BOB);
    expect(items).toHaveLength(1);
    expect(items[0]?.subject).toBe("bob@idp");
    // The fake must not leak its own bookkeeping field onto the wire.
    expect(items[0]).not.toHaveProperty("live_sessions");
  });

  it("refuses reads without manage_memberships", async () => {
    const { client, org } = seed("org_member");
    await expectApiError(() => client.listMemberIdentities(org.id, FAKE_BOB), 403);
  });

  it("reports a non-member target as 404, not 403", async () => {
    const { client, org } = seed();
    await expectApiError(
      () => client.listMemberIdentities(org.id, "99999999-9999-4999-8999-999999999999"),
      404,
    );
  });

  it("links an identity and is idempotent for the same pair", async () => {
    const { client, org } = seed();
    const first = await client.linkMemberIdentity(org.id, FAKE_BOB, {
      provider: "okta",
      subject: "bob@idp",
    });
    const again = await client.linkMemberIdentity(org.id, FAKE_BOB, {
      provider: "okta",
      subject: "bob@idp",
    });
    expect(again.id).toBe(first.id);
    const { items } = await client.listMemberIdentities(org.id, FAKE_BOB);
    expect(items).toHaveLength(1);
  });

  it("refuses a subject already linked to another account", async () => {
    const { client, org } = seed();
    client.seedExternalIdentity(FAKE_CAROL, "okta", "shared@idp");
    await expectApiError(
      () => client.linkMemberIdentity(org.id, FAKE_BOB, { provider: "okta", subject: "shared@idp" }),
      422,
    );
  });

  it("refuses to manage a more privileged account's links (rank guard)", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const org = client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_admin" },
        { userId: FAKE_BOB, role: "org_owner" },
      ],
    });
    await expectApiError(
      () => client.linkMemberIdentity(org.id, FAKE_BOB, { provider: "okta", subject: "bob@idp" }),
      403,
    );
  });

  it("still lets an admin read a more privileged account's links", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const org = client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_admin" },
        { userId: FAKE_BOB, role: "org_owner" },
      ],
    });
    client.seedExternalIdentity(FAKE_BOB, "okta", "owner@idp");
    const { items } = await client.listMemberIdentities(org.id, FAKE_BOB);
    expect(items.map((item) => item.subject)).toEqual(["owner@idp"]);
  });

  it("unlinks and reports the sessions it revoked", async () => {
    const { client, org } = seed();
    const identity = client.seedExternalIdentity(FAKE_BOB, "okta", "bob@idp", 2);

    const result = await client.unlinkMemberIdentity(org.id, FAKE_BOB, identity.id);
    expect(result.sessions_revoked).toBe(2);
    const { items } = await client.listMemberIdentities(org.id, FAKE_BOB);
    expect(items).toHaveLength(0);
  });

  it("reports another member's link id as 404 rather than unlinking it", async () => {
    const { client, org } = seed();
    const carols = client.seedExternalIdentity(FAKE_CAROL, "okta", "carol@idp");
    await expectApiError(
      () => client.unlinkMemberIdentity(org.id, FAKE_BOB, carols.id),
      404,
    );
    const { items } = await client.listMemberIdentities(org.id, FAKE_CAROL);
    expect(items).toHaveLength(1);
  });
});
