import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { App } from "./App";
import { FAKE_ALICE, FakeApiClient } from "./test/fakeApiClient";

beforeEach(() => {
  window.localStorage.clear();
});

/**
 * A CAC/OIDC login produces a session cookie, not a demo identity. The
 * workspace must still resolve the user and read their notes; an
 * identity-gated fetch that only recognises `selectedIdentity()` would leave
 * the whole app empty for every real session.
 */
describe("App — ambient session", () => {
  it("loads the existing workspace for a CAC session without a demo identity", async () => {
    const api = new FakeApiClient({
      demoEnabled: false,
      cacEnabled: true,
      sessionUserId: FAKE_ALICE,
    });
    api.seedNote(FAKE_ALICE, "CAC session note");

    render(<App api={api} />);

    expect(await screen.findByText("CAC session note")).toBeInTheDocument();
    expect(screen.getByText("Alice Anderson")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Log out" })).toBeInTheDocument();
    expect(screen.queryByText("Log in with CAC")).not.toBeInTheDocument();
  });

  it("offers the session user's notes in the board tray", async () => {
    const api = new FakeApiClient({
      demoEnabled: false,
      cacEnabled: true,
      sessionUserId: FAKE_ALICE,
    });
    api.seedNote(FAKE_ALICE, "CAC session note");
    const user = userEvent.setup();

    render(<App api={api} />);
    await screen.findByText("CAC session note");

    await user.click(screen.getByRole("button", { name: "Board" }));
    await user.click(screen.getByRole("button", { name: "New board" }));
    const tray = screen.getByLabelText("Note tray");

    await waitFor(() => {
      expect(
        within(tray).getByRole("button", { name: "Add CAC session note to board" }),
      ).toBeInTheDocument();
    });
  });
});

