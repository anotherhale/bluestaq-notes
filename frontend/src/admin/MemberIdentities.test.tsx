import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { FakeApiClient } from "../test/fakeApiClient";
import { AdminConsole } from "./AdminConsole";

const ALICE = "11111111-1111-1111-1111-111111111111";
const BOB = "22222222-2222-2222-2222-222222222222";
const CAROL = "33333333-3333-3333-3333-333333333333";

function labels() {
  const known: Record<string, string> = { [ALICE]: "Alice", [BOB]: "Bob", [CAROL]: "Carol" };
  return (userId: string) => known[userId] ?? userId.slice(0, 8);
}

function seed(
  members: { userId: string; role: "org_owner" | "org_admin" | "org_member" }[],
) {
  const client = new FakeApiClient();
  client.selectIdentity(ALICE);
  const org = client.seedOrganization({ members });
  return { client, org };
}

async function renderConsole(client: FakeApiClient, cacEnabled = false) {
  const result = render(
    <AdminConsole
      api={client}
      currentUserId={ALICE}
      cacEnabled={cacEnabled}
      userLabel={labels()}
    />,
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

describe("member external identities", () => {
  it("lists the IdP logins linked to a member", async () => {
    const { client, org } = seed([
      { userId: ALICE, role: "org_owner" },
      { userId: BOB, role: "org_member" },
    ]);
    client.seedExternalIdentity(BOB, "okta", "bob@idp");
    const { user } = await renderConsole(client);
    void org;

    await user.click(await screen.findByLabelText("Identities for Bob"));
    const panel = await screen.findByLabelText("External identities for Bob");
    expect(within(panel).getByText("okta")).toBeInTheDocument();
    expect(within(panel).getByText("bob@idp")).toBeInTheDocument();
  });

  it("associates a CAC by EDIPI and never renders the EDIPI", async () => {
    const { client, org } = seed([
      { userId: ALICE, role: "org_owner" },
      { userId: BOB, role: "org_member" },
    ]);
    const { user } = await renderConsole(client, true);

    await user.click(await screen.findByLabelText("Identities for Bob"));
    const panel = await screen.findByLabelText("External identities for Bob");
    await user.type(within(panel).getByLabelText("CAC EDIPI"), "1234567890");
    await user.click(within(panel).getByRole("button", { name: "Associate CAC" }));

    expect(await within(panel).findByText("cac")).toBeInTheDocument();
    expect(within(panel).queryByText("1234567890")).not.toBeInTheDocument();
    const { items } = await client.listMemberIdentities(org.id, BOB);
    expect(items).toHaveLength(1);
    expect(items[0]?.provider).toBe("cac");
    expect(items[0]?.subject).not.toContain("1234567890");
  });

  it("hides the CAC form when the deployment has CAC disabled", async () => {
    const { client } = seed([
      { userId: ALICE, role: "org_owner" },
      { userId: BOB, role: "org_member" },
    ]);
    const { user } = await renderConsole(client, false);

    await user.click(await screen.findByLabelText("Identities for Bob"));
    const panel = await screen.findByLabelText("External identities for Bob");
    expect(within(panel).queryByLabelText("CAC EDIPI")).not.toBeInTheDocument();
  });

  it("links a new identity and shows it without a reload", async () => {
    const { client, org } = seed([
      { userId: ALICE, role: "org_owner" },
      { userId: BOB, role: "org_member" },
    ]);
    const { user } = await renderConsole(client);

    await user.click(await screen.findByLabelText("Identities for Bob"));
    const panel = await screen.findByLabelText("External identities for Bob");
    await user.type(within(panel).getByLabelText("Identity provider"), "azure");
    await user.type(within(panel).getByLabelText("Identity subject"), "bob@azure");
    await user.click(within(panel).getByRole("button", { name: "Link identity" }));

    expect(await within(panel).findByText("bob@azure")).toBeInTheDocument();
    const { items } = await client.listMemberIdentities(org.id, BOB);
    expect(items.map((item) => `${item.provider}/${item.subject}`)).toEqual(["azure/bob@azure"]);
  });

  it("caps the subject at the server's 255-character limit", async () => {
    const { client } = seed([
      { userId: ALICE, role: "org_owner" },
      { userId: BOB, role: "org_member" },
    ]);
    const { user } = await renderConsole(client);

    await user.click(await screen.findByLabelText("Identities for Bob"));
    const panel = await screen.findByLabelText("External identities for Bob");
    const subjectInput = within(panel).getByLabelText("Identity subject");
    // A longer subject is a 422 from `ProviderSubject`; the field must not let
    // an operator type one and discover that on submit.
    await user.type(subjectInput, "s".repeat(300));
    expect((subjectInput as HTMLInputElement).value).toHaveLength(255);
  });

  it("unlinks an identity and reports the sessions it revoked", async () => {
    const { client } = seed([
      { userId: ALICE, role: "org_owner" },
      { userId: BOB, role: "org_member" },
    ]);
    client.seedExternalIdentity(BOB, "okta", "bob@idp", 1);
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    const { user } = await renderConsole(client);

    await user.click(await screen.findByLabelText("Identities for Bob"));
    const panel = await screen.findByLabelText("External identities for Bob");
    await user.click(
      within(panel).getByRole("button", { name: "Unlink okta identity from Bob" }),
    );

    expect(confirm).toHaveBeenCalled();
    expect(await within(panel).findByText("Unlinked. 1 live session was revoked.")).toBeInTheDocument();
    expect(within(panel).queryByText("bob@idp")).not.toBeInTheDocument();
    expect(within(panel).getByText("No external identities are linked.")).toBeInTheDocument();
  });

  it("does not unlink when the operator cancels the confirmation", async () => {
    const { client } = seed([
      { userId: ALICE, role: "org_owner" },
      { userId: BOB, role: "org_member" },
    ]);
    client.seedExternalIdentity(BOB, "okta", "bob@idp");
    vi.spyOn(window, "confirm").mockReturnValue(false);
    const { user } = await renderConsole(client);

    await user.click(await screen.findByLabelText("Identities for Bob"));
    const panel = await screen.findByLabelText("External identities for Bob");
    await user.click(
      within(panel).getByRole("button", { name: "Unlink okta identity from Bob" }),
    );
    expect(within(panel).getByText("bob@idp")).toBeInTheDocument();
  });

  it("says a failed read is unavailable instead of claiming there are no links", async () => {
    const { client } = seed([
      { userId: ALICE, role: "org_owner" },
      { userId: BOB, role: "org_member" },
    ]);
    vi.spyOn(client, "listMemberIdentities").mockRejectedValue(new Error("boom"));
    const { user } = await renderConsole(client);

    await user.click(await screen.findByLabelText("Identities for Bob"));
    const panel = await screen.findByLabelText("External identities for Bob");
    expect(await within(panel).findByText(/Could not load identities: boom/)).toBeInTheDocument();
    expect(within(panel).queryByText("No external identities are linked.")).not.toBeInTheDocument();
  });

  it("offers no identities control to a caller without manage_memberships", async () => {
    const { client } = seed([
      { userId: ALICE, role: "org_member" },
      { userId: BOB, role: "org_member" },
    ]);
    await renderConsole(client);
    await screen.findByText("Bob");
    expect(screen.queryByLabelText("Identities for Bob")).not.toBeInTheDocument();
  });

  it("lets an admin read a more privileged member's links but not change them", async () => {
    const { client } = seed([
      { userId: ALICE, role: "org_admin" },
      { userId: BOB, role: "org_owner" },
    ]);
    client.seedExternalIdentity(BOB, "okta", "owner@idp");
    const { user } = await renderConsole(client);

    await user.click(await screen.findByLabelText("Identities for Bob"));
    const panel = await screen.findByLabelText("External identities for Bob");
    expect(await within(panel).findByText("owner@idp")).toBeInTheDocument();
    expect(
      within(panel).queryByRole("button", { name: "Unlink okta identity from Bob" }),
    ).not.toBeInTheDocument();
    expect(within(panel).queryByRole("button", { name: "Link identity" })).not.toBeInTheDocument();
    expect(
      within(panel).getByText(/You cannot change the identities of Bob: the account outranks yours\./),
    ).toBeInTheDocument();
  });
});
