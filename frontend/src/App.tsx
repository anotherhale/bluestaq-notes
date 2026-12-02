import { useEffect, useMemo, useState } from "react";

import { HttpNotesApi, type NotesApi } from "./api/client";
import { AppHeader } from "./components/AppHeader";
import { NoteWorkspace } from "./components/NoteWorkspace";
import { BoardView } from "./board/BoardView";
import { useBoards } from "./board/useBoards";
import { useWorkspace } from "./hooks/useWorkspace";
import { AdminConsole } from "./admin/AdminConsole";
import { AdminAgents } from "./admin/AdminAgents";
import { AskView } from "./ask/AskView";
import { useAskConversation } from "./ask/useAskConversation";

interface AppProps {
  /** Injectable for tests; defaults to the real HTTP client. */
  api?: NotesApi;
}

/** The top-level presentations: the notes list, the board, and the admin console. */
export type AppView = "list" | "board" | "admin" | "agents" | "ask";

/**
 * The application root.
 *
 * It constructs the API client once (or accepts one for tests), hands it to the
 * workspace hook, and renders the header and the active view (list or board).
 * No data fetching or business logic lives here.
 */
export function App({ api }: AppProps) {
  const client = useMemo(() => api ?? new HttpNotesApi(), [api]);
  const workspace = useWorkspace(client);
  const [view, setView] = useState<AppView>("list");

  const boards = useBoards({
    userKey: workspace.currentUser?.id ?? null,
    notes: workspace.boardNotes,
  });

  // The transcript belongs to the identity that asked: the hook clears it when
  // the user changes, so a citation from Alex's answer can never linger in Bob's
  // session and then fail on click.
  const ask = useAskConversation(client, workspace.currentUser?.id ?? null);

  // The board's tray needs every note the user can read, which the paged list
  // deliberately does not hold. Read it when the board is opened (and re-read on
  // a later open, so a note created in the list appears in the tray).
  const loadBoardNotes = workspace.loadBoardNotes;
  const currentUserId = workspace.currentUser?.id ?? null;
  useEffect(() => {
    if (view !== "board") return;
    void loadBoardNotes();
  }, [view, loadBoardNotes, currentUserId]);

  const switchingDisabled =
    workspace.loadingIdentities || workspace.loadingNote || workspace.saving;

  return (
    <div className="app">
      <AppHeader
        currentUser={workspace.currentUser}
        demoEnabled={workspace.demoEnabled}
        demoHeader={workspace.demoHeader}
        identities={workspace.identities}
        searchQuery={workspace.searchQuery}
        sort={workspace.sort}
        resultCount={workspace.notesTotal}
        loadingNotes={workspace.loadingNotes}
        view={view}
        onViewChange={setView}
        onQueryChange={workspace.setSearchQuery}
        onSortChange={workspace.setSort}
        onSelectIdentity={workspace.selectIdentity}
        onRefresh={workspace.refresh}
        switchingDisabled={switchingDisabled}
      />

      {!workspace.loadingIdentities && !workspace.demoEnabled ? (
        <div className="app__notice">
          <p>
            This client expects the development demo authentication mode. Start the backend
            with <code>AUTH_DEMO_ENABLED=true</code> and <code>ENVIRONMENT=development</code>.
          </p>
        </div>
      ) : null}

      <main className="app__main">
        {workspace.loadingIdentities ? (
          <p className="workspace__loading">Connecting to the backend…</p>
        ) : view === "admin" ? (
          <AdminConsole
            api={client}
            currentUserId={workspace.currentUser?.id ?? null}
            userLabel={(userId) =>
              workspace.shareCandidates.find((u) => u.id === userId)?.display_name ??
              userId.slice(0, 8)
            }
          />
        ) : view === "agents" ? (
          <AdminAgents
            api={client}
            userLabel={(userId) =>
              workspace.shareCandidates.find((u) => u.id === userId)?.display_name ??
              userId.slice(0, 8)
            }
          />
        ) : view === "board" ? (
          <BoardView
            boards={boards}
            notes={workspace.boardNotes}
            notesTotal={workspace.boardNotesTotal}
            notesLoading={workspace.boardNotesLoading}
            notesComplete={workspace.boardNotesComplete}
            notesLoaded={workspace.boardNotesLoaded}
            notesError={workspace.boardNotesError?.message ?? null}
            onRetryNotes={() => void workspace.loadBoardNotes()}
            noteDetail={workspace.noteDetail}
            requestNoteDetail={workspace.requestNoteDetail}
            folders={workspace.folders}
            onOpenNote={(noteId) => {
              setView("list");
              workspace.selectNote(noteId);
            }}
          />
        ) : view === "ask" ? (
          <AskView
            conversation={ask}
            onOpenNote={(noteId) => {
              setView("list");
              workspace.selectNote(noteId);
            }}
          />
        ) : (
          <NoteWorkspace workspace={workspace} />
        )}
      </main>

      <footer className="app__footer">
        Demonstration client for the Bluestaq Notes REST API. Not production authentication.
      </footer>
    </div>
  );
}
