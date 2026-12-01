import { describe, expect, it } from "vitest";

import { FAKE_ALICE, FAKE_BOB, FakeApiClient } from "./fakeApiClient";

/**
 * The fake mirrors the server's rename contract for units and teams: the
 * capability gate, the tenant boundary (404, never 403, for another
 * organization's resource), the slug staying put, and the audit event. These
 * pin the mirror so the console tests exercise a realistic backend.
 */
function setup(role: "org_owner" | "org_member" = "org_owner") {
  const client = new FakeApiClient();
  client.selectIdentity(FAKE_ALICE);
  const org = client.seedOrganization({
    members: [
      { userId: FAKE_ALICE, role },
      { userId: FAKE_BOB, role: "org_member" },
    ],
  });
  const [team] = client.teamsFor(org.id);
  if (!team) throw new Error("seedOrganization must create a team");
  return { client, org, team };
}

async function firstUnit(client: FakeApiClient, orgId: string) {
  const [unit] = (await client.listOrgUnits(orgId)).items;
  if (!unit) throw new Error("seedOrganization must create a unit");
  return unit;
}

describe("FakeApiClient unit and team rename", () => {
  it("renames a unit and keeps its slug", async () => {
    const { client, org } = setup();
    const unit = await firstUnit(client, org.id);
    // The fake mutates its stored object in place, so read the version as a
    // number before the rename rather than through the same reference after.
    const versionBefore = unit.version;

    const renamed = await client.renameOrgUnit(org.id, unit.id, { name: "Product Engineering" });

    expect(renamed.name).toBe("Product Engineering");
    expect(renamed.slug).toBe("engineering");
    expect(renamed.version).toBe(versionBefore + 1);
    const [listed] = (await client.listOrgUnits(org.id)).items;
    expect(listed?.name).toBe("Product Engineering");
  });

  it("renames a team and keeps its slug", async () => {
    const { client, org, team } = setup();

    const renamed = await client.renameTeam(org.id, team.id, { name: "Platform Core" });

    expect(renamed.name).toBe("Platform Core");
    expect(renamed.slug).toBe("platform");
    expect(renamed.unit_id).toBe(team.unit_id);
  });

  it("records an audit event carrying both names", async () => {
    const { client, org } = setup();
    const unit = await firstUnit(client, org.id);

    await client.renameOrgUnit(org.id, unit.id, { name: "Product Engineering" });

    const trail = await client.listAuditEvents(org.id, { limit: 50 });
    const event = trail.items.find((e) => e.action === "unit.renamed");
    expect(event).toBeDefined();
    expect(event?.resource_id).toBe(unit.id);
    expect(event?.metadata).toEqual({
      slug: "engineering",
      previous_name: "Engineering",
      name: "Product Engineering",
    });
  });

  it("refuses a rename from a plain member with 403", async () => {
    const { client, org, team } = setup("org_member");
    const unit = await firstUnit(client, org.id);
    client.selectIdentity(FAKE_BOB);

    await expect(
      client.renameOrgUnit(org.id, unit.id, { name: "Renamed" }),
    ).rejects.toMatchObject({ status: 403 });
    await expect(
      client.renameTeam(org.id, team.id, { name: "Renamed" }),
    ).rejects.toMatchObject({ status: 403 });
  });

  it("treats another organization's unit or team as absent (404)", async () => {
    const { client, org, team } = setup();
    const unit = await firstUnit(client, org.id);
    // Alice must belong to *both* organizations, otherwise the 404 would come
    // from the organization gate and never exercise the tenant check on the
    // resource itself — a green test that proves nothing.
    const other = client.seedOrganization({
      name: "Other",
      slug: "other",
      members: [{ userId: FAKE_ALICE, role: "org_owner" }],
    });

    await expect(
      client.renameOrgUnit(other.id, unit.id, { name: "Hijacked" }),
    ).rejects.toMatchObject({ status: 404 });
    await expect(
      client.renameTeam(other.id, team.id, { name: "Hijacked" }),
    ).rejects.toMatchObject({ status: 404 });
    const [still] = (await client.listOrgUnits(org.id)).items;
    expect(still?.name).toBe("Engineering");
  });

  it("refuses a blank or over-long name", async () => {
    const { client, org } = setup();
    const unit = await firstUnit(client, org.id);

    await expect(
      client.renameOrgUnit(org.id, unit.id, { name: "   " }),
    ).rejects.toMatchObject({ status: 422 });
    await expect(
      client.renameOrgUnit(org.id, unit.id, { name: "x".repeat(121) }),
    ).rejects.toMatchObject({ status: 422 });
  });
});
