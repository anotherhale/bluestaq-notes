/**
 * useWorkspace — the single application layer.
 *
 * This hook owns all state and is the only place (besides the API client it is
 * given) that talks to the backend. Components are purely presentational: they
 * receive data and callbacks through props and never call fetch or know a URL.
 *
 * It deliberately contains NO authorization logic. It may *hide* controls the
 * backend would reject (for usability), but every action is still enforced by
 * the backend, and backend errors are surfaced verbatim.
 *
 * Navigation, search, filtering and sorting are all resolved server-side: the
 * hook sends the active view/folder/query/sort to the API and renders exactly
 * what comes back, so it can never display a note the caller may not read.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import type { NotesApi } from "../api/client";
import { ApiError, toApiError } from "../api/errors";
import { NOTES_PAGE_SIZE } from "../api/pagination";
import type {
  AuthMethods,
  CurrentUser,
  DemoIdentity,
  Folder,
  Note,
  NoteListQuery,
  NoteSort,
  NotesView,
  NoteSummary,
  Permission,
  PermissionLevel,
  User,
  ShareableTeam,
  TeamPermission,
} from "../api/types";
import { collectBoardNotes } from "../board/boardNotes";

/** The top-level navigation destinations shown in the sidebar. */
export type NavView = "drive" | "all" | "starred" | "shared";

export interface NoteDraft {
  title: string;
  content: string;
}

export interface ConflictState {
  message: string;
}

/** Delay before a keystroke becomes a search request. */
const SEARCH_DEBOUNCE_MS = 250;

export interface Workspace {
  // Authentication
  /** Which login mechanisms the deployment offers. */
  authMethods: AuthMethods;
  /** True until both login discovery and demo discovery have settled. */
  loadingAuth: boolean;
  /** True when the current user came from an OIDC/CAC session, not a demo id. */
  authenticatedViaSession: boolean;
  /** End the browser session and return to the login screen. */
  logout: () => Promise<void>;
  /** Absolute URL for a full-page CAC or OIDC login navigation. */
  loginUrl: (provider: "cac" | "oidc") => string;

  // Demo identity
  demoEnabled: boolean;
  demoHeader: string;
  identities: DemoIdentity[];
  currentUser: CurrentUser | null;

  // Navigation and filters
  view: NavView;
  selectedFolderId: string | null;
  searchQuery: string;
  sort: NoteSort;
  folders: Folder[];

  // Notes
  notes: NoteSummary[];
  notesTotal: number;
  /** True while another page of the list is in flight (`loadMoreNotes`). */
  loadingMoreNotes: boolean;
  /** True when the server holds notes beyond the ones loaded. */
  hasMoreNotes: boolean;
  /** Append the next page, preserving the current filters, sort and search. */
  loadMoreNotes: () => Promise<void>;
  selectedNoteId: string | null;
  selectedNote: Note | null;
  draft: NoteDraft;
  isDirty: boolean;

  /**
   * A cache of fully-loaded notes (with content), keyed by id.
   *
   * The board reads previews from this cache. It is populated whenever a note
   * is fetched and can be warmed on demand via `requestNoteDetail`, so board
   * components never issue their own requests.
   */
  noteDetail: (noteId: string) => Note | undefined;
  requestNoteDetail: (noteId: string) => void;

  /**
   * The board's dataset: every note the caller can read, not the list's page.
   *
   * The list is paged and filtered by the current view/folder/search, so its
   * `notes` is a prefix of a query — not "the notes this user can place on a
   * board". The tray walks the accessible set to the end when the board is
   * opened; `complete` is false when the walk stopped at its page cap.
   */
  boardNotes: NoteSummary[];
  boardNotesTotal: number;
  boardNotesLoading: boolean;
  boardNotesComplete: boolean;
  /** False until a read has been attempted, so "no notes" is never assumed. */
  boardNotesLoaded: boolean;
  boardNotesError: ApiError | null;
  loadBoardNotes: () => Promise<void>;

  // Sharing (owner view)
  permissions: Permission[];
  shareCandidates: User[];
  teamPermissions: TeamPermission[];
  shareableTeams: ShareableTeam[];

  // Loading / error / conflict
  loadingIdentities: boolean;
  loadingNotes: boolean;
  loadingNote: boolean;
  loadingFolders: boolean;
  saving: boolean;
  deleting: boolean;
  sharing: boolean;
  error: ApiError | null;
  conflict: ConflictState | null;
  notice: string | null;

