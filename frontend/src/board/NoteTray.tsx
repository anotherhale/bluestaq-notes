import { useDraggable } from "@dnd-kit/core";

import { noteDisplayTitle } from "../lib/noteDisplayTitle";
import { cardPreview } from "./layout";
import type { BoardNote, BoardNoteDetail } from "./types";

interface TrayItemProps {
  note: BoardNoteDetail;
  /** False when the content has not been read yet, so the preview is unknown. */
  hasPreview: boolean;
  onBoard: boolean;
  onAdd: () => void;
  /** Ask for this note's content, so its preview can be read. */
  onRequestPreview: (noteId: string) => void;
}

/**
 * One draggable note in the tray.
 *
 * Dragging it onto the canvas places a card; clicking "Add" places one at the
 * next free slot without a drag (a keyboard/pointer-free path).
 *
 * The preview costs a full-note request, so the tray does not read it for every
 * note it lists — only for the head of the list, and for whichever note the user
 * reaches for. Until that read lands the preview is left blank rather than
 * claiming the note is empty.
 */
function TrayItem({ note, hasPreview, onBoard, onAdd, onRequestPreview }: TrayItemProps) {
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: `tray:${note.id}`,
    data: { kind: "tray", noteId: note.id },
    disabled: onBoard,
  });

  const warm = () => onRequestPreview(note.id);

  return (
    <li
      ref={setNodeRef}
      className={`tray__item${onBoard ? " tray__item--on-board" : ""}${isDragging ? " tray__item--dragging" : ""}`}
      data-note-id={note.id}
      onPointerEnter={warm}
      onFocus={warm}
    >
      <button
        type="button"
        className="tray__grab"
        aria-label={`Drag note ${note.title} onto the board`}
        disabled={onBoard}
        {...attributes}
        {...listeners}
      >
        <span className="tray__title">{noteDisplayTitle(note.title)}</span>
        <span className="tray__preview">{hasPreview ? cardPreview(note, 80) || "Empty note" : ""}</span>
      </button>
      <button
        type="button"
        className="tray__add"
        aria-label={onBoard ? `${note.title} is already on the board` : `Add ${note.title} to board`}
        disabled={onBoard}
        onClick={onAdd}
      >
        {onBoard ? "On board" : "Add"}
      </button>
    </li>
  );
}

export interface NoteTrayProps {
  notes: readonly BoardNote[];
  /** Size of the whole accessible set (what `notes` is a prefix of). */
  notesTotal?: number;
  /** True while the board's dataset is being read. */
  loading?: boolean;
  /** False when the read stopped at its cap, so `notes` is a known prefix. */
  complete?: boolean;
  /** False until a read has been attempted: "not yet", never "none". */
  loaded?: boolean;
  /** A message when the read failed; the notes already read stay on screen. */
  error?: string | null;
  onRetry?: (() => void) | undefined;
  /** Full-note lookup for previews (content is not in the summary). */
  noteDetail: (noteId: string) => BoardNoteDetail | undefined;
  /** Ask for one note's content, so its preview can be shown (idempotent). */
  onRequestPreview?: ((noteId: string) => void) | undefined;
  isOnBoard: (noteId: string) => boolean;
  onAddNote: (noteId: string) => void;
  /** Optional folder filter; when set, only that folder's notes are shown. */
  folderFilter?: string | null;
}

/**
 * The note tray: every note the current user can read, ready to be dragged onto
 * the board. It renders the board's dataset — it never fetches and never
 * duplicates note state.
 *
 * That dataset is not the list's: the list is paged and filtered by its current
 * view, so using it here would hide notes past the first page and change the
 * tray when the user changed list view. See `collectBoardNotes`.
 */
export function NoteTray({
  notes,
  notesTotal = 0,
  loading = false,
  complete = true,
  loaded = true,
  error = null,
  onRetry,
  noteDetail,
  onRequestPreview,
  isOnBoard,
  onAddNote,
  folderFilter = null,
}: NoteTrayProps) {
  const visible = folderFilter
    ? notes.filter((note) => note.folder_id === folderFilter)
    : notes;
  const requestPreview = onRequestPreview ?? (() => undefined);
  // "Not read yet" is not "empty": before the first read returns, the tray has
  // nothing to say about how many notes exist.
  const reading = visible.length === 0 && (loading || !loaded);

  return (
    <aside className="tray" aria-label="Note tray">
      <h3 className="tray__heading">Notes</h3>
      {error ? (
        <p className="tray__error" role="alert">
          {error}
          {onRetry ? (
            <>
              {" "}
              <button type="button" className="tray__retry" onClick={onRetry}>
                Retry
              </button>
            </>
          ) : null}
        </p>
      ) : null}
      {visible.length === 0 ? (
        reading ? (
          <p className="tray__loading" role="status">
            Loading notes…
          </p>
        ) : error ? null : (
          <p className="tray__empty">
            {folderFilter ? "No notes in this folder." : "No notes available to place."}
          </p>
        )
      ) : (
        <>
          <ul className="tray__list">
            {visible.map((note) => {
              const detail = noteDetail(note.id);
              return (
                <TrayItem
                  key={note.id}
                  note={{ ...note, ...detail }}
                  hasPreview={detail !== undefined}
                  onBoard={isOnBoard(note.id)}
                  onAdd={() => onAddNote(note.id)}
                  onRequestPreview={requestPreview}
                />
              );
            })}
          </ul>
          {loading ? (
            <p className="tray__loading" role="status">
              Loading more notes…
            </p>
          ) : null}
          {!complete && !loading ? (
            <p className="tray__more" role="status">
              {error
                ? `Showing the ${notes.length} note${notes.length === 1 ? "" : "s"} read of the ${notesTotal} you can read.`
                : `Showing the first ${notes.length} of ${notesTotal} notes you can read.`}
            </p>
          ) : null}
        </>
      )}
    </aside>
  );
}
