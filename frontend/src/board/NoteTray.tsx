import { useDraggable } from "@dnd-kit/core";

import { noteDisplayTitle } from "../lib/noteDisplayTitle";
import { cardPreview } from "./layout";
import type { BoardNote, BoardNoteDetail } from "./types";

interface TrayItemProps {
  note: BoardNoteDetail;
  onBoard: boolean;
  onAdd: () => void;
}

/**
 * One draggable note in the tray.
 *
 * Dragging it onto the canvas places a card; clicking "Add" places one at the
 * next free slot without a drag (a keyboard/pointer-free path).
 */
function TrayItem({ note, onBoard, onAdd }: TrayItemProps) {
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({
    id: `tray:${note.id}`,
    data: { kind: "tray", noteId: note.id },
    disabled: onBoard,
  });

  return (
    <li
      ref={setNodeRef}
      className={`tray__item${onBoard ? " tray__item--on-board" : ""}${isDragging ? " tray__item--dragging" : ""}`}
      data-note-id={note.id}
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
        <span className="tray__preview">{cardPreview(note, 80) || "Empty note"}</span>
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
  /** A message when the read failed; the notes already read stay on screen. */
  error?: string | null;
  onRetry?: (() => void) | undefined;
  /** Full-note lookup for previews (content is not in the summary). */
  noteDetail: (noteId: string) => BoardNoteDetail | undefined;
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
  error = null,
  onRetry,
  noteDetail,
  isOnBoard,
  onAddNote,
  folderFilter = null,
}: NoteTrayProps) {
  const visible = folderFilter
    ? notes.filter((note) => note.folder_id === folderFilter)
    : notes;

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
        loading ? (
          // An empty list while the read is in flight is "not yet", not "none".
          <p className="tray__loading">Loading notes…</p>
        ) : error ? null : (
          <p className="tray__empty">No notes available to place.</p>
        )
      ) : (
        <>
          <ul className="tray__list">
            {visible.map((note) => {
              const detail: BoardNoteDetail = { ...note, ...noteDetail(note.id) };
              return (
                <TrayItem
                  key={note.id}
                  note={detail}
                  onBoard={isOnBoard(note.id)}
                  onAdd={() => onAddNote(note.id)}
                />
              );
            })}
          </ul>
          {loading ? <p className="tray__loading">Loading more notes…</p> : null}
          {!complete && !loading ? (
            <p className="tray__more">
              Showing the first {notes.length} of {notesTotal} notes.
            </p>
          ) : null}
        </>
      )}
    </aside>
  );
}
