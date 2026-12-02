import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ApiError } from "../api/errors";
import type { NoteList, NoteListQuery } from "../api/types";
import { FAKE_ALICE, FAKE_BOB, FakeApiClient } from "../test/fakeApiClient";
import { useWorkspace } from "./useWorkspace";

/**
 * Paging for the note list.
 *
 * The list is fetched one page at a time and the user asks for the rest, so the
 * workspace has to know where it is in the result set, what to do when a page
 * overlaps, and — the part that is easy to get wrong — how to ignore an answer
 * that was issued for a workspace the user has already left.
 */

const PAGE_SIZE = 20;

function seedNotes(api: FakeApiClient, ownerId: string, count: number): string[] {
  return Array.from(
    { length: count },
    (_, index) => api.seedNote(ownerId, `Note ${String(index + 1).padStart(2, "0")}`).id,
  );
}

async function boot(api: FakeApiClient) {
  const { result } = renderHook(() => useWorkspace(api));
  await waitFor(() => expect(result.current.currentUser?.id).toBe(FAKE_ALICE));
  await waitFor(() => expect(result.current.loadingNotes).toBe(false));
  await waitFor(() => expect(result.current.notes.length).toBeGreaterThan(0));
  return result;
}

/** A fake whose note page is returned only when the test says so. */
class GatedNotePages extends FakeApiClient {
  readonly requests: NoteListQuery[] = [];
  private readonly gated: Set<number>;
  private pending: Array<() => void> = [];

  constructor(gatedOffsets: number[]) {
    super();
    this.gated = new Set(gatedOffsets);
  }

  override listNotes(query: NoteListQuery = {}): Promise<NoteList> {
    this.requests.push({ ...query });
    // Snapshot the answer now, under the identity the caller asked as; the
    // delay happens after the backend would already have responded.
    const answer = super.listNotes(query);
    if (!this.gated.has(query.offset ?? 0)) return answer;
    return new Promise<NoteList>((resolve) => {
      this.pending.push(() => void answer.then(resolve));
    });
  }

  release(): void {
    const pending = this.pending;
    this.pending = [];
    act(() => {
      for (const deliver of pending) deliver();
    });
  }

  requestsAt(offset: number): NoteListQuery[] {
    return this.requests.filter((query) => (query.offset ?? 0) === offset);
  }
}

/** A fake whose second page repeats a note the first page already returned. */
class OverlappingPages extends FakeApiClient {
  override async listNotes(query: NoteListQuery = {}): Promise<NoteList> {
    const page = await super.listNotes(query);
    if ((query.offset ?? 0) !== PAGE_SIZE) return page;
    const first = await super.listNotes({ ...query, limit: 1, offset: 0 });
    return { items: [...first.items, ...page.items], meta: page.meta };
  }
}

/** A fake that fails the next page request after offset 0. */
class FailingPages extends FakeApiClient {
  failNextPage = false;

  override listNotes(query: NoteListQuery = {}): Promise<NoteList> {
    if (this.failNextPage && (query.offset ?? 0) > 0) {
      this.failNextPage = false;
      return Promise.reject(new ApiError({ message: "Could not reach the backend", status: 0 }));
    }
    return super.listNotes(query);
  }
}

/** A fake that claims a total but returns an empty page for it. */
class EmptyTrailingPage extends FakeApiClient {
  override async listNotes(query: NoteListQuery = {}): Promise<NoteList> {
    if ((query.offset ?? 0) !== PAGE_SIZE) return super.listNotes(query);
    return { items: [], meta: { total: 33, limit: PAGE_SIZE, offset: PAGE_SIZE } };
  }
}