  // Actions
  selectIdentity: (userId: string) => void;
  refresh: () => void;
  setView: (view: NavView) => void;
  selectFolder: (folderId: string | null) => void;
  setSearchQuery: (query: string) => void;
  setSort: (sort: NoteSort) => void;
  selectNote: (noteId: string) => void;
  clearSelection: () => void;
  updateDraft: (patch: Partial<NoteDraft>) => void;
  adoptCanonicalContent: (content: string) => void;
  createNote: (input: NoteDraft, folderId?: string | null) => Promise<boolean>;
  saveNote: () => Promise<boolean>;
  deleteNote: (noteId?: string) => Promise<boolean>;
  reloadSelectedNote: () => Promise<void>;
  toggleStar: (noteId: string, starred: boolean) => Promise<boolean>;
  moveNote: (noteId: string, folderId: string | null) => Promise<boolean>;
  createFolder: (name: string) => Promise<boolean>;
  renameFolder: (folderId: string, name: string) => Promise<boolean>;
  deleteFolder: (folderId: string) => Promise<boolean>;
  grantPermission: (userId: string, level: PermissionLevel) => Promise<boolean>;
  revokePermission: (userId: string) => Promise<boolean>;
  grantTeamPermission: (teamId: string, level: PermissionLevel) => Promise<boolean>;
  revokeTeamPermission: (teamId: string) => Promise<boolean>;
  dismissError: () => void;
}

/**
 * Append a page to the notes already loaded, dropping repeats.
 *
 * Offset paging is not a snapshot: a note edited between two requests can slide
 * from one page into the next, so the same id may arrive twice. Keeping the
 * first occurrence preserves the order the server gave the list, and the count
 * stays honest instead of inflating by the overlap.
 */
function mergeNotePages(current: NoteSummary[], incoming: NoteSummary[]): NoteSummary[] {
  const seen = new Set(current.map((note) => note.id));
  const merged = [...current];
  for (const note of incoming) {
    if (seen.has(note.id)) continue;
    seen.add(note.id);
    merged.push(note);
  }
  return merged;
}

