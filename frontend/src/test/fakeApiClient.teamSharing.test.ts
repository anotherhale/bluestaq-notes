import { describe, expect, it } from "vitest";

import { FakeApiClient, FAKE_ALICE, FAKE_BOB } from "./fakeApiClient";

describe("FakeApiClient team note sharing", () => {
  it("grants access to active team members and removes it when membership ends", async () => {
    const api = new FakeApiClient();
    api.selectIdentity(FAKE_ALICE);
    const note = api.seedNote(FAKE_ALICE, "Engineering plan", "private details");
    const organization = api.seedOrganization({
      name: "Acme",
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_BOB, role: "org_member" },
      ],
    });
    const team = api.seedTeam(organization.id, "Engineering");
    const membership = api.seedTeamMember(team.id, FAKE_BOB);

    api.selectIdentity(FAKE_BOB);
    await expect(api.getNote(note.id)).rejects.toMatchObject({ status: 404 });
    api.selectIdentity(FAKE_ALICE);

    const organizations = await api.listOrganizations();
    expect(organizations.items.map((item) => item.id)).toContain(organization.id);
    expect((await api.listTeams(organization.id)).items.map((item) => item.id)).toContain(team.id);

    await api.grantTeamPermission(note.id, { team_id: team.id, permission: "read" });
    api.selectIdentity(FAKE_BOB);
    const shared = await api.getNote(note.id);
    expect(shared.caller_permission).toBe("read");
    await expect(
      api.updateNote(note.id, { title: "Changed", content: "changed", version: 1 }),
    ).rejects.toMatchObject({ status: 403 });

    membership.status = "suspended";
    await expect(api.getNote(note.id)).rejects.toMatchObject({ status: 404 });
  });

  it("supports WRITE, downgrade, listing, and revocation for the note owner", async () => {
    const api = new FakeApiClient();
    api.selectIdentity(FAKE_ALICE);
    const note = api.seedNote(FAKE_ALICE, "Engineering plan");
    const organization = api.seedOrganization({
      name: "Acme",
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_BOB, role: "org_member" },
      ],
    });
    const team = api.seedTeam(organization.id, "Engineering", [FAKE_BOB]);

    await api.grantTeamPermission(note.id, { team_id: team.id, permission: "write" });
    api.selectIdentity(FAKE_BOB);
    await api.updateNote(note.id, { title: "Updated", content: "new", version: 1 });

    api.selectIdentity(FAKE_ALICE);
    await api.grantTeamPermission(note.id, { team_id: team.id, permission: "read" });
    const listed = await api.listTeamPermissions(note.id);
    expect(listed.items).toHaveLength(1);
    expect(listed.items[0]?.permission).toBe("read");

    await api.revokeTeamPermission(note.id, team.id);
    expect((await api.listTeamPermissions(note.id)).items).toEqual([]);
    api.selectIdentity(FAKE_BOB);
    await expect(api.getNote(note.id)).rejects.toMatchObject({ status: 404 });
  });

  it("rejects sharing with a team when the owner is outside its organization", async () => {
    const api = new FakeApiClient();
    api.selectIdentity(FAKE_ALICE);
    const note = api.seedNote(FAKE_ALICE, "Private");
    const organization = api.seedOrganization({
      name: "Other org",
      members: [{ userId: FAKE_BOB, role: "org_owner" }],
    });
    const team = api.seedTeam(organization.id, "Other team", [FAKE_BOB]);

    await expect(
      api.grantTeamPermission(note.id, { team_id: team.id, permission: "read" }),
    ).rejects.toMatchObject({ status: 422 });
  });
});
