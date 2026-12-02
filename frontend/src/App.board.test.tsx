import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { App } from "./App";
import { NOTES_PAGE_SIZE } from "./api/pagination";
import { FakeApiClient, FAKE_ALICE, FAKE_BOB } from "./test/fakeApiClient";

/**
 * The board's tray, end to end.
 *
 * Issue #59: the tray was given the list's current page, so on an account with
 * more notes than one page the rest could not be placed on a board at all — and
 * because the page carried the list's view, the tray also changed when the user
 * changed list view.
 */

beforeEach(() => {
  // Boards persist per user in localStorage; a board left by one test would
  // replace the "No boards yet" state the next one expects.
  window.localStorage.clear();
});

async function boot(api: FakeApiClient) {
  const user = userEvent.setup();
  render(<App api={api} />);
  await screen.findByText("Alice Anderson");
  await waitFor(() => expect(screen.getByRole("button", { name: "List" })).toBeInTheDocument());
  return user;
}

async function openBoard(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "Board" }));
  await user.click(screen.getByRole("button", { name: "New board" }));
  return screen.getByLabelText("Note tray");
}

describe("App — board tray dataset", () => {
  it("offers notes past the first page of the list", async () => {
    const api = new FakeApiClient();
    for (let index = 1; index <= 33; index += 1) {
      api.seedNote(FAKE_ALICE, `Note ${String(index).padStart(2, "0")}`);
    }
    const user = await boot(api);

    // The list itself only has the first page.
    expect(await screen.findByText("Showing 20 of 33 notes.")).toBeInTheDocument();

    const tray = await openBoard(user);

    // The last note is on page 2, which the list has not read.
    await waitFor(() => {
      expect(within(tray).getByRole("button", { name: "Add Note 33 to board" })).toBeInTheDocument();
    });
    const addButtons = within(tray).getAllByRole("button", { name: /^Add .* to board$/ });
    expect(addButtons).toHaveLength(33);
    const titles = addButtons.map((button) => button.getAttribute("aria-label"));
    expect(new Set(titles).size).toBe(33);
  });

  it("does not read every note's content just because the board opened", async () => {
    const api = new FakeApiClient();
    for (let index = 1; index <= 45; index += 1) {
      api.seedNote(FAKE_ALICE, `Note ${String(index).padStart(2, "0")}`, "Body text", null);
    }
    const getNote = vi.spyOn(api, "getNote");
    const user = await boot(api);
    await screen.findByText("Showing 20 of 45 notes.");
    // Boot's own reads are not the board's cost.
    getNote.mockClear();

    const tray = await openBoard(user);

    // The whole set is still offered…
    await waitFor(() => {
      expect(within(tray).getAllByRole("button", { name: /^Add .* to board$/ })).toHaveLength(45);
    });
    // …but previews stay bounded by one page rather than one read per note: the
    // backend rate-limits per user, so an unbounded warm-up would 429 and blank
    // the very previews it was fetching. Both bounds matter: the ceiling stops
    // the storm, the floor stops a "fix" that reads nothing and leaves the head
    // of the tray blank until the user reaches for each note.
    expect(getNote.mock.calls.length).toBe(NOTES_PAGE_SIZE);
    const headPreview = tray.querySelector(".tray__preview");
    await waitFor(() => {
      expect(headPreview).not.toBeNull();
      expect(headPreview?.textContent).not.toBe("");
    });
  });

  it("does not re-read the dataset when the list's sort changes under an open board", async () => {
    const api = new FakeApiClient();
    for (let index = 1; index <= 33; index += 1) {
      api.seedNote(FAKE_ALICE, `Note ${String(index).padStart(2, "0")}`);
    }
    const listNotes = vi.spyOn(api, "listNotes");
    const user = await boot(api);

    const tray = await openBoard(user);
    await waitFor(() => {
      expect(within(tray).getAllByRole("button", { name: /^Add .* to board$/ })).toHaveLength(33);
    });
    const datasetReads = () => listNotes.mock.calls.filter(([query]) => query?.view === "all");
    const before = datasetReads().length;

    // The board renders the list's sort control. Changing it re-pages the list,
    // which is correct; re-walking the board's whole dataset would spend the
    // per-user request budget on a control that changes no note's existence.
    await user.selectOptions(screen.getByLabelText("Sort notes"), "updated_at");
    await waitFor(() => expect(datasetReads().length).toBe(before));
    expect(within(tray).getAllByRole("button", { name: /^Add .* to board$/ })).toHaveLength(33);
  });

  it("offers a note shared with the user while the list is in Drive", async () => {
    const api = new FakeApiClient();
    api.seedNote(FAKE_ALICE, "Alice own note");
    const shared = api.seedNote(FAKE_BOB, "Bob shares this");
    api.selectIdentity(FAKE_BOB);
    await api.grantPermission(shared.id, { user_id: FAKE_ALICE, permission: "read" });
    api.selectIdentity(FAKE_ALICE);
    const user = await boot(api);

    // Drive is the default list view: Bob's note is not in the list.
    expect(await screen.findByText("Alice own note")).toBeInTheDocument();
    expect(screen.queryByText("Bob shares this")).not.toBeInTheDocument();

    const tray = await openBoard(user);

    await waitFor(() => {
      expect(
        within(tray).getByRole("button", { name: "Add Bob shares this to board" }),
      ).toBeInTheDocument();
    });
  });

  it("keeps the list's own paging intact when the board reads its dataset", async () => {
    const api = new FakeApiClient();
    for (let index = 1; index <= 33; index += 1) {
      api.seedNote(FAKE_ALICE, `Note ${String(index).padStart(2, "0")}`);
    }
    const user = await boot(api);

    const tray = await openBoard(user);
    await waitFor(() => {
      expect(within(tray).getByRole("button", { name: "Add Note 33 to board" })).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: "List" }));
    // The list is still a page, and still offers the rest.
    expect(screen.getByText("Showing 20 of 33 notes.")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Load more" })).toBeInTheDocument();
  });
});
