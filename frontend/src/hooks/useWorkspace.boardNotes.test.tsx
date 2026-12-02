import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ApiError } from "../api/errors";
import { NOTES_PAGE_SIZE } from "../api/pagination";
import type { NoteList, NoteListQuery } from "../api/types";
import { FAKE_ALICE, FAKE_BOB, FakeApiClient } from "../test/fakeApiClient";
import { useWorkspace } from "./useWorkspace";

/**
 * The board's dataset.
 *
 * The list is paged and filtered, so `notes` is a prefix of a query. The board
 * needs the opposite: every note the caller can read, read once when the board
 * opens. These tests pin that dataset — its scope, its completeness, and what
 * happens to it when the identity changes mid-read.
 */

function seedNotes(api: FakeApiClient, ownerId: string, count: number): void {
  for (let index = 1; index <= count; index += 1) {
    api.seedNote(ownerId, `Note ${String(index).padStart(2, "0")}`);
  }
}

async function boot(api: FakeApiClient) {
  const { result } = renderHook(() => useWorkspace(api));
  await waitFor(() => expect(result.current.currentUser?.id).toBe(FAKE_ALICE));
  await waitFor(() => expect(result.current.loadingNotes).toBe(false));
  return result;
}

/** A fake whose note pages are held until the test releases them. */
class GatedNotes extends FakeApiClient {
  readonly requests: NoteListQuery[] = [];
  private pending: Array<() => void> = [];
  /** Hold every later `/notes` read until `releaseAll`. */
  gate = false;
  /** Make every later `/notes` read fail, as a backend outage would. */
  failListNotes = false;
  /** Make only reads at or past this offset fail, as an outage mid-walk would. */
  failFromOffset: number | null = null;

  override listNotes(query: NoteListQuery = {}): Promise<NoteList> {
    this.requests.push({ ...query });
    if (this.failListNotes) {
      return Promise.reject(new ApiError({ message: "Could not reach the backend", status: 0 }));
    }
    if (this.failFromOffset !== null && (query.offset ?? 0) >= this.failFromOffset) {
      return Promise.reject(new ApiError({ message: "Could not reach the backend", status: 0 }));
    }
    // Snapshot the answer under the identity the caller asked as.
    const answer = super.listNotes(query);
    if (!this.gate) return answer;
    return new Promise<NoteList>((resolve) => {
      this.pending.push(() => void answer.then(resolve));
    });
  }

  releaseAll(): void {
    const held = this.pending;
    this.pending = [];
    act(() => {
      for (const deliver of held) deliver();
    });
  }
}