describe("useWorkspace — note list pagination", () => {
  it("asks for one page at a time and reports the whole total", async () => {
    const api = new GatedNotePages([]);
    const ids = seedNotes(api, FAKE_ALICE, 33);

    const result = await boot(api);

    expect(result.current.notes.map((note) => note.id)).toEqual(ids.slice(0, PAGE_SIZE));
    expect(result.current.notesTotal).toBe(33);
    expect(result.current.hasMoreNotes).toBe(true);
    expect(result.current.loadingMoreNotes).toBe(false);
    expect(api.requests[0]).toMatchObject({ view: "owned", limit: PAGE_SIZE, offset: 0 });
  });

  it("appends the next page and stops offering more at the end", async () => {
    const api = new FakeApiClient();
    const ids = seedNotes(api, FAKE_ALICE, 33);
    const result = await boot(api);

    await act(async () => {
      await result.current.loadMoreNotes();
    });

    expect(result.current.notes.map((note) => note.id)).toEqual(ids);
    expect(result.current.notesTotal).toBe(33);
    expect(result.current.hasMoreNotes).toBe(false);
    expect(result.current.loadingMoreNotes).toBe(false);
  });

  it("keeps a note that arrives twice from appearing twice", async () => {
    const api = new OverlappingPages();
    seedNotes(api, FAKE_ALICE, 33);
    const result = await boot(api);

    await act(async () => {
      await result.current.loadMoreNotes();
    });

    const ids = result.current.notes.map((note) => note.id);
    // 20 + 14 delivered − 1 repeat = 33, and the repeat was not appended.
    expect(ids).toHaveLength(33);
    expect(new Set(ids).size).toBe(33);
  });

  it("keeps the loaded page and the cursor when a load-more fails", async () => {
    const api = new FailingPages();
    const ids = seedNotes(api, FAKE_ALICE, 33);
    const result = await boot(api);

    api.failNextPage = true;
    await act(async () => {
      await result.current.loadMoreNotes();
    });

    expect(result.current.notes.map((note) => note.id)).toEqual(ids.slice(0, PAGE_SIZE));
    expect(result.current.notesTotal).toBe(33);
    expect(result.current.hasMoreNotes).toBe(true);
    expect(result.current.error?.message).toBe("Could not reach the backend");

    // The cursor did not move, so a retry fetches the same page.
    await act(async () => {
      await result.current.loadMoreNotes();
    });

    expect(result.current.notes.map((note) => note.id)).toEqual(ids);
    expect(result.current.error).toBeNull();
  });

  it("drops a page that arrives after the filters changed", async () => {
    const api = new GatedNotePages([PAGE_SIZE]);
    seedNotes(api, FAKE_ALICE, 33);
    const result = await boot(api);

    act(() => {
      void result.current.loadMoreNotes();
    });
    expect(api.requestsAt(PAGE_SIZE)).toHaveLength(1);

    // Nothing is starred, so this view is empty: the in-flight page belongs to
    // the previous query and must not be merged into it.
    act(() => result.current.setView("starred"));
    await waitFor(() => expect(result.current.notesTotal).toBe(0));
    await waitFor(() => expect(result.current.loadingNotes).toBe(false));

    api.release();
    await waitFor(() => expect(result.current.loadingMoreNotes).toBe(false));

    expect(result.current.notes).toEqual([]);
    expect(result.current.notesTotal).toBe(0);
    expect(result.current.hasMoreNotes).toBe(false);
  });

  it("never appends the previous identity's page to the new one", async () => {
    const api = new GatedNotePages([PAGE_SIZE]);
    const aliceIds = seedNotes(api, FAKE_ALICE, 33);
    const bobIds = seedNotes(api, FAKE_BOB, 3);
    const result = await boot(api);

    act(() => {
      void result.current.loadMoreNotes();
    });
    expect(api.requestsAt(PAGE_SIZE)).toHaveLength(1);

    act(() => result.current.selectIdentity(FAKE_BOB));
    await waitFor(() => expect(result.current.currentUser?.id).toBe(FAKE_BOB));
    await waitFor(() =>
      expect(result.current.notes.map((note) => note.id)).toEqual(bobIds),
    );

    api.release();
    await waitFor(() => expect(result.current.loadingMoreNotes).toBe(false));

    const ids = result.current.notes.map((note) => note.id);
    expect(ids).toEqual(bobIds);
    expect(ids.some((id) => aliceIds.includes(id))).toBe(false);
    expect(result.current.notesTotal).toBe(3);
    expect(result.current.hasMoreNotes).toBe(false);
  });

  it("reloads from the first page", async () => {
    const api = new FakeApiClient();
    seedNotes(api, FAKE_ALICE, 33);
    const result = await boot(api);
    await act(async () => {
      await result.current.loadMoreNotes();
    });
    expect(result.current.notes).toHaveLength(33);

    await act(async () => {
      result.current.refresh();
    });

    await waitFor(() => expect(result.current.notes).toHaveLength(PAGE_SIZE));
    expect(result.current.notesTotal).toBe(33);
    expect(result.current.hasMoreNotes).toBe(true);
  });

  it("treats an empty page as the end instead of looping on it", async () => {
    const api = new EmptyTrailingPage();
    seedNotes(api, FAKE_ALICE, 33);
    const result = await boot(api);

    await act(async () => {
      await result.current.loadMoreNotes();
    });

    expect(result.current.notes).toHaveLength(PAGE_SIZE);
    expect(result.current.hasMoreNotes).toBe(false);

    // Nothing more is offered, so nothing more is requested.
    await act(async () => {
      await result.current.loadMoreNotes();
    });
    expect(result.current.loadingMoreNotes).toBe(false);
  });

  it("makes one request for one click, however many times it is called", async () => {
    const api = new GatedNotePages([PAGE_SIZE]);
    seedNotes(api, FAKE_ALICE, 33);
    const result = await boot(api);

    act(() => {
      void result.current.loadMoreNotes();
      void result.current.loadMoreNotes();
      void result.current.loadMoreNotes();
    });
    api.release();

    await waitFor(() => expect(result.current.notes).toHaveLength(33));
    expect(api.requestsAt(PAGE_SIZE)).toHaveLength(1);
  });

  it("still opens a note that arrived on a later page", async () => {
    const api = new FakeApiClient();
    const ids = seedNotes(api, FAKE_ALICE, 33);
    const result = await boot(api);
    await act(async () => {
      await result.current.loadMoreNotes();
    });
    const laterId = ids[30];
    if (!laterId) throw new Error("expected a note on the second page");

    await act(async () => {
      result.current.selectNote(laterId);
    });

    await waitFor(() => expect(result.current.selectedNote?.id).toBe(laterId));
    expect(result.current.draft.title).toBe("Note 31");
  });
});
