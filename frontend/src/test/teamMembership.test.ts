import { describe, expect, it } from "vitest";

import { FAKE_ALICE, FAKE_BOB, FAKE_CAROL, FakeApiClient } from "./fakeApiClient";

/**
 * The fake mirrors the backend's team-membership authorization and invariants.
 * These tests pin that mirror so the UI is exercised against a realistic
 * contract: the same read/write capabilities the server enforces, the
 * "team never substitutes for organization membership" rule, the soft-delete
 * roster filter, and the audit events a mutation writes.
 */
function setup(role: "org_owner" | "org_member" = "org_owner") {
  const client = new FakeApiClient();
  client.selectIdentity(FAKE_ALICE);
  const org = client.seedOrganization({
    members: [
      { userId: FAKE_ALICE, role },
      { userId: FAKE_BOB, role: "org_member" },
      { userId: FAKE_CAROL, role: "org_member" },
    ],
  });
  const [first] = client.teamsFor(org.id);
  if (!first) throw new Error("seedOrganization must create a team");
  return { client, org, team: first };
}

describe("FakeApiClient team membership", () => {
  it("lists active members of a team", async () => {
    const { client, org, team } = setup();
    client.seedTeamMember(team.id, FAKE_BOB, "team_lead");

    const roster = await client.listTeamMembers(org.id, team.id);
    expect(roster.items).toHaveLength(1);
    expect(roster.items[0]).toMatchObject({ user_id: FAKE_BOB, role: "team_lead", status: "active" });
  });

  it("lets a plain member read the roster (view_organization) but not modify it", async () => {
    const { client, org, team } = setup("org_member");
    client.selectIdentity(FAKE_BOB);

    await expect(client.listTeamMembers(org.id, team.id)).resolves.toBeDefined();
    await expect(
      client.addTeamMember(org.id, team.id, { user_id: FAKE_CAROL }),
    ).rejects.toMatchObject({ status: 403 });
    await expect(client.removeTeamMember(org.id, team.id, FAKE_CAROL)).rejects.toMatchObject({
      status: 403,
    });
  });

  it("refuses to add a person who is not an active organization member", async () => {
    const { client, org, team } = setup();
    // Dave is a known demo user but not a member of this organization.
    await expect(
      client.addTeamMember(org.id, team.id, { user_id: "44444444-4444-4444-4444-444444444444" }),
    ).rejects.toMatchObject({ status: 422 });
  });

  it("refuses to add a suspended organization member", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const org = client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_BOB, role: "org_member", status: "suspended" },
      ],
    });
    const [suspendedTeam] = client.teamsFor(org.id);
    if (!suspendedTeam) throw new Error("seedOrganization must create a team");
    await expect(
      client.addTeamMember(org.id, suspendedTeam.id, { user_id: FAKE_BOB }),
    ).rejects.toMatchObject({ status: 422 });
  });

  it("refuses to duplicate an active team membership", async () => {
    const { client, org, team } = setup();
    client.seedTeamMember(team.id, FAKE_BOB);
    await expect(
      client.addTeamMember(org.id, team.id, { user_id: FAKE_BOB }),
    ).rejects.toMatchObject({ status: 422 });
  });

  it("revives a soft-deleted membership instead of creating a second row", async () => {
    const { client, org, team } = setup();
    await client.addTeamMember(org.id, team.id, { user_id: FAKE_BOB });
    await client.removeTeamMember(org.id, team.id, FAKE_BOB);
    expect((await client.listTeamMembers(org.id, team.id)).items).toHaveLength(0);

    await client.addTeamMember(org.id, team.id, { user_id: FAKE_BOB, role: "team_lead" });
    const roster = await client.listTeamMembers(org.id, team.id);
    expect(roster.items).toHaveLength(1);
    expect(roster.items[0]).toMatchObject({ user_id: FAKE_BOB, role: "team_lead" });
  });

  it("excludes a removed member from the roster (soft delete)", async () => {
    const { client, org, team } = setup();
    await client.addTeamMember(org.id, team.id, { user_id: FAKE_BOB });
    await client.removeTeamMember(org.id, team.id, FAKE_BOB);
    expect((await client.listTeamMembers(org.id, team.id)).items).toHaveLength(0);
  });

  it("returns 404 when removing someone who is not on the team", async () => {
    const { client, org, team } = setup();
    await expect(client.removeTeamMember(org.id, team.id, FAKE_CAROL)).rejects.toMatchObject({
      status: 404,
    });
  });

  it("treats a team from another organization as absent (404)", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const orgA = client.seedOrganization({ name: "A", slug: "a", members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
    const orgB = client.seedOrganization({ name: "B", slug: "b", members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
    const [teamA] = client.teamsFor(orgA.id);
    if (!teamA) throw new Error("seedOrganization must create a team");
    await expect(client.listTeamMembers(orgB.id, teamA.id)).rejects.toMatchObject({ status: 404 });
  });

  it("records team_member.added and team_member.removed in the audit trail", async () => {
    const { client, org, team } = setup();
    await client.addTeamMember(org.id, team.id, { user_id: FAKE_BOB });
    await client.removeTeamMember(org.id, team.id, FAKE_BOB);

    const added = await client.listAuditEvents(org.id, { action: "team_member.added" });
    expect(added.items.map((e) => e.action)).toEqual(["team_member.added"]);
    const [addedEvent] = added.items;
    expect(addedEvent?.metadata).toMatchObject({ team_id: team.id, user_id: FAKE_BOB });

    const removed = await client.listAuditEvents(org.id, { action: "team_member.removed" });
    expect(removed.items.map((e) => e.action)).toEqual(["team_member.removed"]);
  });
});
