import { toApiError, type ApiError } from "../api/errors";
import { NOTES_PAGE_SIZE } from "../api/pagination";
import type { NoteList, NoteSummary } from "../api/types";

/** Bound on the walk, so a large account cannot hold the board behind it. */
export const BOARD_NOTES_MAX_PAGES = 50;

export interface BoardNotesResult {
  /** What the walk managed to read; kept on failure so the tray stays usable. */
  items: NoteSummary[];
  /**
   * False when the walk stopped early — at the cap, or on a failed page — so
   * `items` is a known prefix of the set rather than all of it.
   */
  complete: boolean;
  /** The size of the whole set, as the server last reported it. */
  total: number;
  /** The page that ended the walk, when it ended on an error rather than at the end. */
  error: ApiError | null;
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
 * A failed page does not throw the successful ones away: the result carries
 * `items`, `complete: false` and the error, so the tray can offer what it read
 * and say that the rest could not be read.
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
    if (isStale()) return { items, complete: false, total, error: null };
    let result: NoteList;
    try {
      result = await fetchPage(offset, NOTES_PAGE_SIZE);
    } catch (caught) {
      return { items, complete: false, total, error: toApiError(caught) };
    }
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
      return { items, complete: true, total, error: null };
    }
  }

  return { items, complete: false, total, error: null };
}