export function useWorkspace(api: NotesApi): Workspace {
  const [authMethods, setAuthMethods] = useState<AuthMethods>({
    cac_enabled: false,
    oidc_login_enabled: false,
    demo_enabled: false,
  });
  const [loadingAuth, setLoadingAuth] = useState(true);
  const [authenticatedViaSession, setAuthenticatedViaSession] = useState(false);
  const [demoEnabled, setDemoEnabled] = useState(false);
  const [demoHeader, setDemoHeader] = useState("X-Demo-User-ID");
  const [identities, setIdentities] = useState<DemoIdentity[]>([]);
  const [currentUser, setCurrentUser] = useState<CurrentUser | null>(null);

  const [view, setViewState] = useState<NavView>("drive");
  const [selectedFolderId, setSelectedFolderId] = useState<string | null>(null);
  const [searchQuery, setSearchQueryState] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [sort, setSortState] = useState<NoteSort>("-updated_at");
  const [folders, setFolders] = useState<Folder[]>([]);

  const [notes, setNotes] = useState<NoteSummary[]>([]);
  const [notesTotal, setNotesTotal] = useState(0);
  const [loadingMoreNotes, setLoadingMoreNotes] = useState(false);
  /**
   * How far into the current result set the list has read.
   *
   * `offset` counts what the *server* returned, not what survived
   * deduplication, so an overlapping page still moves the window forward
   * instead of refetching the same rows forever. `exhausted` is set when a page
   * comes back empty: the server then has nothing more to give even if `total`
   * still claims otherwise.
   *
   * Invariant: only a load that owns the list writes this (`loadNotes` starts
   * it, `loadMoreNotes` advances it). Clearing the workspace clears `notes` and
   * `notesTotal` and leaves the cursor alone — `hasMoreNotes` compares the
   * cursor against the total, so zero notes means "nothing more" until the next
   * load lands.
   */
  const [notePage, setNotePage] = useState<{ offset: number; exhausted: boolean }>({
    offset: 0,
    exhausted: false,
  });
  const [selectedNoteId, setSelectedNoteId] = useState<string | null>(null);
  const [selectedNote, setSelectedNote] = useState<Note | null>(null);
  const [draft, setDraft] = useState<NoteDraft>({ title: "", content: "" });

  /**
   * The board's dataset (see `loadBoardNotes`).
   *
   * Kept separate from `notes` because it answers a different question: `notes`
   * is the current list page, this is every note the caller may place on a
   * board. It carries its own generation for the same reason the list does — an
   * answer issued for the previous identity must not land in the new one.
   */
  const [boardNotes, setBoardNotes] = useState<NoteSummary[]>([]);
  const [boardNotesTotal, setBoardNotesTotal] = useState(0);
  const [boardNotesLoading, setBoardNotesLoading] = useState(false);
  const [boardNotesComplete, setBoardNotesComplete] = useState(true);
  const [boardNotesLoaded, setBoardNotesLoaded] = useState(false);
  const [boardNotesError, setBoardNotesError] = useState<ApiError | null>(null);

  /**
   * The document as it was loaded (or last saved), which is what "dirty" is
   * measured against.
   *
   * It cannot be `selectedNote.content`: the editor re-serialises what it parses
   * (`&middot;` becomes `·`, bare text gains a `<p>`), so comparing the draft
   * against the stored bytes reports that normalisation as a user edit. The
   * editor therefore reports its canonical form back once per load and this
   * baseline follows it — see `adoptCanonicalContent`.
   *
   * Invariant: set in the same batch as every `setSelectedNote` that makes a
   * note readable (`loadNote`, `saveNote`). It is not reset when the selection
   * clears, because `isDirty` only reads it while a note is selected.
   */
  const [draftBaseline, setDraftBaseline] = useState<NoteDraft>({ title: "", content: "" });

  // Fully-loaded notes (with content), so the board can show previews without
  // issuing its own requests. Never persisted; cleared on identity change.
  const [noteCache, setNoteCache] = useState<Record<string, Note>>({});

  const [permissions, setPermissions] = useState<Permission[]>([]);
  const [shareCandidates, setShareCandidates] = useState<User[]>([]);
  const [teamPermissions, setTeamPermissions] = useState<TeamPermission[]>([]);
  const [shareableTeams, setShareableTeams] = useState<ShareableTeam[]>([]);

  const [loadingIdentities, setLoadingIdentities] = useState(true);
  const [loadingNotes, setLoadingNotes] = useState(false);
  const [loadingNote, setLoadingNote] = useState(false);
  const [loadingFolders, setLoadingFolders] = useState(false);
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [sharing, setSharing] = useState(false);

  const [error, setError] = useState<ApiError | null>(null);
  const [conflict, setConflict] = useState<ConflictState | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Guards against duplicate submissions from repeated clicks: the disabled
  // state is the UI affordance, this ref is the correctness backstop.
  const busyRef = useRef(false);
  const noteLoadSequenceRef = useRef(0);

  /**
   * Generation of the note list currently on screen.
   *
   * Every load that replaces the list (a filter or identity change, an explicit
   * reload, a mutation that re-queries) bumps it. A response carries the
   * generation it was issued under and is discarded if that has moved on: a
   * slow page from the previous identity, the previous folder or the previous
   * search must never land in a workspace it no longer describes.
   */
  const noteListGenerationRef = useRef(0);
  const loadingMoreRef = useRef(false);
  const boardNotesGenerationRef = useRef(0);

  const isDirty = useMemo(() => {
    if (!selectedNote) return draft.title.trim().length > 0 || draft.content.length > 0;
    return draft.title !== draftBaseline.title || draft.content !== draftBaseline.content;
  }, [selectedNote, draftBaseline, draft]);

  // -- bootstrap ----------------------------------------------------------

  const loadAuth = useCallback(async () => {
    setLoadingIdentities(true);
    setLoadingAuth(true);
    try {
      const [demo, methods] = await Promise.all([
        api.getDemoIdentities(),
        api.getAuthMethods(),
      ]);
      setDemoEnabled(demo.enabled);
      setDemoHeader(demo.header);
      setIdentities(demo.items);
      setAuthMethods(methods);

      // Auto-select a demo identity only when demo is the *only* way in. If a
      // CAC or OIDC login is offered, choosing a demo identity for the visitor
      // would bypass the login screen (and, on a CAC deployment, the hardware).
      const browserLogin = methods.cac_enabled || methods.oidc_login_enabled;
      if (demo.enabled && !browserLogin && demo.items.length > 0) {
        const first = demo.items[0];
        if (first && api.selectedIdentity() === null) {
          api.selectIdentity(first.id);
        }
      }
    } catch (caught) {
      setError(toApiError(caught));
    } finally {
      setLoadingIdentities(false);
      setLoadingAuth(false);
    }
  }, [api]);

  const loadCurrentUser = useCallback(async () => {
    try {
      const user = await api.getCurrentUser();
      setCurrentUser(user);
      // A user resolved without a demo id came from an ambient session.
      setAuthenticatedViaSession(user !== null && api.selectedIdentity() === null);
    } catch (caught) {
      setCurrentUser(null);
      setAuthenticatedViaSession(false);
      setError(toApiError(caught));
    }
  }, [api]);

  // -- queries ------------------------------------------------------------

  const buildQuery = useCallback(
    (
      overrides: {
        view?: NavView;
        folderId?: string | null;
        query?: string;
        sort?: NoteSort;
        offset?: number;
      } = {},
    ) => {
      const activeView = overrides.view ?? view;
      const folderId = overrides.folderId !== undefined ? overrides.folderId : selectedFolderId;
      const q = overrides.query !== undefined ? overrides.query : debouncedQuery;
      const activeSort = overrides.sort ?? sort;

      const viewMap: Record<NavView, NotesView> = {
        drive: "owned",
        all: "all",
        starred: "all",
        shared: "shared",
      };
      // Build the query incrementally so absent filters are omitted entirely
      // (the client treats a missing key and an undefined value the same, but
      // building it this way keeps `exactOptionalPropertyTypes` happy).
      const result: NoteListQuery = {
        view: viewMap[activeView],
        sort: activeSort,
        limit: NOTES_PAGE_SIZE,
        offset: overrides.offset ?? 0,
      };
      const trimmed = q.trim();
      if (trimmed) result.q = trimmed;
      // A folder selection implies an owned-notes folder filter. Starred and
      // shared views ignore the folder selection (folders are per-owner).
      if (activeView === "drive" && folderId) result.folder_id = folderId;
      if (activeView === "starred") result.starred = true;
      return result;
    },
    [view, selectedFolderId, debouncedQuery, sort],
  );

  const hasMoreNotes = !notePage.exhausted && notePage.offset < notesTotal;

  const loadNotes = useCallback(
    async (overrides: Parameters<typeof buildQuery>[0] = {}) => {
      // A fresh load replaces the list, so it owns a new generation and any
      // load-more still in flight for the old one is now stale.
      const generation = (noteListGenerationRef.current += 1);
      if (!currentUser) {
        setNotes([]);
        setNotesTotal(0);
        setNotePage({ offset: 0, exhausted: false });
        return;
      }
      setLoadingNotes(true);
      try {
        const result = await api.listNotes(buildQuery(overrides));
        if (generation !== noteListGenerationRef.current) return;
        setNotes(mergeNotePages([], result.items));
        setNotesTotal(result.meta.total);
        setNotePage({
          offset: result.meta.offset + result.items.length,
          exhausted: result.items.length === 0,
        });
      } catch (caught) {
        if (generation !== noteListGenerationRef.current) return;
        setNotes([]);
        setNotesTotal(0);
        setNotePage({ offset: 0, exhausted: false });
        setError(toApiError(caught));
      } finally {
        if (generation === noteListGenerationRef.current) setLoadingNotes(false);
      }
    },
    [api, buildQuery, currentUser],
  );

  /**
   * Append the next page of the current result set.
   *
   * A failure leaves the notes already on screen and the cursor untouched, so
   * the user can retry; it never half-applies a page.
   *
   * `loadingNotes` means a load that replaces the list is in flight. That load
   * already owns a new generation, so its answer will replace these notes — but
   * a page requested *now* would go out against the new filters with the old
   * cursor, and it would land after the replacement, appending a window from the
   * middle of a list we have only seen the start of.
   */
  const loadMoreNotes = useCallback(async (): Promise<void> => {
    if (loadingMoreRef.current || loadingNotes || !hasMoreNotes) return;
    if (!currentUser) return;
    const generation = noteListGenerationRef.current;
    loadingMoreRef.current = true;
    setLoadingMoreNotes(true);
    setError(null);
    try {
      const result = await api.listNotes(buildQuery({ offset: notePage.offset }));
      if (generation !== noteListGenerationRef.current) return;
      setNotes((prev) => mergeNotePages(prev, result.items));
      setNotesTotal(result.meta.total);
      setNotePage({
        offset: result.meta.offset + result.items.length,
        exhausted: result.items.length === 0,
      });
    } catch (caught) {
      if (generation !== noteListGenerationRef.current) return;
      setError(toApiError(caught));
    } finally {
      loadingMoreRef.current = false;
      setLoadingMoreNotes(false);
    }
  }, [api, buildQuery, currentUser, hasMoreNotes, loadingNotes, notePage.offset]);

  /**
   * Read the board's dataset: every note the caller may place on a board.
   *
   * The list's cursor cannot serve this. It advances only when the user asks,
   * and it carries the list's view, folder and search — so `notes` is a prefix
   * of a query, not "the notes this user can read". `view=all` is the
   * accessible set the server already defines (owned plus shared), in the
   * server's default order. The list's `sort` is deliberately *not* passed: the
   * board renders that sort control, and tying the dataset read to it re-walks
   * every page on each change — fifty requests on a thousand-note account, spent
   * by a control that does not change which notes exist. The tray's order is its
   * own; placing a note never depends on it.
   *
   * Bounded and generation-guarded: the walk stops at `BOARD_NOTES_MAX_PAGES`
   * and says so, and an answer issued for another identity is dropped on
   * arrival. A failed page keeps what the walk already read, so the tray stays
   * usable and the user can retry; the old dataset is kept only when the walk
   * read nothing at all, because replacing it with nothing would be worse.
   */
  const loadBoardNotes = useCallback(async (): Promise<void> => {
    const generation = (boardNotesGenerationRef.current += 1);
    if (!currentUser) {
      setBoardNotes([]);
      setBoardNotesTotal(0);
      setBoardNotesComplete(true);
      setBoardNotesLoaded(false);
      setBoardNotesError(null);
      setBoardNotesLoading(false);
      return;
    }
    setBoardNotesLoading(true);
    setBoardNotesError(null);
    const result = await collectBoardNotes(
      (offset, limit) => api.listNotes({ view: "all", limit, offset }),
      { isStale: () => generation !== boardNotesGenerationRef.current },
    );
    if (generation !== boardNotesGenerationRef.current) return;
    if (result.error && result.items.length === 0) {
      setBoardNotesError(result.error);
    } else {
      setBoardNotes(result.items);
      setBoardNotesTotal(result.total);
      setBoardNotesComplete(result.complete);
      setBoardNotesError(result.error);
    }
    setBoardNotesLoaded(true);
    setBoardNotesLoading(false);
  }, [api, currentUser]);

  const loadFolders = useCallback(async () => {
    if (!currentUser) {
      setFolders([]);
      return;
    }
    setLoadingFolders(true);
    try {
      const result = await api.listFolders();
      setFolders(result.items);
    } catch (caught) {
      setFolders([]);
      setError(toApiError(caught));
    } finally {
      setLoadingFolders(false);
    }
  }, [api, currentUser]);

  const loadPermissions = useCallback(
    async (noteId: string, requestSequence?: number) => {
      try {
        const result = await api.listPermissions(noteId);
        if (requestSequence !== undefined && requestSequence !== noteLoadSequenceRef.current) return;
        setPermissions(result.items);
      } catch (caught) {
        if (requestSequence !== undefined && requestSequence !== noteLoadSequenceRef.current) return;
        const apiError = toApiError(caught);
        // 403/404 simply means "not the owner": no permission list to show.
        if (!apiError.isForbidden && !apiError.isNotFound) {
          setError(apiError);
        }
        setPermissions([]);
      }
    },
    [api],
  );

  const loadTeamPermissions = useCallback(
    async (noteId: string, requestSequence?: number) => {
      try {
        const result = await api.listTeamPermissions(noteId);
        if (requestSequence !== undefined && requestSequence !== noteLoadSequenceRef.current) return;
        setTeamPermissions(result.items);
      } catch (caught) {
        if (requestSequence !== undefined && requestSequence !== noteLoadSequenceRef.current) return;
        const apiError = toApiError(caught);
        if (!apiError.isForbidden && !apiError.isNotFound) setError(apiError);
        setTeamPermissions([]);
      }
    },
    [api],
  );

  const loadShareableTeams = useCallback(async () => {
    const identityId = api.selectedIdentity();
    if (!identityId) {
      setShareableTeams([]);
      return;
    }
    try {
      const organizations = await api.listOrganizations();
      const activeOrganizations = organizations.items.filter((org) => org.status === "active");
      const teamsByOrganization = await Promise.all(
        activeOrganizations.map(async (organization) => ({
          organization,
          teams: await api.listTeams(organization.id),
        })),
      );
      // A request from the previous demo identity must never repopulate its
      // organization/team names after the user switches identities.
      if (api.selectedIdentity() !== identityId) return;
      setShareableTeams(
        teamsByOrganization.flatMap(({ organization, teams }) =>
          teams.items.map((team) => ({ ...team, organization_name: organization.name })),
        ),
      );
    } catch (caught) {
      if (api.selectedIdentity() !== identityId) return;
      setShareableTeams([]);
      setError(toApiError(caught));
    }
  }, [api]);


  const loadNote = useCallback(
    async (noteId: string) => {
      const requestSequence = ++noteLoadSequenceRef.current;
      setLoadingNote(true);
      setError(null);
      try {
        const note = await api.getNote(noteId);
        if (requestSequence !== noteLoadSequenceRef.current) return;
        setSelectedNote(note);
        setSelectedNoteId(note.id);
        setDraft({ title: note.title, content: note.content });
        setDraftBaseline({ title: note.title, content: note.content });
        setNoteCache((prev) => ({ ...prev, [note.id]: note }));
        setConflict(null);
        // Only the owner may list permissions; others would receive 403/404.
        if (currentUser && note.owner_id === currentUser.id) {
          await Promise.all([
            loadPermissions(note.id, requestSequence),
            loadTeamPermissions(note.id, requestSequence),
          ]);
        } else {
          setPermissions([]);
          setTeamPermissions([]);
        }
      } catch (caught) {
        if (requestSequence !== noteLoadSequenceRef.current) return;
        const apiError = toApiError(caught);
        // A note that vanished or became inaccessible: drop the selection.
        if (apiError.isNotFound || apiError.isForbidden) {
          setSelectedNote(null);
          setSelectedNoteId(null);
          setNotice("That note is no longer available to you.");
        } else {
          setError(apiError);
        }
      } finally {
        if (requestSequence === noteLoadSequenceRef.current) setLoadingNote(false);
      }
    },
    [api, currentUser, loadPermissions, loadTeamPermissions],
  );

  const loadShareCandidates = useCallback(async () => {
    const identityId = api.selectedIdentity();
    if (!identityId) {
      setShareCandidates([]);
      return;
    }
    try {
      const result = await api.listUsers();
      if (api.selectedIdentity() !== identityId) return;
      setShareCandidates(result.items);
    } catch (caught) {
      if (api.selectedIdentity() !== identityId) return;
      setError(toApiError(caught));
    }
  }, [api]);

  // Initial bootstrap: discover demo identities and the current user.
  useEffect(() => {
    void loadAuth();
  }, [loadAuth]);

  useEffect(() => {
    if (!loadingIdentities) {
      void loadCurrentUser();
    }
  }, [loadingIdentities, loadCurrentUser]);

  useEffect(() => {
    if (currentUser) {
      void loadNotes();
      void loadFolders();
      void loadShareCandidates();
      void loadShareableTeams();
    }
    // loadNotes depends on the active filters; those changes trigger their own
    // effect below, so this effect intentionally keys on identity only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentUser, loadFolders, loadShareCandidates, loadShareableTeams]);

  // Debounce the search box so a request is not sent on every keystroke.
  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQuery(searchQuery), SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [searchQuery]);

  // Re-query whenever the resolved filters change (and once the user exists).
  useEffect(() => {
    if (currentUser) {
      void loadNotes();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentUser, view, selectedFolderId, debouncedQuery, sort]);

  // -- identity -----------------------------------------------------------

  /**
   * Drop every user-specific value.
   *
   * Bumping the list generation first is what makes this true for requests
   * already in flight: their answers are dropped on arrival instead of being
   * appended to the next user's list.
   */
  const clearUserState = useCallback(() => {
    noteListGenerationRef.current += 1;
    boardNotesGenerationRef.current += 1;
    noteLoadSequenceRef.current += 1;
    setSelectedNote(null);
    setSelectedNoteId(null);
    setDraft({ title: "", content: "" });
    setPermissions([]);
    setTeamPermissions([]);
    setShareableTeams([]);
    setConflict(null);
    setError(null);
    setNotice(null);
    setNotes([]);
    setNotesTotal(0);
    setFolders([]);
    setSelectedFolderId(null);
    setNoteCache({});
    requestedDetailRef.current.clear();
    setViewState("drive");
    setSearchQueryState("");
    setDebouncedQuery("");
    setCurrentUser(null);
    setAuthenticatedViaSession(false);
    setBoardNotes([]);
    setBoardNotesTotal(0);
    setBoardNotesComplete(true);
    setBoardNotesLoaded(false);
    setBoardNotesError(null);
    setBoardNotesLoading(false);
  }, []);

  const selectIdentity = useCallback(
    (userId: string) => {
      clearUserState();
      api.selectIdentity(userId);
      void loadCurrentUser();
    },
    [api, clearUserState, loadCurrentUser],
  );

  const logout = useCallback(async () => {
    clearUserState();
    try {
      await api.logout();
    } catch (caught) {
      // The local identity is gone regardless; report why the server call
      // failed so the user is not told a session was revoked when it was not.
      setError(toApiError(caught));
    }
    api.selectIdentity(null);
  }, [api, clearUserState]);

  const loginUrl = useCallback(
    (provider: "cac" | "oidc") => api.loginUrl(provider),
    [api],
  );

  const refresh = useCallback(() => {
    void loadCurrentUser();
    void loadNotes();
    void loadFolders();
    if (selectedNoteId) {
      void loadNote(selectedNoteId);
    }
  }, [loadCurrentUser, loadNotes, loadFolders, loadNote, selectedNoteId]);

  // -- navigation ---------------------------------------------------------

  const setView = useCallback((next: NavView) => {
    setViewState(next);
    // Folder selection only applies to the "My Drive" destination.
    setSelectedFolderId(null);
  }, []);

  const selectFolder = useCallback((folderId: string | null) => {
    setSelectedFolderId(folderId);
    setViewState("drive");
  }, []);

  const setSearchQuery = useCallback((query: string) => {
    setSearchQueryState(query);
  }, []);

  const setSort = useCallback((next: NoteSort) => {
    setSortState(next);
  }, []);

  const selectNote = useCallback(
    (noteId: string) => {
      void loadNote(noteId);
    },
    [loadNote],
  );

  const clearSelection = useCallback(() => {
    noteLoadSequenceRef.current += 1;
    setSelectedNote(null);
    setSelectedNoteId(null);
    setDraft({ title: "", content: "" });
    setPermissions([]);
    setTeamPermissions([]);
    setConflict(null);
  }, []);

  const updateDraft = useCallback((patch: Partial<NoteDraft>) => {
    setDraft((prev) => ({ ...prev, ...patch }));
  }, []);

  /**
   * Adopt the editor's serialisation of the document it just loaded.
   *
   * ProseMirror rewrites what it parses, so the loaded HTML and the editor's
   * HTML differ for a note nobody has touched. Moving both the draft and the
   * baseline onto that canonical form keeps "dirty" meaning "the user changed
   * something": it stops a freshly opened note from claiming unsaved changes
   * and from offering a Save that would rewrite the note for no reason.
   *
   * The title is untouched — a plain input has no normalisation.
   */
  const adoptCanonicalContent = useCallback((content: string) => {
    setDraft((prev) => (prev.content === content ? prev : { ...prev, content }));
    setDraftBaseline((prev) => (prev.content === content ? prev : { ...prev, content }));
  }, []);

  // -- mutations ----------------------------------------------------------

  const createNote = useCallback(
    async (input: NoteDraft, folderId?: string | null): Promise<boolean> => {
      if (busyRef.current) return false;
      busyRef.current = true;
      setSaving(true);
      setError(null);
      setConflict(null);
      try {
        const created = await api.createNote({
          title: input.title,
          content: input.content,
          folder_id: folderId ?? null,
        });
        await loadNotes();
        await loadNote(created.id);
        setNotice("Note created.");
        return true;
      } catch (caught) {
        setError(toApiError(caught));
        return false;
      } finally {
        setSaving(false);
        busyRef.current = false;
      }
    },
    [api, loadNotes, loadNote],
  );

  const saveNote = useCallback(async (): Promise<boolean> => {
    if (!selectedNote || busyRef.current) return false;
    busyRef.current = true;
    setSaving(true);
    setError(null);
    setConflict(null);
    try {
      // Send the version we loaded: the backend rejects a stale write with 409.
      const updated = await api.updateNote(selectedNote.id, {
        title: draft.title,
        content: draft.content,
        version: selectedNote.version,
      });
      setSelectedNote(updated);
      setDraft({ title: updated.title, content: updated.content });
      setDraftBaseline({ title: updated.title, content: updated.content });
      setNotice("Changes saved.");
      await loadNotes();
      return true;
    } catch (caught) {
      const apiError = toApiError(caught);
      if (apiError.isConflict) {
        // Preserve the user's unsaved content; offer an explicit reload.
        setConflict({ message: apiError.message });
      } else {
        setError(apiError);
      }
      return false;
    } finally {
      setSaving(false);
      busyRef.current = false;
    }
  }, [api, selectedNote, draft, loadNotes]);

  const deleteNote = useCallback(
    async (noteId?: string): Promise<boolean> => {
      const targetId = noteId ?? selectedNote?.id;
      if (!targetId || busyRef.current) return false;
      busyRef.current = true;
      setDeleting(true);
      setError(null);
      try {
        await api.deleteNote(targetId);
        if (selectedNote?.id === targetId) {
          clearSelection();
        }
        await loadNotes();
        setNotice("Note deleted.");
        return true;
      } catch (caught) {
        setError(toApiError(caught));
        return false;
      } finally {
        setDeleting(false);
        busyRef.current = false;
      }
    },
    [api, selectedNote, clearSelection, loadNotes],
  );

  const reloadSelectedNote = useCallback(async () => {
    if (!selectedNoteId) return;
    setConflict(null);
    await loadNote(selectedNoteId);
  }, [selectedNoteId, loadNote]);

  const toggleStar = useCallback(
    async (noteId: string, starred: boolean): Promise<boolean> => {
      // Optimistic update: flip the star locally, roll back on failure.
      const snapshot = notes;
      setNotes((prev) =>
        prev.map((note) => (note.id === noteId ? { ...note, is_starred: starred } : note)),
      );
      if (selectedNote?.id === noteId) {
        setSelectedNote({ ...selectedNote, is_starred: starred });
      }
      try {
        const updated = starred ? await api.starNote(noteId) : await api.unstarNote(noteId);
        if (selectedNote?.id === noteId) {
          setSelectedNote(updated);
        }
        // A star change can add/remove the note from the Starred view.
        if (view === "starred") {
          await loadNotes();
        } else {
          setNotes((prev) =>
            prev.map((note) => (note.id === noteId ? { ...note, is_starred: updated.is_starred } : note)),
          );
        }
        return true;
      } catch (caught) {
        setNotes(snapshot); // roll back
        if (selectedNote?.id === noteId) {
          setSelectedNote(selectedNote);
        }
        setError(toApiError(caught));
        return false;
      }
    },
    [api, notes, selectedNote, view, loadNotes],
  );

  const moveNote = useCallback(
    async (noteId: string, folderId: string | null): Promise<boolean> => {
      if (busyRef.current) return false;
      busyRef.current = true;
      setError(null);
      try {
        const updated = await api.moveNote(noteId, { folder_id: folderId });
        if (selectedNote?.id === noteId) {
          setSelectedNote(updated);
        }
        // A move changes which folder view the note belongs to.
        await loadNotes();
        setNotice("Note moved.");
        return true;
      } catch (caught) {
        setError(toApiError(caught));
        return false;
      } finally {
        busyRef.current = false;
      }
    },
    [api, selectedNote, loadNotes],
  );

  const createFolder = useCallback(
    async (name: string): Promise<boolean> => {
      if (busyRef.current) return false;
      busyRef.current = true;
      setError(null);
      try {
        const folder = await api.createFolder({ name });
        await loadFolders();
        setSelectedFolderId(folder.id);
        setViewState("drive");
        setNotice("Folder created.");
        return true;
      } catch (caught) {
        setError(toApiError(caught));
        return false;
      } finally {
        busyRef.current = false;
      }
    },
    [api, loadFolders],
  );

  const renameFolder = useCallback(
    async (folderId: string, name: string): Promise<boolean> => {
      if (busyRef.current) return false;
      busyRef.current = true;
      setError(null);
      try {
        await api.renameFolder(folderId, { name });
        await loadFolders();
        setNotice("Folder renamed.");
        return true;
      } catch (caught) {
        setError(toApiError(caught));
        return false;
      } finally {
        busyRef.current = false;
      }
    },
    [api, loadFolders],
  );

  const deleteFolder = useCallback(
    async (folderId: string): Promise<boolean> => {
      if (busyRef.current) return false;
      busyRef.current = true;
      setError(null);
      try {
        await api.deleteFolder(folderId);
        if (selectedFolderId === folderId) {
          setSelectedFolderId(null);
        }
        await loadFolders();
        await loadNotes();
        setNotice("Folder deleted; its notes moved to My Drive.");
        return true;
      } catch (caught) {
        setError(toApiError(caught));
        return false;
      } finally {
        busyRef.current = false;
      }
    },
    [api, selectedFolderId, loadFolders, loadNotes],
  );

  const grantPermission = useCallback(
    async (userId: string, level: PermissionLevel): Promise<boolean> => {
      if (!selectedNote || busyRef.current) return false;
      busyRef.current = true;
      setSharing(true);
      setError(null);
      try {
        await api.grantPermission(selectedNote.id, { user_id: userId, permission: level });
        await loadPermissions(selectedNote.id);
        setNotice("Access updated.");
        return true;
      } catch (caught) {
        setError(toApiError(caught));
        return false;
      } finally {
        setSharing(false);
        busyRef.current = false;
      }
    },
    [api, selectedNote, loadPermissions],
  );

  const revokePermission = useCallback(
    async (userId: string): Promise<boolean> => {
      if (!selectedNote || busyRef.current) return false;
      busyRef.current = true;
      setSharing(true);
      setError(null);
      try {
        await api.revokePermission(selectedNote.id, userId);
        await loadPermissions(selectedNote.id);
        setNotice("Access revoked.");
        return true;
      } catch (caught) {
        setError(toApiError(caught));
        return false;
      } finally {
        setSharing(false);
        busyRef.current = false;
      }
    },
    [api, selectedNote, loadPermissions],
  );

  const grantTeamPermission = useCallback(
    async (teamId: string, level: PermissionLevel): Promise<boolean> => {
      if (!selectedNote || busyRef.current) return false;
      busyRef.current = true;
      setSharing(true);
      setError(null);
      try {
        await api.grantTeamPermission(selectedNote.id, { team_id: teamId, permission: level });
        await loadTeamPermissions(selectedNote.id);
        setNotice("Team access updated.");
        return true;
      } catch (caught) {
        setError(toApiError(caught));
        return false;
      } finally {
        setSharing(false);
        busyRef.current = false;
      }
    },
    [api, selectedNote, loadTeamPermissions],
  );

  const revokeTeamPermission = useCallback(
    async (teamId: string): Promise<boolean> => {
      if (!selectedNote || busyRef.current) return false;
      busyRef.current = true;
      setSharing(true);
      setError(null);
      try {
        await api.revokeTeamPermission(selectedNote.id, teamId);
        await loadTeamPermissions(selectedNote.id);
        setNotice("Team access revoked.");
        return true;
      } catch (caught) {
        setError(toApiError(caught));
        return false;
      } finally {
        setSharing(false);
        busyRef.current = false;
      }
    },
    [api, selectedNote, loadTeamPermissions],
  );

  const dismissError = useCallback(() => setError(null), []);

  const noteDetail = useCallback((noteId: string) => noteCache[noteId], [noteCache]);

  // Track ids we have already fetched (or are fetching) so a card can warm its
  // preview once without triggering a request on every render.
  const requestedDetailRef = useRef<Set<string>>(new Set());
  const requestNoteDetail = useCallback(
    (noteId: string) => {
      if (requestedDetailRef.current.has(noteId)) return;
      requestedDetailRef.current.add(noteId);
      void api
        .getNote(noteId)
        .then((note) => setNoteCache((prev) => ({ ...prev, [note.id]: note })))
        .catch(() => {
          // Allow a later retry if this fetch failed.
          requestedDetailRef.current.delete(noteId);
        });
    },
    [api],
  );

  // Auto-dismiss transient notices.
  useEffect(() => {
    if (!notice) return;
    const timer = window.setTimeout(() => setNotice(null), 4000);
    return () => window.clearTimeout(timer);
  }, [notice]);

  return {
    authMethods,
    loadingAuth,
    authenticatedViaSession,
    logout,
    loginUrl,
    demoEnabled,
    demoHeader,
    identities,
    currentUser,
    view,
    selectedFolderId,
    searchQuery,
    sort,
    folders,
    notes,
    notesTotal,
    loadingMoreNotes,
    hasMoreNotes,
    loadMoreNotes,
    selectedNoteId,
    selectedNote,
    draft,
    isDirty,
    noteDetail,
    requestNoteDetail,
    boardNotes,
    boardNotesTotal,
    boardNotesLoading,
    boardNotesComplete,
    boardNotesLoaded,
    boardNotesError,
    loadBoardNotes,
    permissions,
    shareCandidates,
    teamPermissions,
    shareableTeams,
    loadingIdentities,
    loadingNotes,
    loadingNote,
    loadingFolders,
    saving,
    deleting,
    sharing,
    error,
    conflict,
    notice,
    selectIdentity,
    refresh,
    setView,
    selectFolder,
    setSearchQuery,
    setSort,
    selectNote,
    clearSelection,
    updateDraft,
    adoptCanonicalContent,
    createNote,
    saveNote,
    deleteNote,
    reloadSelectedNote,
    toggleStar,
    moveNote,
    createFolder,
    renameFolder,
    deleteFolder,
    grantPermission,
    revokePermission,
    grantTeamPermission,
    revokeTeamPermission,
    dismissError,
  };
}
