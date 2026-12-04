import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { NoteContextPanel } from "./NoteContextPanel";
import { FakeApiClient } from "../test/fakeApiClient";

const ALICE = "11111111-1111-1111-1111-111111111111";

async function clientWithNote(): Promise<{ api: FakeApiClient; noteId: string }> {
  const api = new FakeApiClient();
  await api.getDemoIdentities();
  api.selectIdentity(ALICE);
  const note = await api.createNote({ title: "Platform overview", content: "<p>anchor</p>" });
  return { api, noteId: note.id };
}

describe("NoteContextPanel", () => {
  it("shows projects, teams, labels, and navigable typed relationships", async () => {
    const { api, noteId } = await clientWithNote();
    api.getNoteContext = async (id) => ({
      note_id: id,
      projects: [
        { id: "p1", name: "Atlas Platform", slug: "atlas-platform", description: "", status: "active" },
      ],
      teams: [{ id: "t1", name: "Platform Engineering", slug: "platform-engineering" }],
      labels: [{ id: "l1", name: "Architecture", slug: "architecture" }],
      related: [
        {
          note_id: "related-1",
          title: "Q4 Engineering Strategy",
          relationship: "updates",
          direction: "outgoing",
          updated_at: "2026-11-15T10:00:00Z",
          historical: true,
          caller_permission: "write",
        },
      ],
      is_historical: false,
    });
    const onOpenNote = vi.fn();
    render(<NoteContextPanel api={api} noteId={noteId} onOpenNote={onOpenNote} />);

    expect(await screen.findByText("Atlas Platform")).toBeInTheDocument();
    expect(screen.getByText("Platform Engineering")).toBeInTheDocument();
    expect(screen.getByText("Architecture")).toBeInTheDocument();
    expect(screen.getByText("updates")).toBeInTheDocument();
    expect(screen.getByText("historical")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Q4 Engineering Strategy" }));
    expect(onOpenNote).toHaveBeenCalledWith("related-1");
  });

  it("renders nothing when the note has no organization context", async () => {
    const { api, noteId } = await clientWithNote();
    const getContext = vi.spyOn(api, "getNoteContext");
    const { container } = render(
      <NoteContextPanel api={api} noteId={noteId} onOpenNote={() => undefined} />,
    );

    await waitFor(() => expect(getContext).toHaveBeenCalledWith(noteId));
    await act(async () => {
      await getContext.mock.results[0]?.value;
    });

    // The fake's default context is empty, so the panel stays out of the way.
    expect(container.querySelector(".note-context")).toBeNull();
  });

  it("marks a note that another note has superseded", async () => {
    const { api, noteId } = await clientWithNote();
    api.getNoteContext = async (id) => ({
      note_id: id,
      projects: [],
      teams: [],
      labels: [],
      related: [],
      is_historical: true,
    });
    render(<NoteContextPanel api={api} noteId={noteId} onOpenNote={() => undefined} />);

    expect(await screen.findByText(/This note is historical/)).toBeInTheDocument();
  });
});
