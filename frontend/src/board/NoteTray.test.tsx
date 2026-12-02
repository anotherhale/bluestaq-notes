import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { NoteTray } from "./NoteTray";
import type { BoardNote } from "./types";

/**
 * The tray's four states.
 *
 * The tray must never present a partial or unknown set as if it were the whole
 * one: "none", "not yet", "failed" and "the first N of M" are different claims.
 */

function note(id: string, folderId: string | null = null): BoardNote {
  return {
    id,
    title: `Note ${id}`,
    folder_id: folderId,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

function renderTray(props: Partial<Parameters<typeof NoteTray>[0]> = {}) {
  return render(
    <NoteTray
      notes={[note("a"), note("b")]}
      noteDetail={() => undefined}
      isOnBoard={() => false}
      onAddNote={() => {}}
      {...props}
    />,
  );
}

describe("NoteTray", () => {
  it("lists the notes it is given", () => {
    renderTray();

    expect(screen.getByRole("button", { name: "Add Note a to board" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add Note b to board" })).toBeInTheDocument();
  });

  it("says the set is empty only when it has finished reading and found none", () => {
    renderTray({ notes: [] });
    expect(screen.getByText("No notes available to place.")).toBeInTheDocument();
  });

  it("says it is loading, not empty, while the read is in flight", () => {
    renderTray({ notes: [], loading: true });

    expect(screen.getByText("Loading notes…")).toBeInTheDocument();
    expect(screen.queryByText("No notes available to place.")).not.toBeInTheDocument();
  });

  it("says it is loading, not empty, before any read has been attempted", () => {
    renderTray({ notes: [], loaded: false });

    expect(screen.getByText("Loading notes…")).toBeInTheDocument();
    expect(screen.queryByText("No notes available to place.")).not.toBeInTheDocument();
  });

  it("leaves an unread preview blank instead of calling the note empty", () => {
    renderTray({ noteDetail: () => undefined });

    const items = within(screen.getByRole("list")).getAllByRole("listitem");
    expect(items[0]).not.toHaveTextContent("Empty note");
  });

  it("says a note is empty only once its content has been read", () => {
    renderTray({
      noteDetail: (noteId) => ({ ...note(noteId), content: "<p></p>" }),
    });

    const items = within(screen.getByRole("list")).getAllByRole("listitem");
    expect(items[0]).toHaveTextContent("Empty note");
  });

  it("asks for a note's content when the user reaches for it", async () => {
    const user = userEvent.setup();
    const onRequestPreview = vi.fn();
    renderTray({ onRequestPreview });

    // Nothing is asked for just by listing the notes.
    expect(onRequestPreview).not.toHaveBeenCalled();

    const items = within(screen.getByRole("list")).getAllByRole("listitem");
    await user.hover(items[1] as HTMLElement);
    expect(onRequestPreview).toHaveBeenCalledWith("b");
  });

  it("reports a failed read and offers a retry, keeping the notes it already has", async () => {
    const user = userEvent.setup();
    const onRetry = vi.fn();
    renderTray({ error: "Could not reach the backend", onRetry });

    expect(screen.getByRole("alert")).toHaveTextContent("Could not reach the backend");
    // The notes already read stay usable.
    expect(screen.getByRole("button", { name: "Add Note a to board" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(onRetry).toHaveBeenCalledTimes(1);
  });

  it("does not claim an empty set when the read failed and nothing arrived", () => {
    renderTray({ notes: [], error: "Could not reach the backend" });

    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.queryByText("No notes available to place.")).not.toBeInTheDocument();
  });

  it("declares a capped read as the first N of M", () => {
    renderTray({ complete: false, notesTotal: 60 });

    expect(screen.getByText("Showing the first 2 of 60 notes you can read.")).toBeInTheDocument();
  });

  it("says how much of a half-read set arrived when the read stopped on an error", () => {
    renderTray({ complete: false, notesTotal: 33, error: "Could not reach the backend" });

    expect(
      screen.getByText("Showing the 2 notes read of the 33 you can read."),
    ).toBeInTheDocument();
  });

  it("says nothing about a prefix when the set is whole", () => {
    renderTray({ complete: true, notesTotal: 2 });

    expect(screen.queryByText(/Showing the first/)).not.toBeInTheDocument();
  });

  it("counts the whole readable set, not the folder, when it declares a cap", () => {
    // A capped read plus a folder filter: the numbers describe the dataset the
    // tray walked, so a folder holding three of them does not look like a tray
    // hiding notes it never read.
    const notes = [
      note("a", "folder-1"),
      note("b", "folder-1"),
      note("c", "folder-1"),
      note("elsewhere"),
    ];
    renderTray({ notes, notesTotal: 60, complete: false, folderFilter: "folder-1" });

    expect(screen.getAllByRole("listitem")).toHaveLength(3);
    expect(screen.getByText("Showing the first 4 of 60 notes you can read.")).toBeInTheDocument();
  });

  it("says an empty folder is empty, not that there is nothing to place", () => {
    // A folder board scopes the tray to one folder. "No notes available to
    // place." would claim the account is empty while the list beside it is not.
    renderTray({ notes: [note("outside")], folderFilter: "folder-1" });

    expect(screen.getByText("No notes in this folder.")).toBeInTheDocument();
    expect(screen.queryByText("No notes available to place.")).not.toBeInTheDocument();
  });

  it("filters by folder across the whole dataset, including notes past the first page", () => {
    const notes = [
      ...Array.from({ length: 20 }, (_, index) => note(`p${index}`)),
      note("later", "folder-1"),
    ];
    renderTray({ notes, folderFilter: "folder-1" });

    const items = within(screen.getByRole("list")).getAllByRole("listitem");
    expect(items).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Add Note later to board" })).toBeInTheDocument();
  });
});
