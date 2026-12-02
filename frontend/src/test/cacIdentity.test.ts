import { describe, expect, it } from "vitest";

import { ApiError } from "../api/errors";
import { FAKE_ALICE, FAKE_BOB, FAKE_CAROL, FakeApiClient } from "./fakeApiClient";

/**
 * CAC association in the fake client.
 *
 * The fake mirrors the server's administrative path: `manage_memberships`,
 * the rank guard, and a duplicate-subject conflict. The wire must never carry
 * the EDIPI — only an opaque subject.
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

describe("CAC identity association (fake client parity)", () => {
  it("associates a CAC without exposing the EDIPI on the wire", async () => {
    const { client, org } = seed();

    const identity = await client.linkMemberCacIdentity(org.id, FAKE_BOB, {
      edipi: "1234567890",
    });

    expect(identity.provider).toBe("cac");
    expect(identity.subject).not.toContain("1234567890");
    expect(identity.subject).toMatch(/^cac:v1:/);

    const { items } = await client.listMemberIdentities(org.id, FAKE_BOB);
    expect(items).toHaveLength(1);
    expect(items[0]?.subject).toBe(identity.subject);
  });

  it("is idempotent for the same CAC and member", async () => {
    const { client, org } = seed();
    const first = await client.linkMemberCacIdentity(org.id, FAKE_BOB, {
      edipi: "1234567890",
    });
    const again = await client.linkMemberCacIdentity(org.id, FAKE_BOB, {
      edipi: "1234567890",
    });
    expect(again.id).toBe(first.id);
  });

  it("refuses to associate one CAC with two accounts", async () => {
    const { client, org } = seed();
    await client.linkMemberCacIdentity(org.id, FAKE_BOB, { edipi: "1234567890" });

    await expectApiError(
      () => client.linkMemberCacIdentity(org.id, FAKE_CAROL, { edipi: "1234567890" }),
      422,
    );
  });

  it("refuses a malformed EDIPI", async () => {
    const { client, org } = seed();
    await expectApiError(
      () => client.linkMemberCacIdentity(org.id, FAKE_BOB, { edipi: "not-an-edipi" }),
      422,
    );
  });

  it("requires manage_memberships", async () => {
    const { client, org } = seed("org_member");
    await expectApiError(
      () => client.linkMemberCacIdentity(org.id, FAKE_BOB, { edipi: "1234567890" }),
      403,
    );
  });
});
