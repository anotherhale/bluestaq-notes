import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { FAKE_ALICE, FAKE_BOB, FakeApiClient } from "../test/fakeApiClient";
import { AdminAgents } from "./AdminAgents";

function labels() {
  return (userId: string) => {
    const known: Record<string, string> = {
      [FAKE_ALICE]: "Alice",
      [FAKE_BOB]: "Bob",
    };
    return known[userId] ?? userId.slice(0, 8);
  };
}

function setup(client: FakeApiClient): ReturnType<typeof render> {
  return render(<AdminAgents api={client} userLabel={labels()} />);
}

describe("AdminAgents", () => {
  it("lists only the caller's own agents", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedAgent(FAKE_ALICE, { displayName: "Alice Agent" });
    client.seedAgent(FAKE_BOB, { displayName: "Bob Secret Agent" });

    setup(client);

    const list = await screen.findByRole("list");
    expect(within(list).getByText("Alice Agent")).toBeInTheDocument();
    // Bob's agent must never appear: agent routes are owner-scoped.
    expect(screen.queryByText("Bob Secret Agent")).not.toBeInTheDocument();
  });

  it("opens a request for the capability the form actually shows", async () => {
    // Regression: the select falls back to the agent's first openable capability
    // when the current selection (default delete_note) is not held. The submit
    // path must resolve the same value, or the form displays "Share a note" while
    // submitting delete_note, which the server refuses with a 422 the reviewer
    // cannot reconcile with what they saw.
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedAgent(FAKE_ALICE, {
      displayName: "Sharer",
      capabilities: ["share_note"],
    });
    const user = userEvent.setup();
    setup(client);

    await screen.findByRole("heading", { name: "Sharer" });
    // The select must offer exactly the held sensitive capability.
    const select = screen.getByLabelText("Action") as HTMLSelectElement;
    expect(select.value).toBe("share_note");

    await user.type(screen.getByPlaceholderText("note:1234"), "note:7");
    await user.click(screen.getByRole("button", { name: "Open request" }));

    // The opened request carries the displayed capability, not the stale default.
    const table = await screen.findByRole("table");
    expect(within(table).getByText("note:7")).toBeInTheDocument();
    expect(within(table).getByText("Share a note")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("shows the empty state when the caller owns no agents", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    setup(client);
    expect(await screen.findByText("No agents yet")).toBeInTheDocument();
  });

  it("opens a request for a sensitive capability and lists it as pending", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedAgent(FAKE_ALICE, {
      displayName: "Worker",
      capabilities: ["delete_note", "read_note"],
    });

    const user = userEvent.setup();
    setup(client);

    await screen.findByRole("heading", { name: "Worker" });
    await user.type(screen.getByPlaceholderText("note:1234"), "note:42");
    await user.click(screen.getByRole("button", { name: "Open request" }));

    const table = await screen.findByRole("table");
    expect(within(table).getByText("note:42")).toBeInTheDocument();
    expect(within(table).getByText("Pending")).toBeInTheDocument();
    expect(within(table).getByText("Delete a note")).toBeInTheDocument();
  });

  it("shows a no-sensitive-capabilities notice when the agent holds none", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedAgent(FAKE_ALICE, { displayName: "Reader", capabilities: ["read_note"] });

    setup(client);

    await screen.findByRole("heading", { name: "Reader" });
    expect(screen.getByText(/holds no sensitive capabilities/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Open request" })).not.toBeInTheDocument();
  });

  it("approves a single-signature request and it leaves the pending queue", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const agent = client.seedAgent(FAKE_ALICE, { capabilities: ["delete_note"] });
    client.seedApproval(agent, { capability: "delete_note", resourceRef: "note:7" });

    const user = userEvent.setup();
    setup(client);

    const table = await screen.findByRole("table");
    expect(within(table).getByText("note:7")).toBeInTheDocument();

    await user.click(within(table).getByRole("button", { name: "Approve" }));

    // The pending queue re-queries; the approved request is no longer pending,
    // so the row disappears and the empty queue state takes over.
    await waitFor(() => expect(screen.queryByText("note:7")).not.toBeInTheDocument());
    expect(screen.getByText("No pending approvals")).toBeInTheDocument();
  });

  it("denies a request", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const agent = client.seedAgent(FAKE_ALICE, { capabilities: ["delete_note"] });
    client.seedApproval(agent, { capability: "delete_note", resourceRef: "note:9" });

    const user = userEvent.setup();
    setup(client);

    const table = await screen.findByRole("table");
    await user.click(within(table).getByRole("button", { name: "Deny" }));

    // Switch to the denied filter to confirm the decision landed.
    await user.selectOptions(screen.getByLabelText("Show"), "denied");
    const denied = await screen.findByRole("table");
    await waitFor(() => expect(within(denied).getByText("note:9")).toBeInTheDocument());
    expect(
      within(denied).getByText("Denied", { selector: ".agents__status" }),
    ).toBeInTheDocument();
  });

  it("surfaces a half-signed two-person request as awaiting a second approver", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const agent = client.seedAgent(FAKE_ALICE, { capabilities: ["delete_note"] });
    // A two-signature request the owner already signed once: it stays pending.
    client.seedApproval(agent, {
      capability: "delete_note",
      resourceRef: "note:two",
      requiredApprovals: 2,
      firstApprover: FAKE_ALICE,
    });

    setup(client);

    const table = await screen.findByRole("table");
    expect(within(table).getByText("Awaiting a second approver")).toBeInTheDocument();
    expect(within(table).getByText("Needs a different approver")).toBeInTheDocument();
    expect(within(table).getByText("First: Alice")).toBeInTheDocument();
  });

  it("lets a different human in a shared tenant supply the second signature", async () => {
    const client = new FakeApiClient();
    // Alice owns the agent; Bob is an admin in the same tenant.
    client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_member" },
        { userId: FAKE_BOB, role: "org_admin" },
      ],
    });
    const agent = client.seedAgent(FAKE_ALICE, { capabilities: ["delete_note"] });
    const approval = client.seedApproval(agent, {
      capability: "delete_note",
      resourceRef: "note:co",
      requiredApprovals: 2,
      firstApprover: FAKE_ALICE,
    });

    // Bob cannot *discover* Alice's approval (owner-only listing → 404)...
    client.selectIdentity(FAKE_BOB);
    await expect(client.listApprovalRequests(agent.id, "pending")).rejects.toMatchObject({
      status: 404,
    });
    // ...but with the id, he may supply the second signature and complete it.
    const decided = await client.decideApprovalRequest(approval.id, { approve: true });
    expect(decided.status).toBe("approved");
  });

  it("refuses a second signature from the same human who signed first", async () => {
    const client = new FakeApiClient();
    client.seedOrganization({
      members: [
        { userId: FAKE_ALICE, role: "org_member" },
        { userId: FAKE_BOB, role: "org_admin" },
      ],
    });
    const agent = client.seedAgent(FAKE_ALICE, { capabilities: ["delete_note"] });
    const approval = client.seedApproval(agent, {
      capability: "delete_note",
      resourceRef: "note:self",
      requiredApprovals: 2,
      firstApprover: FAKE_ALICE,
    });

    client.selectIdentity(FAKE_ALICE);
    await expect(
      client.decideApprovalRequest(approval.id, { approve: true }),
    ).rejects.toMatchObject({ status: 422 });
  });

  it("offers Revoke only for an approved, unspent request", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    const agent = client.seedAgent(FAKE_ALICE, { capabilities: ["delete_note"] });
    client.seedApproval(agent, {
      capability: "delete_note",
      resourceRef: "note:approved",
      requiredApprovals: 1,
      firstApprover: FAKE_ALICE,
    });

    const user = userEvent.setup();
    setup(client);

    // The default pending view has nothing (the request is approved), and no
    // Revoke control is offered anywhere while nothing is shown.
    await screen.findByText("No pending approvals");
    expect(screen.queryByRole("button", { name: "Revoke" })).not.toBeInTheDocument();

    // Switch to approved to see the revocable request.
    await user.selectOptions(screen.getByLabelText("Show"), "approved");
    await waitFor(() =>
      expect(screen.getByRole("table")).toHaveTextContent("note:approved"),
    );
    const approved = screen.getByRole("table");
    await user.click(within(approved).getByRole("button", { name: "Revoke" }));

    await waitFor(() => expect(screen.queryByText("note:approved")).not.toBeInTheDocument());
  });

  it("shows an error banner when the agents fail to load", async () => {
    const client = new FakeApiClient();
    client.selectIdentity(FAKE_ALICE);
    client.seedAgent(FAKE_ALICE, { capabilities: ["delete_note"] });
    client.failNetwork = true;

    setup(client);

    expect(await screen.findByRole("alert")).toBeInTheDocument();
  });
});
