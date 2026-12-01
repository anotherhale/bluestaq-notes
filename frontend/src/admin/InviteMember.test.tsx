import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../api/errors";
import { FAKE_ALICE, FAKE_BOB, FAKE_CAROL, FakeApiClient } from "../test/fakeApiClient";
import { AdminConsole } from "./AdminConsole";

const labels = (userId: string) =>
  ({ [FAKE_ALICE]: "Alice", [FAKE_BOB]: "Bob", [FAKE_CAROL]: "Carol" })[userId] ??
  userId.slice(0, 8);

function seed(role: "org_owner" | "org_admin" | "org_member") {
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

async function renderConsole(client: FakeApiClient) {
  const result = render(
    <AdminConsole api={client} currentUserId={FAKE_ALICE} userLabel={labels} />,
  );
  await waitFor(() => {
    expect(screen.queryByText(/Loading organizations/)).not.toBeInTheDocument();
  });
  const user = userEvent.setup();
  return { ...result, user };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("member invitation", () => {
  it("offers no invite control to a caller without manage_memberships", async () => {
    const { client } = seed("org_member");
    await renderConsole(client);

    await screen.findByRole("table");
    expect(screen.queryByRole("button", { name: "Add member" })).not.toBeInTheDocument();
  });

  it("lists only users who are not already members", async () => {
    const { client } = seed("org_owner");
    const { user } = await renderConsole(client);

    await user.click(await screen.findByRole("button", { name: "Add member" }));
    const picker = await screen.findByLabelText("User to invite");
    await waitFor(() => {
      expect(within(picker).getAllByRole("option")).toHaveLength(2);
    });
    const options = within(picker)
      .getAllByRole("option")
      .map((option) => option.textContent);
    expect(options[1]).toContain("Carol");
    expect(options.join(" ")).not.toContain("Bob");
  });

  it("adds the member and shows the new row without a reload", async () => {
    const { client, org } = seed("org_owner");
    const { user } = await renderConsole(client);

    await user.click(await screen.findByRole("button", { name: "Add member" }));
    await user.selectOptions(await screen.findByLabelText("User to invite"), FAKE_CAROL);
    await user.selectOptions(screen.getByLabelText("Role for the new member"), "org_auditor");
    await user.click(screen.getByRole("button", { name: "Add to organization" }));

    expect(await screen.findByText(/Added Carol to the organization as Auditor\./)).toBeInTheDocument();
    // The roster row, not the picker option: the identities control exists only
    // for a member who is actually on the roster.
    expect(await screen.findByLabelText("Identities for Carol")).toBeInTheDocument();
    const roster = await client.listMembers(org.id);
    expect(roster.items.find((m) => m.user_id === FAKE_CAROL)?.role).toBe("org_auditor");
  });

  it("offers only roles at or below the caller's own rank", async () => {
    const { client } = seed("org_admin");
    const { user } = await renderConsole(client);

    await user.click(await screen.findByRole("button", { name: "Add member" }));
    const roleSelect = await screen.findByLabelText("Role for the new member");
    const options = within(roleSelect)
      .getAllByRole("option")
      .map((option) => option.textContent);
    expect(options).toContain("Administrator");
    expect(options).not.toContain("Owner");
  });

  it("shows a server refusal in place and keeps the form open", async () => {
    const { client } = seed("org_owner");
    vi.spyOn(client, "inviteMember").mockRejectedValue(
      new ApiError({
        message: "user is already a member of this organization",
        status: 422,
        code: "invalid_input",
      }),
    );
    const { user } = await renderConsole(client);

    await user.click(await screen.findByRole("button", { name: "Add member" }));
    await user.selectOptions(await screen.findByLabelText("User to invite"), FAKE_CAROL);
    await user.click(screen.getByRole("button", { name: "Add to organization" }));

    expect(
      await screen.findByText(/user is already a member of this organization/),
    ).toBeInTheDocument();
    // Said once, beside the fields — not also as a console banner.
    expect(screen.getAllByRole("alert")).toHaveLength(1);
    expect(screen.getByLabelText("User to invite")).toBeInTheDocument();
  });

  it("says the user list failed instead of showing an empty picker", async () => {
    const { client } = seed("org_owner");
    vi.spyOn(client, "listUsers").mockRejectedValue(
      new ApiError({ message: "backend unavailable", status: 503, code: "unavailable" }),
    );
    const { user } = await renderConsole(client);

    await user.click(await screen.findByRole("button", { name: "Add member" }));

    expect(await screen.findByText(/Could not load users: backend unavailable/)).toBeInTheDocument();
    expect(screen.queryByLabelText("User to invite")).not.toBeInTheDocument();
  });

  it("offers accounts past the first page of /users", async () => {
    // The route's default window is 20, so a single request would hide the 21st
    // account from the picker entirely.
    const extras = Array.from({ length: 23 }, (_, index) => ({
      id: `44444444-4444-4444-4444-${String(index).padStart(12, "0")}`,
      email: `extra-${index}@example.com`,
      display_name: `Extra ${index}`,
      status: "active" as const,
    }));
    const client = new FakeApiClient({
      users: [
        { id: FAKE_ALICE, email: "alice@example.com", display_name: "Alice", status: "active" },
        { id: FAKE_BOB, email: "bob@example.com", display_name: "Bob", status: "active" },
        ...extras,
      ],
    });
    client.selectIdentity(FAKE_ALICE);
    client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_owner" },
        { userId: FAKE_BOB, role: "org_member" },
      ],
    });
    const { user } = await renderConsole(client);

    await user.click(await screen.findByRole("button", { name: "Add member" }));
    const picker = await screen.findByLabelText("User to invite");

    await waitFor(() => {
      expect(within(picker).getAllByRole("option")).toHaveLength(extras.length + 1);
    });
    expect(within(picker).getByRole("option", { name: /Extra 22/ })).toBeInTheDocument();
  });

  it("says the list is capped rather than claiming everyone is already a member", async () => {
    const { client } = seed("org_owner");
    // A tenant larger than the walk can reach: 5000 accounts, all of them off
    // this roster. The console may say "the first N accounts", never "everyone
    // is already a member", because it never saw accounts past the cap.
    const accounts = Array.from({ length: 5000 }, (_, index) => ({
      id: `candidate-${index}`,
      email: `candidate-${index}@example.com`,
      display_name: `Candidate ${index}`,
    }));
    vi.spyOn(client, "listUsers").mockImplementation(async (query = {}) => {
      const offset = query.offset ?? 0;
      const limit = query.limit ?? 20;
      return {
        items: accounts.slice(offset, offset + limit),
        meta: { total: accounts.length, limit, offset },
      };
    });
    const { user } = await renderConsole(client);

    await user.click(await screen.findByRole("button", { name: "Add member" }));

    expect(await screen.findByText(/Showing the first 1000 accounts/)).toBeInTheDocument();
    expect(
      screen.queryByText(/Every user on the platform is already a member\./),
    ).not.toBeInTheDocument();
  });

  it("says the list is capped even when every account it saw is already a member", async () => {
    const { client } = seed("org_owner");
    // The roster holds every account the walk manages to see, and the server says
    // there are thousands more. "Every user on the platform is already a member"
    // would be a claim about accounts the console never fetched; the honest
    // statement is that the list is a capped prefix.
    vi.spyOn(client, "listUsers").mockImplementation(async (query = {}) => {
      const offset = query.offset ?? 0;
      const limit = query.limit ?? 20;
      return {
        items: [
          { id: FAKE_ALICE, email: "alice@example.com", display_name: "Alice" },
          { id: FAKE_BOB, email: "bob@example.com", display_name: "Bob" },
        ],
        meta: { total: 5000, limit, offset },
      };
    });
    const { user } = await renderConsole(client);

    await user.click(await screen.findByRole("button", { name: "Add member" }));

    expect(await screen.findByText(/Showing the first 2 accounts/)).toBeInTheDocument();
    expect(
      screen.queryByText(/Every user on the platform is already a member\./),
    ).not.toBeInTheDocument();
  });

  it("offers the accounts a single default page would have hidden", async () => {
    const { client } = seed("org_owner");
    // 30 candidates: the route's default window is 20, so a single unpaged read
    // hides ten accounts and the picker would look complete without them.
    const accounts = Array.from({ length: 30 }, (_, index) => ({
      id: `candidate-${index}`,
      email: `candidate-${index}@example.com`,
      display_name: `Candidate ${index}`,
    }));
    vi.spyOn(client, "listUsers").mockImplementation(async (query = {}) => {
      const offset = query.offset ?? 0;
      const limit = query.limit ?? 20;
      return {
        items: accounts.slice(offset, offset + limit),
        meta: { total: accounts.length, limit, offset },
      };
    });
    const { user } = await renderConsole(client);

    await user.click(await screen.findByRole("button", { name: "Add member" }));

    const picker = await screen.findByRole("combobox", { name: "User to invite" });
    expect(
      within(picker).queryByRole("option", { name: /Candidate 29/ }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/is capped/)).not.toBeInTheDocument();
  });

  it("walks the roster once while the form is open, not on every console re-render", async () => {
    // The form re-loads whenever its `loadCandidates` prop changes identity, so
    // the console must hand it the stable callback rather than a fresh arrow.
    // A wrapper made every console state change re-issue the whole paged walk.
    const { client } = seed("org_owner");
    const listUsers = vi.spyOn(client, "listUsers");
    const { user, rerender } = await renderConsole(client);

    await user.click(await screen.findByRole("button", { name: "Add member" }));
    await screen.findByLabelText("User to invite");
    const afterOpen = listUsers.mock.calls.length;
    expect(afterOpen).toBeGreaterThan(0);

    rerender(<AdminConsole api={client} currentUserId={FAKE_ALICE} userLabel={labels} />);

    expect(listUsers).toHaveBeenCalledTimes(afterOpen);
  });
});
