import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "../api/errors";
import type { MembershipList } from "../api/types";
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

async function renderConsole(client: FakeApiClient, currentUserId: string = FAKE_ALICE) {
  const result = render(
    <AdminConsole api={client} currentUserId={currentUserId} userLabel={labels()} />,
  );
  // Wait for the organization list (or an empty/error state) to settle.
  await waitFor(() => {
    expect(screen.queryByText(/Loading organizations/)).not.toBeInTheDocument();
  });
  return result;
}

describe("AdminConsole", () => {
  it("shows an empty state when the caller belongs to no organization", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    await renderConsole(client);
    expect(screen.getByText("No organizations")).toBeInTheDocument();
  });

  it("lists organizations the caller belongs to and selects the first", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({ name: "Acme", members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
    await renderConsole(client);

    expect(screen.getByRole("heading", { name: "Acme" })).toBeInTheDocument();
    // The caller's own role is shown from the server-computed caller_role.
    expect(screen.getByText(/Your role: Owner/)).toBeInTheDocument();
  });

  it("does not list an organization the caller does not belong to", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({ name: "Acme", members: [{ userId: FAKE_BOB, role: "org_owner" }] });
    await renderConsole(client);
    expect(screen.getByText("No organizations")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Acme" })).not.toBeInTheDocument();
  });

  it("renders the member directory with roles", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_BOB, role: "org_member" },
      ],
    });
    await renderConsole(client);

    await waitFor(() =>
      expect(screen.getByText("Bob", { selector: ".admin__member-name" })).toBeInTheDocument(),
    );
    expect(screen.getByText("Alice", { selector: ".admin__member-name" })).toBeInTheDocument();
  });

  it("offers role controls to an administrator and changes a member's role", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_BOB, role: "org_member" },
      ],
    });
    await renderConsole(client);

    const select = await screen.findByLabelText("Role for Bob");
    expect(select).toHaveValue("org_member");

    const user = userEvent.setup();
    await user.selectOptions(select, "org_admin");

    await waitFor(() => {
      expect(screen.getByLabelText("Role for Bob")).toHaveValue("org_admin");
    });
  });

  it("shows roles as static text (no selector) to a caller without manage_roles", async () => {
    const client = new FakeApiClient();
    // An auditor can view the roster but cannot manage roles.
    client.selectIdentity(FAKE_CAROL);
    client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_CAROL, role: "org_auditor" },
      ],
    });
    await renderConsole(client, FAKE_CAROL);

    await waitFor(() => expect(screen.getByText("Alice")).toBeInTheDocument());
    expect(screen.queryByLabelText("Role for Alice")).not.toBeInTheDocument();
    // Alice's role is still visible, just not editable.
    expect(screen.getByText("Owner")).toBeInTheDocument();
  });

  it("does not offer a role control for the caller's own row", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_BOB, role: "org_member" },
      ],
    });
    await renderConsole(client);

    await waitFor(() =>
      expect(screen.getByText("Bob", { selector: ".admin__member-name" })).toBeInTheDocument(),
    );
    expect(screen.queryByLabelText("Role for Alice")).not.toBeInTheDocument();
    expect(screen.getByText("You")).toBeInTheDocument();
  });

  it("switches to the structure view and renders units and teams", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
    await renderConsole(client);

    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Structure" }));

    expect(await screen.findByText("Engineering")).toBeInTheDocument();
    expect(screen.getByText("Platform")).toBeInTheDocument();
  });

  it("ignores a stale detail response when the user switches organizations mid-load", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const orgA = client.seedOrganization({
      name: "Org A",
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_BOB, role: "org_member" },
      ],
    });
    client.seedOrganization({
      name: "Org B",
      members: [{ userId: FAKE_ALICE, role: "org_owner" }],
    });

    // Hold Org A's member read open so Org B's (immediate) read wins the race,
    // then release A's stale response.
    let releaseA: (value: MembershipList) => void = () => {};
    const realListMembers = client.listMembers.bind(client);
    const spy = vi.spyOn(client, "listMembers").mockImplementation((organizationId) => {
      if (organizationId === orgA.id) {
        return new Promise<MembershipList>((resolve) => {
          releaseA = resolve;
        });
      }
      return realListMembers(organizationId);
    });

    render(<AdminConsole api={client} currentUserId={FAKE_ALICE} userLabel={labels()} />);

    const orgBButton = await screen.findByRole("button", { name: /Org B/ });
    const user = userEvent.setup();
    await user.click(orgBButton);

    // Org B has only Alice; Bob must never appear from Org A's stale response.
    await waitFor(() => expect(screen.getByText("Alice")).toBeInTheDocument());
    releaseA(await realListMembers(orgA.id));
    await new Promise((r) => setTimeout(r, 20));

    expect(screen.queryByText("Bob")).not.toBeInTheDocument();
    spy.mockRestore();
  });

  it("surfaces a permission error from the server in the UI when a write is rejected", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_BOB, role: "org_member" },
      ],
    });
    // The UI offers the control (Alice has manage_roles), but the server can
    // still reject the write; the console must show the error, not crash.
    vi.spyOn(client, "changeMemberRole").mockRejectedValueOnce(
      new ApiError({ message: "you do not have permission to manage roles", status: 403 }),
    );

    await renderConsole(client);

    const select = await screen.findByLabelText("Role for Bob");
    const user = userEvent.setup();
    await user.selectOptions(select, "org_admin");

    expect(
      await screen.findByText("You do not have permission to do that."),
    ).toBeInTheDocument();
    // The optimistic change did not stick.
    expect(screen.getByLabelText("Role for Bob")).toHaveValue("org_member");
  });

  it("suspends an active member through the UI and reflects the new status", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_BOB, role: "org_member" },
      ],
    });
    await renderConsole(client);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Suspend" }));

    await waitFor(() => expect(screen.getByText("Suspended")).toBeInTheDocument());
    // The row now offers Reactivate, not Suspend.
    expect(screen.getByRole("button", { name: "Reactivate" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Suspend" })).not.toBeInTheDocument();
  });

  it("deprovisions a member only after confirmation", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_BOB, role: "org_member" },
      ],
    });
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    await renderConsole(client);

    const user = userEvent.setup();
    const bobRow = () => screen.getByRole("row", { name: /Bob/ });
    // Declining the confirmation must not change anything.
    await user.click(within(bobRow()).getByRole("button", { name: "Deprovision" }));
    expect(confirm).toHaveBeenCalled();
    expect(within(bobRow()).getByText("Active")).toBeInTheDocument();

    // Accepting performs the terminal action.
    confirm.mockReturnValue(true);
    await user.click(within(bobRow()).getByRole("button", { name: "Deprovision" }));
    await waitFor(() =>
      expect(within(bobRow()).getByText("Deprovisioned")).toBeInTheDocument(),
    );
    confirm.mockRestore();
  });

  it("hides lifecycle controls when the caller lacks manage_memberships", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_BOB);
    client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_BOB, role: "org_auditor" },
      ],
    });
    await renderConsole(client, FAKE_BOB);

    // The auditor can read the roster but sees no lifecycle buttons.
    expect(await screen.findByText("Alice")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Suspend" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Deprovision" })).not.toBeInTheDocument();
  });

  it("surfaces the server's refusal of a rejected state change as a banner", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_BOB, role: "org_member" },
      ],
    });
    // The console never offers self-actions, so a non-self target can never be
    // the last administrator through the UI alone. Simulate the server's
    // rejection of a state change (422) to prove the banner path, not a crash.
    vi.spyOn(client, "suspendMember").mockRejectedValueOnce(
      new ApiError({
        message: "cannot remove the last administrator of the organization",
        status: 422,
      }),
    );
    await renderConsole(client);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Suspend" }));
    expect(
      await screen.findByText("cannot remove the last administrator of the organization"),
    ).toBeInTheDocument();
    // The row is unchanged: Bob still shows Suspend, not Reactivate.
    expect(screen.getByRole("button", { name: "Suspend" })).toBeInTheDocument();
  });

  it("assigns a reporting line to a member and reflects it", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_BOB, role: "org_member" },
        { userId: FAKE_CAROL, role: "org_member" },
      ],
    });
    await renderConsole(client);

    const select = await screen.findByLabelText("Manager for Bob");
    expect(select).toHaveValue("");

    const user = userEvent.setup();
    await user.selectOptions(select, FAKE_CAROL);

    await waitFor(() =>
      expect(screen.getByLabelText("Manager for Bob")).toHaveValue(FAKE_CAROL),
    );
  });

  it("clears a member's reporting line back to none", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        // Seed an existing reporting line: Bob reports to Carol.
        { userId: FAKE_BOB, role: "org_member", managerUserId: FAKE_CAROL },
        { userId: FAKE_CAROL, role: "org_member" },
      ],
    });
    await renderConsole(client);

    const select = await screen.findByLabelText("Manager for Bob");
    expect(select).toHaveValue(FAKE_CAROL);

    const user = userEvent.setup();
    await user.selectOptions(select, "");

    await waitFor(() => expect(screen.getByLabelText("Manager for Bob")).toHaveValue(""));
  });

  it("hides the manager control from a caller without manage_memberships", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_BOB);
    client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_BOB, role: "org_auditor" },
      ],
    });
    await renderConsole(client, FAKE_BOB);

    expect(await screen.findByText("Alice")).toBeInTheDocument();
    expect(screen.queryByLabelText("Manager for Alice")).not.toBeInTheDocument();
  });

  it("shows an inactive manager rather than misreporting the line as none", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        // Bob still reports to Carol, but Carol is no longer an active member,
        // so she is not a selectable candidate.
        { userId: FAKE_BOB, role: "org_member", managerUserId: FAKE_CAROL },
        { userId: FAKE_CAROL, role: "org_member", status: "suspended" },
      ],
    });
    await renderConsole(client);

    const select = await screen.findByLabelText("Manager for Bob");
    expect(select).toHaveValue(FAKE_CAROL);
    expect(within(select).getByText("Carol (inactive)")).toBeInTheDocument();
  });

  it("refuses a reporting line that would create a cycle (server rule, real fake)", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_BOB, role: "org_member" },
        // Carol already reports to Bob, so making Carol Bob's manager closes a loop.
        { userId: FAKE_CAROL, role: "org_member", managerUserId: FAKE_BOB },
      ],
    });
    await renderConsole(client);

    const user = userEvent.setup();
    await user.selectOptions(await screen.findByLabelText("Manager for Bob"), FAKE_CAROL);
    expect(
      await screen.findByText("this reporting line would create a cycle"),
    ).toBeInTheDocument();
    // The row is unchanged: Bob still has no manager.
    expect(screen.getByLabelText("Manager for Bob")).toHaveValue("");
  });

  it("creates a unit through the structure view (real fake, capability-gated)", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
    await renderConsole(client);

    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Structure" }));
    await user.click(await screen.findByRole("button", { name: "New unit" }));

    await user.type(screen.getByLabelText("Unit name"), "Operations");
    // The slug is derived from the name, matching the server's rule.
    expect(screen.getByLabelText("Unit slug")).toHaveValue("operations");
    await user.click(screen.getByRole("button", { name: "Create unit" }));

    expect(await screen.findByRole("heading", { name: /Operations/ })).toBeInTheDocument();
  });

  it("hides structure editing from a caller without manage_units", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_member" }] });
    await renderConsole(client);

    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Structure" }));
    await screen.findByText("Engineering");

    expect(screen.queryByRole("button", { name: "New unit" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Parent of Engineering")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Team name")).not.toBeInTheDocument();
  });

  it("excludes a unit's own descendants from its re-parent options (no cycle offered)", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
    await renderConsole(client);

    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Structure" }));
    await screen.findByText("Engineering");

    // Add a child unit under Engineering, then re-open the structure view.
    await user.click(screen.getByRole("button", { name: "New unit" }));
    await user.type(screen.getByLabelText("Unit name"), "Child");
    await user.selectOptions(screen.getByLabelText("Unit parent"), "Engineering");
    await user.click(screen.getByRole("button", { name: "Create unit" }));
    await screen.findByText("Child");

    // The parent selector for Engineering must not offer Engineering or its child.
    const parentSelect = screen.getByLabelText("Parent of Engineering");
    expect(within(parentSelect).queryByRole("option", { name: "Engineering" })).toBeNull();
    expect(within(parentSelect).queryByRole("option", { name: "Child" })).toBeNull();
  });

  it("keeps the create form open and preserves input when the server rejects it", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    // The seed already contains a unit with slug "engineering"; reusing it must
    // be rejected by the fake exactly as the server would (422), and the form
    // must not close or discard what the user typed.
    client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
    await renderConsole(client);

    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Structure" }));
    await user.click(await screen.findByRole("button", { name: "New unit" }));

    await user.type(screen.getByLabelText("Unit name"), "Engineering");
    await user.click(screen.getByRole("button", { name: "Create unit" }));

    expect(
      await screen.findByText("a unit with this slug already exists in the organization"),
    ).toBeInTheDocument();
    // Form still open with the typed name intact.
    expect(screen.getByLabelText("Unit name")).toHaveValue("Engineering");
  });

  it("creates a team inside a unit (real fake, manage_teams)", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
    await renderConsole(client);

    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Structure" }));
    await screen.findByText("Engineering");

    await user.type(screen.getByLabelText("Team name"), "Growth");
    await user.click(screen.getByRole("button", { name: "Add team" }));

    expect(await screen.findByText("Growth")).toBeInTheDocument();
  });

  it("renames a unit from the structure view, keeping its slug", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const org = client.seedOrganization({
      members: [{ userId: FAKE_ALICE, role: "org_owner" }],
    });
    await renderConsole(client);

    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Structure" }));
    await user.click(await screen.findByRole("button", { name: "Rename Engineering" }));

    const field = screen.getByLabelText("New name for Engineering");
    await user.clear(field);
    await user.type(field, "Product Engineering");
    await user.click(screen.getByRole("button", { name: "Save name" }));

    expect(
      await screen.findByRole("heading", { name: /Product Engineering/ }),
    ).toBeInTheDocument();
    // The rename is persisted, not only echoed into local component state.
    const units = await client.listOrgUnits(org.id);
    expect(units.items.map((u) => [u.name, u.slug])).toEqual([["Product Engineering", "engineering"]]);
  });

  it("renames a team from the structure view", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const org = client.seedOrganization({
      members: [{ userId: FAKE_ALICE, role: "org_owner" }],
    });
    await renderConsole(client);

    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Structure" }));
    await user.click(await screen.findByRole("button", { name: "Rename Platform" }));

    const field = screen.getByLabelText("New name for Platform");
    await user.clear(field);
    await user.type(field, "Platform Core");
    await user.click(screen.getByRole("button", { name: "Save name" }));

    expect(await screen.findByText("Platform Core")).toBeInTheDocument();
    const teams = await client.listTeams(org.id);
    expect(teams.items.map((t) => [t.name, t.slug])).toEqual([["Platform Core", "platform"]]);
  });

  it("will not submit a blank or unchanged name", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
    await renderConsole(client);

    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Structure" }));
    await user.click(await screen.findByRole("button", { name: "Rename Engineering" }));

    const save = screen.getByRole("button", { name: "Save name" });
    // Unchanged: nothing to save, so the control cannot burn a version bump.
    expect(save).toBeDisabled();

    const field = screen.getByLabelText("New name for Engineering");
    await user.clear(field);
    await user.type(field, "   ");
    expect(save).toBeDisabled();
  });

  it("hides the rename controls from a caller without the matching capability", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_member" }] });
    await renderConsole(client);

    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Structure" }));
    await screen.findByText("Engineering");

    expect(screen.queryByRole("button", { name: "Rename Engineering" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Rename Platform" })).not.toBeInTheDocument();
  });

  it("keeps a rejected rename's draft open with the error shown", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_owner" }] });
    await renderConsole(client);

    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Structure" }));
    await user.click(await screen.findByRole("button", { name: "Rename Engineering" }));

    // 121 characters: the form allows the keystrokes (it only refuses a blank
    // or unchanged name), so the refusal has to come from the server.
    const tooLong = "E".repeat(121);
    const field = screen.getByLabelText("New name for Engineering");
    await user.clear(field);
    await user.type(field, tooLong);
    await user.click(screen.getByRole("button", { name: "Save name" }));

    expect(await screen.findByRole("alert")).toBeInTheDocument();
    // The draft survives the rejection: closing the form would throw away what
    // the operator typed, which is the defect NEX-123 had to fix for creation.
    expect(screen.getByLabelText("New name for Engineering")).toHaveValue(tooLong);
    const units = await client.listOrgUnits(
      (await client.listMyOrganizations()).items[0]!.id,
    );
    expect(units.items.map((u) => u.name)).toEqual(["Engineering"]);
  });

  it("shows the Audit log tab to a caller holding view_audit", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_auditor" }] });
    await renderConsole(client);

    // An auditor has view_audit but no management capability.
    expect(screen.getByRole("tab", { name: "Audit log" })).toBeInTheDocument();
  });

  it("hides the Audit log tab from a member without view_audit", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({ members: [{ userId: FAKE_ALICE, role: "org_member" }] });
    await renderConsole(client);

    // An ordinary member can see the organization but not its audit trail; the
    // console must not present a tab the server would reject with 403.
    expect(screen.queryByRole("tab", { name: "Audit log" })).not.toBeInTheDocument();
  });

  it("does not offer Export to an auditor who holds view_audit but not export_audit", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const org = client.seedOrganization({
      members: [{ userId: FAKE_ALICE, role: "org_auditor" }],
    });
    client.seedAuditEvent({
      organizationId: org.id,
      actorUserId: FAKE_ALICE,
      action: "member.invited",
    });
    await renderConsole(client);

    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Audit log" }));
    await screen.findByRole("table");

    // The whole point of separating export_audit from view_audit: an auditor may
    // read the trail but the console must not offer a bulk extract it knows the
    // server will refuse.
    expect(screen.queryByRole("button", { name: /export csv/i })).not.toBeInTheDocument();
  });

  it("offers Export to an owner, whose export_audit capability the server grants", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const org = client.seedOrganization({
      members: [{ userId: FAKE_ALICE, role: "org_owner" }],
    });
    client.seedAuditEvent({
      organizationId: org.id,
      actorUserId: FAKE_ALICE,
      action: "member.invited",
    });
    await renderConsole(client);

    const user = userEvent.setup();
    await user.click(screen.getByRole("tab", { name: "Audit log" }));
    await screen.findByRole("table");

    expect(screen.getByRole("button", { name: /export csv/i })).toBeInTheDocument();
  });
});
