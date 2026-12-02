import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { App } from "./App";
import { ApiError } from "./api/errors";
import type { NoteList, NoteListQuery } from "./api/types";
import { FAKE_ALICE, FakeApiClient } from "./test/fakeApiClient";

/**
 * The list is paged, so the workspace has to offer a way to reach the rest.
 * These drive the real App: the failure this covers is a list that says
 * "Showing 20 of 33 notes" with no control to see the other 13.
 */
function seedNotes(api: FakeApiClient, count: number): string[] {
  return Array.from(
    { length: count },
    (_, index) => api.seedNote(FAKE_ALICE, `Note ${String(index + 1).padStart(2, "0")}`).id,
  );
}

function notesRegion() {
  return within(screen.getByRole("region", { name: "Notes" }));
}

/** The rows of the note list only: the breadcrumb trail is a list too. */
function noteRows() {
  return within(screen.getByRole("list", { name: "Note list" })).getAllByRole("listitem");
}

async function boot(api: FakeApiClient) {
  const user = userEvent.setup();
  render(<App api={api} />);
  await screen.findByText("Alice Anderson");
  return user;
}

describe("App — note list pagination", () => {
  it("reaches the rest of a long list through Load more", async () => {
    const api = new FakeApiClient();
    seedNotes(api, 33);
    const user = await boot(api);

    // The first page is loaded, and the count says what is missing.
    expect(await screen.findByText("Showing 20 of 33 notes.")).toBeInTheDocument();
    expect(noteRows()).toHaveLength(20);
    expect(notesRegion().queryByText("Note 33")).not.toBeInTheDocument();

    await user.click(notesRegion().getByRole("button", { name: "Load more" }));

    expect(await screen.findByText("Showing 33 of 33 notes.")).toBeInTheDocument();
    expect(noteRows()).toHaveLength(33);
    expect(notesRegion().getByText("Note 33")).toBeInTheDocument();
    // Nothing is left, so the control is gone rather than inert.
    expect(notesRegion().queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
  });

  it("offers no Load more when the list already fits on one page", async () => {
    const api = new FakeApiClient();
    seedNotes(api, 4);
    await boot(api);

    expect(await screen.findByText("Showing 4 of 4 notes.")).toBeInTheDocument();
    expect(notesRegion().queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
  });

  it("reports a failed page and keeps the notes already on screen", async () => {
    class FailingSecondPage extends FakeApiClient {
      override listNotes(query: NoteListQuery = {}): Promise<NoteList> {
        if ((query.offset ?? 0) > 0) {
          return Promise.reject(new ApiError({ message: "Could not reach the backend", status: 0 }));
        }
        return super.listNotes(query);
      }
    }
    const api = new FailingSecondPage();
    seedNotes(api, 33);
    const user = await boot(api);

    await user.click(await screen.findByRole("button", { name: "Load more" }));

    expect(await screen.findByText(/Could not reach the backend/)).toBeInTheDocument();
    expect(screen.getByText("Showing 20 of 33 notes.")).toBeInTheDocument();
    expect(noteRows()).toHaveLength(20);
    // The control stays so the user can retry.
    await waitFor(() =>
      expect(notesRegion().getByRole("button", { name: "Load more" })).toBeEnabled(),
    );
  });
});
