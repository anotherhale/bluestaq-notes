import { describe, expect, it } from "vitest";

import type { NoteList, NoteSummary } from "../api/types";
import { NOTES_PAGE_SIZE } from "../api/pagination";
import { collectBoardNotes } from "./boardNotes";

/**
 * The board's dataset walk.
 *
 * These tests drive the pure function with a hand-made server, so they assert
 * the walk's *arithmetic* — which offsets it asks for, when it stops, and what
 * it reports when it cannot finish — independently of any note storage.
 */

function summary(id: string): NoteSummary {
  return {
    id,
    title: `Note ${id}`,
    owner_id: "owner-1",
    version: 1,
    folder_id: null,
    is_starred: false,
    caller_permission: "write",
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

/** A server holding `count` notes, paging exactly like the real one. */
function server(count: number) {
  const notes = Array.from({ length: count }, (_, index) => summary(`note-${index + 1}`));
  const requests: Array<{ offset: number; limit: number }> = [];
  function fetchPage(offset: number, limit: number): Promise<NoteList> {
    requests.push({ offset, limit });
    return Promise.resolve({
      items: notes.slice(offset, offset + limit),
      meta: { total: notes.length, limit, offset },
    });
  }
  return { notes, requests, fetchPage };
}

describe("collectBoardNotes", () => {
  it("reads every page of a set that does not fit in one", async () => {
    const { notes, requests, fetchPage } = server(33);

    const result = await collectBoardNotes(fetchPage);

    expect(result.items.map((note) => note.id)).toEqual(notes.map((note) => note.id));
    expect(result.complete).toBe(true);
    expect(result.total).toBe(33);
    expect(requests).toEqual([
      { offset: 0, limit: NOTES_PAGE_SIZE },
      { offset: 20, limit: NOTES_PAGE_SIZE },
    ]);
  });

  it("stops after a short final page instead of asking for more", async () => {
    const { requests, fetchPage } = server(21);

    const result = await collectBoardNotes(fetchPage);

    expect(result.items).toHaveLength(21);
    expect(result.complete).toBe(true);
    expect(requests.map((request) => request.offset)).toEqual([0, 20]);
  });

  it("stops on an empty page even when the total still claims more", async () => {
    const offsets: number[] = [];

    const result = await collectBoardNotes((offset) => {
      offsets.push(offset);
      // A set that shrank between the count and the read: the rows are gone,
      // but `total` still claims them.
      const items = offset === 0 ? [summary("note-1")] : [];
      return Promise.resolve({
        items,
        meta: { total: 5, limit: NOTES_PAGE_SIZE, offset },
      });
    });

    expect(offsets).toEqual([0, 1]);
    expect(result.items).toHaveLength(1);
    expect(result.complete).toBe(true);
  });

  it("never returns a note twice, and advances by what the server returned", async () => {
    // The second page repeats a row, which is how a tie moving across a window
    // boundary shows up (the server-side tiebreaker is what prevents it: see
    // the note-listing order tests). The walk must advance by the rows the
    // server returned — asking again for offset 1 would re-read a window
    // forever.
    const pages: NoteSummary[][] = [
      [summary("a"), summary("b")],
      [summary("b"), summary("c")],
    ];
    const offsets: number[] = [];

    const result = await collectBoardNotes((offset) => {
      offsets.push(offset);
      const index = offsets.length - 1;
      return Promise.resolve({
        items: pages[index] ?? [],
        meta: { total: 4, limit: NOTES_PAGE_SIZE, offset },
      });
    });

    expect(result.items.map((note) => note.id)).toEqual(["a", "b", "c"]);
    expect(offsets).toEqual([0, 2]);
  });

  it("reports a capped walk as incomplete rather than as the whole set", async () => {
    const { requests, fetchPage } = server(60);

    const result = await collectBoardNotes(fetchPage, { maxPages: 2 });

    expect(result.items).toHaveLength(40);
    expect(result.total).toBe(60);
    expect(result.complete).toBe(false);
    expect(result.error).toBeNull();
    expect(requests).toHaveLength(2);
  });

  it("keeps the pages it read when a later page fails", async () => {
    const { requests, fetchPage } = server(33);

    const result = await collectBoardNotes((offset, limit) => {
      // The first page succeeds; the second is refused.
      if (offset > 0) return Promise.reject(new Error("backend down"));
      return fetchPage(offset, limit);
    });

    expect(requests).toHaveLength(1);
    // The readable notes are offered, and the walk says it is not the whole set.
    expect(result.items).toHaveLength(20);
    expect(result.complete).toBe(false);
    expect(result.total).toBe(33);
    expect(result.error?.message).toBe("backend down");
  });

  it("reports a first-page failure as an error with nothing read", async () => {
    const result = await collectBoardNotes(() => Promise.reject(new Error("backend down")));

    expect(result.items).toEqual([]);
    expect(result.complete).toBe(false);
    expect(result.error?.message).toBe("backend down");
  });

  it("stops asking for pages once the walk is stale", async () => {
    const { requests, fetchPage } = server(60);
    let stale = false;

    const result = await collectBoardNotes(
      (offset, limit) => {
        const answer = fetchPage(offset, limit);
        // The identity changes while the first page is in flight.
        stale = true;
        return answer;
      },
      { isStale: () => stale },
    );

    expect(requests).toHaveLength(1);
    expect(result.complete).toBe(false);
    expect(result.error).toBeNull();
  });
});
