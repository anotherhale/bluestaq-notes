/**
 * The window every note list request asks for.
 *
 * One constant because the list and the board walk must agree: both send it as
 * `limit` to `GET /notes`. A deployment whose maximum page size were smaller
 * than this would already have broken the list, which sends it on every load —
 * the tray is not a new assumption, it is the same one. (The server rejects an
 * oversized window rather than clamping it, so a smaller deployment would need
 * a config validator rather than a client-side fallback.)
 */
export const NOTES_PAGE_SIZE = 20;
