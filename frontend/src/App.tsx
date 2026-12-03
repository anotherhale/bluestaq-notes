import { useEffect, useMemo, useState } from "react";

import { HttpNotesApi, type NotesApi } from "./api/client";
import { AppHeader } from "./components/AppHeader";
import { LoginScreen } from "./components/LoginScreen";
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
    workspace.loadingIdentities || workspace.loadingAuth || workspace.loadingNote || workspace.saving;

  // Wait for discovery before deciding: a CAC/SSO button must not flicker in
  // after a demo selector was rendered, and the workspace shell must not flash
  // with a null user.
  if ((workspace.loadingIdentities || workspace.loadingAuth) && !workspace.currentUser) {
    return (
      <div className="app">
        <main className="app__main">
          <p className="workspace__loading">Connecting to the backend…</p>
        </main>
      </div>
    );
  }

  // Not signed in: the login screen is the whole page.
  if (!workspace.currentUser) {
    return (
      <LoginScreen
        authMethods={workspace.authMethods}
        demoEnabled={workspace.demoEnabled}
        identities={workspace.identities}
        error={workspace.error}
        loginUrl={workspace.loginUrl}
        onSelectIdentity={workspace.selectIdentity}
        onDismissError={workspace.dismissError}
      />
    );
  }

  return (
    <div className="app">
      <AppHeader
        currentUser={workspace.currentUser}
        demoEnabled={workspace.demoEnabled && !workspace.authenticatedViaSession}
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
        onLogout={workspace.authenticatedViaSession ? workspace.logout : undefined}
        switchingDisabled={switchingDisabled}
      />

      <main className="app__main">
        {workspace.loadingIdentities || workspace.loadingAuth ? (
          <p className="workspace__loading">Connecting to the backend…</p>
        ) : view === "admin" ? (
          <AdminConsole
            api={client}
            currentUserId={workspace.currentUser?.id ?? null}
            cacEnabled={workspace.authMethods.cac_enabled}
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
          <NoteWorkspace workspace={workspace} api={client} />
        )}
      </main>

      <footer className="app__footer">
        Demonstration client for the Bluestaq Notes REST API. Not production authentication.
      </footer>
    </div>
  );
}
