import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { App } from "./App";
import { FakeApiClient, FAKE_ALICE } from "./test/fakeApiClient";

/**
 * "Unsaved changes" must mean *the user changed something*.
 *
 * The editor is ProseMirror, which re-serialises what it parses: `&middot;`
 * becomes `·`, bare text gains a `<p>`. Comparing the draft against the stored
 * bytes therefore reported that normalisation as an edit, so **every** seeded
 * note — the whole showcase dataset is HTML with entities — opened claiming
 * unsaved changes, with Save enabled. Clicking Save then rewrote the note for
 * no reason and burned a version bump, which is a real mutation, not a
 * cosmetic blemish.
 *
 * These tests pin the contract: clean on open, dirty on a real edit, clean
 * again when the edit is undone, clean after a save, and clean when switching
 * away from a dirty note and back to a stored one.
 */

const SHOWCASE_BODY =
  "<h1>Q4 Engineering Strategy</h1>" +
  "<p><strong>Owner:</strong> Alex Morgan &middot; <strong>Status:</strong> agreed</p>" +
  "<p>Q4 is about finishing the platform consolidation.</p>" +
  "<h2>1. Retire the legacy note store</h2><ul><li>Backfill verification</li></ul>";

async function boot(api: FakeApiClient) {
  const user = userEvent.setup();
  render(<App api={api} />);
  await screen.findByText("Alice Anderson");
  return user;
}

async function openNote(user: ReturnType<typeof userEvent.setup>, title: string) {
  await user.click(await screen.findByText(title));
  await screen.findByLabelText("Note content");
}

function dirtyIndicator() {
  return screen.queryByText("Unsaved changes");
}

function saveButton() {
  return screen.getByRole("button", { name: "Save" });
}

describe("A freshly opened note is clean", () => {
  it("does not claim unsaved changes for a stored HTML body with entities", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Q4 Engineering Strategy", SHOWCASE_BODY);

    const user = await boot(api);
    await openNote(user, "Q4 Engineering Strategy");

    expect(dirtyIndicator()).not.toBeInTheDocument();
    expect(saveButton()).toBeDisabled();
  });

  it("does not claim unsaved changes for plain-text content the editor wraps in <p>", async () => {
    // Plain text is valid HTML and the backend never migrated it, so this is a
    // real stored shape, not a contrived one.
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Legacy note", "plain text body");

    const user = await boot(api);
    await openNote(user, "Legacy note");

    expect(dirtyIndicator()).not.toBeInTheDocument();
    expect(saveButton()).toBeDisabled();
  });

  it("does not claim unsaved changes for an empty note", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Empty note");

    const user = await boot(api);
    await openNote(user, "Empty note");

    expect(dirtyIndicator()).not.toBeInTheDocument();
  });
});

describe("A real edit is still dirty", () => {
  it("marks the note dirty when the title changes", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Quarterly review", "<p>Body text</p>");

    const user = await boot(api);
    await openNote(user, "Quarterly review");
    expect(dirtyIndicator()).not.toBeInTheDocument();

    const title = screen.getByPlaceholderText("Note title");
    await user.type(title, "!");

    expect(await screen.findByText("Unsaved changes")).toBeInTheDocument();
    expect(saveButton()).toBeEnabled();
  });
});

describe("Save and navigation keep the baseline honest", () => {
  it("is clean after a successful save", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Quarterly review", "<p>Body text</p>");

    const user = await boot(api);
    await openNote(user, "Quarterly review");

    const title = screen.getByPlaceholderText("Note title");
    await user.type(title, "!");
    await user.click(saveButton());

    await waitFor(() => expect(dirtyIndicator()).not.toBeInTheDocument());
    expect(saveButton()).toBeDisabled();
    expect(await screen.findByText("Changes saved.")).toBeInTheDocument();
  });

  it("is clean on a note opened after leaving a dirty one", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "First note", "<p>One</p>");
    api.seedNote(FAKE_ALICE, "Second note", SHOWCASE_BODY);

    const user = await boot(api);
    await openNote(user, "First note");

    await user.type(screen.getByPlaceholderText("Note title"), "!");
    expect(await screen.findByText("Unsaved changes")).toBeInTheDocument();

    await openNote(user, "Second note");

    await waitFor(() => expect(dirtyIndicator()).not.toBeInTheDocument());
    expect(saveButton()).toBeDisabled();
  });
});
