import { useEffect, useState } from "react";

import type { NotesApi } from "../api/client";
import type { NoteContext } from "../api/types";
import { Banner } from "./Banner";

interface NoteContextPanelProps {
  api: NotesApi;
  noteId: string;
  onOpenNote: (noteId: string) => void;
}

const RELATIONSHIP_LABELS: Record<string, string> = {
  relates_to: "relates to",
  references: "references",
  supersedes: "supersedes",
  updates: "updates",
  derived_from: "derived from",
};

/**
 * The project/team/label/relationship context around one note.
 *
 * The server has already applied the note-read policy to every related note, so
 * a relationship to an unreadable note is simply absent. The panel never
 * resolves a related note itself: it asks the workspace to open it through the
 * normal note route, which authorizes again at that moment.
 */
export function NoteContextPanel({ api, noteId, onOpenNote }: NoteContextPanelProps) {
  const [context, setContext] = useState<{ noteId: string; value: NoteContext } | null>(null);
  const [failure, setFailure] = useState<{ noteId: string; message: string } | null>(null);

  useEffect(() => {
    let cancelled = false;
    setFailure(null);
    api
      .getNoteContext(noteId)
      .then((value) => {
        if (!cancelled) setContext({ noteId, value });
      })
      .catch((caught: unknown) => {
        if (!cancelled) {
          setFailure({
            noteId,
            message: caught instanceof Error ? caught.message : "The context could not be loaded.",
          });
        }
      });
    return () => {
      cancelled = true;
    };
  }, [api, noteId]);

  const value = context?.noteId === noteId ? context.value : null;
  const error = failure?.noteId === noteId ? failure.message : null;

  if (error) return <Banner tone="error">{error}</Banner>;
  if (!value) return null;

  const hasAssociations =
    value.projects.length > 0 ||
    value.teams.length > 0 ||
    value.labels.length > 0 ||
    value.related.length > 0;
  if (!hasAssociations && !value.is_historical) return null;

  return (
    <section className="note-context" aria-label="Note context">
      {value.is_historical ? (
        <p className="note-context__historical">
          This note is historical: another note supersedes or updates it.
        </p>
      ) : null}

      {value.projects.length > 0 ? (
        <div className="note-context__group">
          <h3 className="note-context__heading">Projects</h3>
          <ul className="note-context__chips">
            {value.projects.map((project) => (
              <li key={project.id} className="note-context__chip" title={project.description}>
                {project.name}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {value.teams.length > 0 ? (
        <div className="note-context__group">
          <h3 className="note-context__heading">Teams</h3>
          <ul className="note-context__chips">
            {value.teams.map((team) => (
              <li key={team.id} className="note-context__chip">
                {team.name}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {value.labels.length > 0 ? (
        <div className="note-context__group">
          <h3 className="note-context__heading">Labels</h3>
          <ul className="note-context__chips">
            {value.labels.map((label) => (
              <li key={label.id} className="note-context__chip note-context__chip--label">
                {label.name}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {value.related.length > 0 ? (
        <div className="note-context__group">
          <h3 className="note-context__heading">Related notes</h3>
          <ul className="note-context__related">
            {value.related.map((note) => (
              <li key={note.note_id} className="note-context__related-item">
                <button
                  type="button"
                  className="note-context__related-link"
                  onClick={() => onOpenNote(note.note_id)}
                >
                  {note.title}
                </button>
                <span className="note-context__relationship">
                  {note.direction === "incoming" ? "is " : ""}
                  {RELATIONSHIP_LABELS[note.relationship] ?? note.relationship}
                  {note.direction === "incoming" ? " by this note" : ""}
                </span>
                {note.historical ? (
                  <span className="note-context__badge">historical</span>
                ) : null}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}
