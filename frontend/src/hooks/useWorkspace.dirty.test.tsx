import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { FakeApiClient, FAKE_ALICE } from "../test/fakeApiClient";
import { useWorkspace } from "./useWorkspace";

/**
 * The dirty flag is a comparison against the document as it was loaded, so it
 * must follow the *document*, not a counter: an edit makes it dirty, and
 * restoring the loaded document (undo, or the editor re-reporting the same
 * content) makes it clean again.
 *
 * ProseMirror cannot be typed into under jsdom (it needs layout APIs), so the
 * content path is driven here through the same `updateDraft` the editor calls;
 * `App.dirtyState.test.tsx` covers the rendered indicator and the title path.
 */
describe("useWorkspace — dirty state", () => {
  async function openNote() {
    const api = new FakeApiClient();
    const note = api.seedNote(
      FAKE_ALICE,
      "Q4 Engineering Strategy",
      "<p>Owner: Alex Morgan &middot; agreed</p>",
    );
    const { result } = renderHook(() => useWorkspace(api));
    await waitFor(() => expect(result.current.currentUser?.id).toBe(FAKE_ALICE));
    await act(async () => {
      result.current.selectNote(note.id);
    });
    await waitFor(() => expect(result.current.selectedNote?.id).toBe(note.id));
    return { result, api, note };
  }

  it("is clean as loaded, even before the editor canonicalises the HTML", async () => {
    const { result } = await openNote();
    expect(result.current.isDirty).toBe(false);
  });

  it("adopting the editor's canonical form keeps it clean", async () => {
    const { result } = await openNote();

    act(() => result.current.adoptCanonicalContent("<p>Owner: Alex Morgan · agreed</p>"));

    // The draft follows the editor (it is what a save would send) and the
    // baseline follows it too, so the note stays clean.
    expect(result.current.draft.content).toBe("<p>Owner: Alex Morgan · agreed</p>");
    expect(result.current.isDirty).toBe(false);
  });

  it("a different document is dirty, and restoring the loaded one is clean again", async () => {
    const { result } = await openNote();
    act(() => result.current.adoptCanonicalContent("<p>Owner: Alex Morgan · agreed</p>"));
    const loaded = result.current.draft.content;

    act(() => result.current.updateDraft({ content: `${loaded}<p>extra</p>` }));
    expect(result.current.isDirty).toBe(true);

    act(() => result.current.updateDraft({ content: loaded }));
    expect(result.current.isDirty).toBe(false);
  });

  it("a reload replaces the baseline, so the reloaded document is clean", async () => {
    const { result, api, note } = await openNote();
    act(() => result.current.updateDraft({ content: "<p>my edit</p>" }));
    expect(result.current.isDirty).toBe(true);

    // Someone else saved while this draft was open, so the reload is the way
    // back to a clean state — and it is only clean if the baseline moved with
    // the draft. Left behind, the old baseline reports the new document dirty.
    api.mutateNoteExternally(note.id, "<p>v2 elsewhere</p>");
    act(() => result.current.clearSelection());
    await act(async () => {
      result.current.selectNote(note.id);
    });

    await waitFor(() => expect(result.current.draft.content).toBe("<p>v2 elsewhere</p>"));
    expect(result.current.isDirty).toBe(false);
  });
});
