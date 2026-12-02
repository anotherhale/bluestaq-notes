import type { NoteList, NoteSummary } from "../api/types";

/**
 * Window the board walk asks for.
 *
 * The list's page size, which is also the server's default: every deployment
 * accepts it, so the walk needs no "refused window" retry path. (The
 * invitation walk asks for the server's maximum and therefore does.)
 */
export const BOARD_NOTES_PAGE_SIZE = 20;

/** Bound on the walk, so a large account cannot hold the board behind it. */
export const BOARD_NOTES_MAX_PAGES = 50;

export interface BoardNotesResult {
  items: NoteSummary[];
  /** False when the walk stopped at the cap before reaching `meta.total`. */
  complete: boolean;
  /** The size of the whole set, as the server last reported it. */
  total: number;
}

/**
 * Read every note the caller can access, one page at a time.
 *
 * The board's tray is the one surface that must offer the whole accessible set
 * (a card can hold any note the user can read), and the list's cursor cannot
 * serve it: that cursor advances only when the user asks, and it carries the
 * list's view/folder/search filters. So the tray reads its own dataset to the
 * end, bounded.
 *
 * The cursor advances by the rows the **server** reports
 * (`meta.offset + items.length`), not by the rows that survived de-duplication,
 * for the reason the list's cursor does: offset paging is not a snapshot, and
 * advancing by survivors would re-fetch the same window forever.
 */
export async function collectBoardNotes(
  fetchPage: (offset: number, limit: number) => Promise<NoteList>,
  {
    maxPages = BOARD_NOTES_MAX_PAGES,
    isStale = () => false,
  }: { maxPages?: number; isStale?: () => boolean } = {},
): Promise<BoardNotesResult> {
  const items: NoteSummary[] = [];
  const seen = new Set<string>();
  let offset = 0;
  let total = 0;

  for (let page = 0; page < maxPages; page += 1) {
    // A walk can span several requests, so the identity or the sort can change
    // between them. Stop asking rather than page on as whoever is selected now:
    // the caller discards this result anyway (its generation is gone).
    if (isStale()) return { items, complete: false, total };
    const result = await fetchPage(offset, BOARD_NOTES_PAGE_SIZE);
    total = result.meta.total;
    offset = result.meta.offset + result.items.length;
    for (const note of result.items) {
      if (seen.has(note.id)) continue;
      seen.add(note.id);
      items.push(note);
    }
    // An empty page ends the walk even when `total` still claims more: a
    // shrinking set must not leave the tray asking forever.
    if (result.items.length === 0 || offset >= total) {
      return { items, complete: true, total };
    }
  }

  return { items, complete: false, total };
}
