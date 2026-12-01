import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { ApiError } from "../api/errors";
import type { TeamMembershipList } from "../api/types";
import { FAKE_ALICE, FAKE_BOB, FAKE_CAROL, FakeApiClient } from "../test/fakeApiClient";
import { AdminConsole } from "./AdminConsole";

function labels() {
  return (userId: string) => {
    const known: Record<string, string> = {
      [FAKE_ALICE]: "Alice",
      [FAKE_BOB]: "Bob",
      [FAKE_CAROL]: "Carol",
    };
    return known[userId] ?? userId.slice(0, 8);
  };
}

async function renderStructure(client: FakeApiClient, currentUserId: string = FAKE_ALICE) {
  const result = render(
    <AdminConsole api={client} currentUserId={currentUserId} userLabel={labels()} />,
  );
  await waitFor(() => {
    expect(screen.queryByText(/Loading organizations/)).not.toBeInTheDocument();
  });
  const user = userEvent.setup();
  await user.click(screen.getByRole("tab", { name: "Structure" }));
  await screen.findByText("Platform");
  return { ...result, user };
}

function seedOrgWithTeam(role: "org_owner" | "org_member" = "org_owner") {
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

describe("team roster (structure tab)", () => {
  it("shows an empty roster message for a team with no members", async () => {
    const { client } = seedOrgWithTeam();
    await renderStructure(client);
    expect(await screen.findByText("No members on this team yet.")).toBeInTheDocument();
  });

  it("renders the roster with display names and a lead marker", async () => {
    const { client, team } = seedOrgWithTeam();
    client.seedTeamMember(team.id, FAKE_BOB, "team_lead");
    await renderStructure(client);

    const roster = await screen.findByLabelText("Members of Platform");
    expect(within(roster).getByText("Bob")).toBeInTheDocument();
    expect(within(roster).getByText("Lead")).toBeInTheDocument();
  });

  it("adds a member to a team (manage_teams)", async () => {
    const { client, org, team } = seedOrgWithTeam();
    const { user } = await renderStructure(client);

    const select = await screen.findByLabelText("Member to add to Platform");
    await user.selectOptions(select, FAKE_BOB);
    await user.click(screen.getByRole("button", { name: "Add to team" }));

    const roster = await screen.findByLabelText("Members of Platform");
    expect(within(roster).getByText("Bob")).toBeInTheDocument();
    // The change reached the backend, not just local state.
    const persisted = await client.listTeamMembers(org.id, team.id);
    expect(persisted.items.map((m) => m.user_id)).toEqual([FAKE_BOB]);
  });

  it("adds a member with the selected team role", async () => {
    const { client, org, team } = seedOrgWithTeam();
    const { user } = await renderStructure(client);

    await user.selectOptions(await screen.findByLabelText("Member to add to Platform"), FAKE_BOB);
    await user.selectOptions(
      screen.getByLabelText("Role for new member of Platform"),
      "team_lead",
    );
    await user.click(screen.getByRole("button", { name: "Add to team" }));

    const roster = await screen.findByLabelText("Members of Platform");
    expect(within(roster).getByText("Lead")).toBeInTheDocument();
    const persisted = await client.listTeamMembers(org.id, team.id);
    const [persistedMember] = persisted.items;
    expect(persistedMember).toMatchObject({ user_id: FAKE_BOB, role: "team_lead" });
  });

  it("removes a member from a team (manage_teams)", async () => {
    const { client, org, team } = seedOrgWithTeam();
    client.seedTeamMember(team.id, FAKE_BOB);
    const { user } = await renderStructure(client);

    await screen.findByLabelText("Members of Platform");
    await user.click(screen.getByRole("button", { name: "Remove Bob from Platform" }));

    await waitFor(() =>
      expect(screen.queryByLabelText("Members of Platform")).not.toBeInTheDocument(),
    );
    expect(screen.getByText("No members on this team yet.")).toBeInTheDocument();
    // The removal reached the backend, not just local state.
    const persisted = await client.listTeamMembers(org.id, team.id);
    expect(persisted.items).toHaveLength(0);
  });

  it("does not offer an existing member as an add candidate", async () => {
    const { client, team } = seedOrgWithTeam();
    client.seedTeamMember(team.id, FAKE_BOB);
    await renderStructure(client);

    const select = await screen.findByLabelText("Member to add to Platform");
    expect(within(select).queryByRole("option", { name: "Bob" })).toBeNull();
    // Carol is still addable.
    expect(within(select).getByRole("option", { name: "Carol" })).toBeInTheDocument();
  });

  it("shows the roster but no add/remove controls to a caller without manage_teams", async () => {
    const { client, team } = seedOrgWithTeam("org_member");
    client.seedTeamMember(team.id, FAKE_BOB);
    await renderStructure(client, FAKE_ALICE);

    const roster = await screen.findByLabelText("Members of Platform");
    expect(within(roster).getByText("Bob")).toBeInTheDocument();
    expect(screen.queryByLabelText("Member to add to Platform")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Remove / })).not.toBeInTheDocument();
  });

  it("reports a failed roster read instead of rendering the team as empty", async () => {
    class FailingRosterClient extends FakeApiClient {
      override async listTeamMembers(): Promise<TeamMembershipList> {
        throw new ApiError({ message: "roster read failed", status: 500 });
      }
    }
    const client = new FailingRosterClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });

    await renderStructure(client);

    expect(await screen.findByText("roster read failed")).toBeInTheDocument();
    // The structure still renders; the unknown roster is not presented as empty.
    expect(screen.getByText("Platform")).toBeInTheDocument();
    expect(screen.getByText("Roster unavailable.")).toBeInTheDocument();
    expect(screen.queryByText("No members on this team yet.")).not.toBeInTheDocument();
    // Without a known roster the add form cannot exclude existing members.
    expect(screen.queryByLabelText("Member to add to Platform")).not.toBeInTheDocument();
  });
});