describe("useWorkspace — board notes", () => {
  it("reads every note the caller can see, not just the first page", async () => {
    const api = new GatedNotes();
    seedNotes(api, FAKE_ALICE, 33);
    const result = await boot(api);
    const requestsBefore = api.requests.length;

    await act(async () => {
      await result.current.loadBoardNotes();
    });

    await waitFor(() => expect(result.current.boardNotes).toHaveLength(33));
    expect(result.current.boardNotesComplete).toBe(true);
    expect(result.current.boardNotesTotal).toBe(33);
    expect(result.current.boardNotesLoading).toBe(false);
    // The list only ever held one page.
    expect(result.current.notes).toHaveLength(20);
    expect(api.requests.slice(requestsBefore).map((request) => request.offset)).toEqual([0, 20]);
    // The page size is the client's, sent explicitly: a deployment whose default
    // window differs must not decide how much of the set this walk covers.
    expect(api.requests.slice(requestsBefore).map((request) => request.limit)).toEqual([
      NOTES_PAGE_SIZE,
      NOTES_PAGE_SIZE,
    ]);
  });

  it("cancels a superseded walk instead of paging beside it", async () => {
    const api = new GatedNotes();
    seedNotes(api, FAKE_ALICE, 60);
    const result = await boot(api);
    const requestsBefore = api.requests.length;

    // Hold the first walk's first page, then start a second walk — a double
    // retry, or board → list → board, which is reachable from the UI.
    api.gate = true;
    let first: Promise<void> = Promise.resolve();
    act(() => {
      first = result.current.loadBoardNotes();
    });
    await waitFor(() => expect(api.requests.length).toBe(requestsBefore + 1));
    let second: Promise<void> = Promise.resolve();
    act(() => {
      second = result.current.loadBoardNotes();
    });
    await waitFor(() => expect(api.requests.length).toBe(requestsBefore + 2));

    await act(async () => {
      api.gate = false;
      api.releaseAll();
      await first;
      await second;
    });

    // Only the newer walk pages on: two starts plus its two further pages. A
    // shared generation would let both walks page to the end (six reads) and
    // race their answers, so the older snapshot could be the one that lands.
    const offsets = api.requests
      .slice(requestsBefore)
      .map((request) => request.offset)
      .sort((a, b) => (a ?? 0) - (b ?? 0));
    expect(offsets).toEqual([0, 0, NOTES_PAGE_SIZE, NOTES_PAGE_SIZE * 2]);
    await waitFor(() => expect(result.current.boardNotesLoading).toBe(false));
    expect(result.current.boardNotes).toHaveLength(60);
  });

  it("asks for the accessible set, not the list's current view", async () => {
    const api = new FakeApiClient();
    seedNotes(api, FAKE_ALICE, 3);
    const shared = api.seedNote(FAKE_BOB, "Bob shares this");
    api.selectIdentity(FAKE_BOB);
    await api.grantPermission(shared.id, { user_id: FAKE_ALICE, permission: "read" });
    api.selectIdentity(FAKE_ALICE);

    const result = await boot(api);
    // Drive is the default list view: owned notes only.
    await waitFor(() => expect(result.current.notes).toHaveLength(3));

    await act(async () => {
      await result.current.loadBoardNotes();
    });

    await waitFor(() => expect(result.current.boardNotes).toHaveLength(4));
    expect(result.current.boardNotes.map((note) => note.title)).toContain("Bob shares this");
    // The list is unchanged by the board's read.
    expect(result.current.notes).toHaveLength(3);
  });

  it("drops a walk issued for the previous identity, and stops asking as the new one", async () => {
    const api = new GatedNotes();
    seedNotes(api, FAKE_ALICE, 33);
    const bobNote = api.seedNote(FAKE_BOB, "Bob private");
    const result = await boot(api);

    // Start a 33-note walk as Alice and leave its first page in flight.
    const requestsBefore = api.requests.length;
    api.gate = true;
    let walk: Promise<void> = Promise.resolve();
    act(() => {
      walk = result.current.loadBoardNotes();
    });
    await waitFor(() => expect(api.requests.length).toBe(requestsBefore + 1));
    // Everything after this point (including Bob's own list load) flows freely.
    api.gate = false;

    act(() => result.current.selectIdentity(FAKE_BOB));
    await waitFor(() => expect(result.current.currentUser?.id).toBe(FAKE_BOB));
    expect(result.current.boardNotes).toEqual([]);
    // The old dataset is gone `and` so is the claim that a read has happened:
    // a tray shown this flag as true would say "No notes available to place."
    // for an identity whose notes have not been looked for yet.
    expect(result.current.boardNotesLoaded).toBe(false);

    // Alice's page now arrives: it must not be applied to Bob's workspace.
    api.releaseAll();
    await act(async () => {
      await walk;
    });

    expect(result.current.boardNotes).toEqual([]);
    expect(result.current.boardNotesLoading).toBe(false);
    // The walk stopped instead of paging on as Bob: one board read, not two.
    expect(api.requests.slice(requestsBefore).filter((r) => r.view === "all")).toHaveLength(1);
    expect(bobNote.title).toBe("Bob private");

    // Bob's own board read sees only Bob's notes.
    await act(async () => {
      await result.current.loadBoardNotes();
    });
    await waitFor(() => expect(result.current.boardNotes).toHaveLength(1));
    expect(result.current.boardNotes[0]?.title).toBe("Bob private");
  });

  it("stops claiming the dataset was read when the identity changes", async () => {
    const api = new GatedNotes();
    seedNotes(api, FAKE_ALICE, 2);
    const result = await boot(api);
    await act(async () => {
      await result.current.loadBoardNotes();
    });
    await waitFor(() => expect(result.current.boardNotesLoaded).toBe(true));

    // Hold Bob's own reads, so the switch itself is the only thing that can
    // clear the flag: a tray left believing "read" would say the new identity
    // has no notes to place before anything was looked for.
    api.gate = true;
    act(() => result.current.selectIdentity(FAKE_BOB));
    await waitFor(() => expect(result.current.currentUser?.id).toBe(FAKE_BOB));

    expect(result.current.boardNotes).toEqual([]);
    expect(result.current.boardNotesLoaded).toBe(false);

    api.gate = false;
    api.releaseAll();
  });

  it("keeps the notes already read when a later read fails, and recovers on retry", async () => {
    const api = new GatedNotes();
    seedNotes(api, FAKE_ALICE, 2);
    const result = await boot(api);

    await act(async () => {
      await result.current.loadBoardNotes();
    });
    await waitFor(() => expect(result.current.boardNotes).toHaveLength(2));

    api.failListNotes = true;
    await act(async () => {
      await result.current.loadBoardNotes();
    });

    expect(result.current.boardNotesError?.message).toBe("Could not reach the backend");
    expect(result.current.boardNotes).toHaveLength(2);
    expect(result.current.boardNotesLoading).toBe(false);

    api.failListNotes = false;
    await act(async () => {
      await result.current.loadBoardNotes();
    });

    await waitFor(() => expect(result.current.boardNotesError).toBeNull());
    expect(result.current.boardNotes).toHaveLength(2);
  });

  it("keeps the pages it read when a later page fails on a first load", async () => {
    const api = new GatedNotes();
    seedNotes(api, FAKE_ALICE, 33);
    const result = await boot(api);
    // The first page is readable; the walk's second request is refused.
    api.failFromOffset = 20;

    await act(async () => {
      await result.current.loadBoardNotes();
    });

    // Readable notes are offered rather than withheld, and the tray can say so.
    expect(result.current.boardNotes).toHaveLength(20);
    expect(result.current.boardNotesTotal).toBe(33);
    expect(result.current.boardNotesComplete).toBe(false);
    expect(result.current.boardNotesError?.message).toBe("Could not reach the backend");
    expect(result.current.boardNotesLoading).toBe(false);

    api.failFromOffset = null;
    await act(async () => {
      await result.current.loadBoardNotes();
    });

    await waitFor(() => expect(result.current.boardNotes).toHaveLength(33));
    expect(result.current.boardNotesError).toBeNull();
    expect(result.current.boardNotesComplete).toBe(true);
  });

  it("reports the dataset as unread until a read is attempted", async () => {
    const api = new GatedNotes();
    seedNotes(api, FAKE_ALICE, 2);
    const result = await boot(api);

    // Before the board asks: an empty dataset that means "not yet", not "none".
    expect(result.current.boardNotes).toEqual([]);
    expect(result.current.boardNotesLoaded).toBe(false);

    await act(async () => {
      await result.current.loadBoardNotes();
    });

    expect(result.current.boardNotesLoaded).toBe(true);
  });
});
