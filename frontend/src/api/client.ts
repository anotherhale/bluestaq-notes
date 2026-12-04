/**
 * The API client: the ONLY module in the frontend that performs HTTP.
 *
 * Responsibilities:
 *  - centralize the base URL and request headers;
 *  - expose one typed method per backend endpoint the UI uses;
 *  - convert every non-2xx response into an {@link ApiError};
 *  - attach the development demo identity header when an identity is selected.
 *
 * It contains NO React imports and NO authorization rules: it is a thin,
 * faithful adapter over the backend contract. All domain decisions belong to
 * the backend.
 */

import { ApiError, type ValidationDetail } from "./errors";
import type {
  AgentList,
  ApprovalDecisionInput,
  ApprovalRequest,
  ApprovalRequestList,
  ApprovalRequestOpenInput,
  ApprovalStatus,
  AskAnswer,
  AskInput,
  AskStatus,
  AuditEventList,
  AuditExportFile,
  AuditQuery,
  AuthMethods,
  CacIdentityLinkInput,
  CurrentUser,
  DemoIdentityList,
  ExternalIdentity,
  ExternalIdentityLinkInput,
  ExternalIdentityList,
  Folder,
  FolderInput,
  FolderList,
  MemberInviteInput,
  MemberManagerChangeInput,
  MemberRoleChangeInput,
  Membership,
  MembershipList,
  Note,
  NoteContext,
  NoteCreateInput,
  NoteList,
  NoteListQuery,
  NoteJudgment,
  NoteJudgmentQuestion,
  NoteMoveInput,
  NoteUpdateInput,
  OrganizationList,
  OrgUnit,
  OrgUnitCreateInput,
  OrgUnitList,
  OrgUnitMoveInput,
  OrgUnitRenameInput,
  Permission,
  PermissionGrantInput,
  PermissionList,
  Team,
  TeamCreateInput,
  TeamList,
  TeamMemberAddInput,
  TeamMembership,
  TeamMembershipList,
  TeamPermission,
  TeamPermissionGrantInput,
  TeamPermissionList,
  TeamRenameInput,
  UnlinkExternalIdentityResult,
  UserList,
  UserListQuery,
} from "./types";

/**
 * The interface the workspace hook depends on. The real implementation talks
 * HTTP; tests substitute a FakeApiClient with the same shape.
 */
export interface NotesApi {
  /** Which login mechanisms this deployment offers (unauthenticated). */
  getAuthMethods(): Promise<AuthMethods>;
  /**
   * Absolute URL for a full-page login navigation. CAC and OIDC both need a
   * top-level navigation: the browser's certificate/PIN UI and the IdP redirect
   * do not work from a fetch.
   */
  loginUrl(provider: "cac" | "oidc"): string;
  /** End the browser session and clear the local identity. */
  logout(): Promise<void>;
  /** Whether demo identity selection is available, and the header to use. */
  getDemoIdentities(): Promise<DemoIdentityList>;
  /** Resolve the currently selected identity, or null if none is selected. */
  getCurrentUser(): Promise<CurrentUser | null>;
  /** Select a demo identity (by user id) for subsequent requests. */
  selectIdentity(userId: string | null): void;
  /** The currently selected demo identity id, if any. */
  selectedIdentity(): string | null;
  listUsers(query?: UserListQuery): Promise<UserList>;
  listNotes(query?: NoteListQuery): Promise<NoteList>;
  createNote(input: NoteCreateInput): Promise<Note>;
  getNote(noteId: string): Promise<Note>;
  /**
   * Projects, teams, labels and typed related notes for a note the caller can
   * read. Unreadable related notes are silently absent; a related note is opened
   * through {@link getNote}, which re-checks authorization.
   */
  getNoteContext(noteId: string): Promise<NoteContext>;
  /**
   * Ask the configured judgment provider one closed question about a note the
   * caller can read. The answer is advisory: it grants nothing and writes
   * nothing. An unreadable note is a 404, exactly as `getNote` would be.
   */
  reviewNote(noteId: string, question?: NoteJudgmentQuestion): Promise<NoteJudgment>;
  updateNote(noteId: string, input: NoteUpdateInput): Promise<Note>;
  deleteNote(noteId: string): Promise<void>;
  moveNote(noteId: string, input: NoteMoveInput): Promise<Note>;
  starNote(noteId: string): Promise<Note>;
  unstarNote(noteId: string): Promise<Note>;
  listFolders(): Promise<FolderList>;
  createFolder(input: FolderInput): Promise<Folder>;
  renameFolder(folderId: string, input: FolderInput): Promise<Folder>;
  deleteFolder(folderId: string): Promise<void>;
  listPermissions(noteId: string): Promise<PermissionList>;
  grantPermission(noteId: string, input: PermissionGrantInput): Promise<Permission>;
  revokePermission(noteId: string, userId: string): Promise<void>;
  listOrganizations(): Promise<OrganizationList>;
  listTeamPermissions(noteId: string): Promise<TeamPermissionList>;
  grantTeamPermission(noteId: string, input: TeamPermissionGrantInput): Promise<TeamPermission>;
  revokeTeamPermission(noteId: string, teamId: string): Promise<void>;

  // -- Ask Bluestaq -------------------------------------------------------
  /**
   * Whether Ask is available here, what would judge it, and the suggested
   * opening question. Returns `null` when the backend does not serve Ask at all
   * (a 404), so an older backend hides the entry point instead of erroring.
   */
  getAskStatus(): Promise<AskStatus | null>;
  /**
   * Answer one question from the notes the caller can read.
   *
   * The answer's citations carry a `note_id`, not a privileged read path: open
   * it with {@link getNote} so the server re-checks authorization at that moment.
   */
  askQuestion(input: AskInput): Promise<AskAnswer>;

  // -- Organization administration ----------------------------------------
  // Reads are scoped to organizations the caller belongs to; writes are
  // rejected server-side unless the caller holds the required capability.
  /** Organizations the caller belongs to, each with the caller's own role. */
  listMyOrganizations(): Promise<OrganizationList>;
  /** Units (divisions/departments/...) of one organization. */
  listOrgUnits(organizationId: string): Promise<OrgUnitList>;
  /** Teams of one organization. */
  listTeams(organizationId: string): Promise<TeamList>;
  /** Create a unit. `manage_units`. */
  createOrgUnit(organizationId: string, input: OrgUnitCreateInput): Promise<OrgUnit>;
  /** Re-parent a unit (null promotes to root). `manage_units`. */
  moveOrgUnit(organizationId: string, unitId: string, input: OrgUnitMoveInput): Promise<OrgUnit>;
  /** Rename a unit; its slug is unchanged. `manage_units`. */
  renameOrgUnit(
    organizationId: string,
    unitId: string,
    input: OrgUnitRenameInput,
  ): Promise<OrgUnit>;
  /** Create a team inside a unit. `manage_teams`. */
  createTeam(organizationId: string, input: TeamCreateInput): Promise<Team>;
  /** Rename a team; its slug is unchanged. `manage_teams`. */
  renameTeam(organizationId: string, teamId: string, input: TeamRenameInput): Promise<Team>;
  /**
   * The active members of one team. Requires `view_organization` (every member
   * holds it). Removed memberships are excluded: removal is a soft delete.
   */
  listTeamMembers(organizationId: string, teamId: string): Promise<TeamMembershipList>;
  /**
   * Add an existing *active* organization member to a team. `manage_teams`.
   * A person who is not an active organization member is refused (422), and an
   * existing active team membership is refused rather than duplicated.
   */
  addTeamMember(
    organizationId: string,
    teamId: string,
    input: TeamMemberAddInput,
  ): Promise<TeamMembership>;
  /** Remove a person from a team (soft revoke). `manage_teams`. */
  removeTeamMember(organizationId: string, teamId: string, userId: string): Promise<void>;
  /**
   * The external IdP logins linked to one member. `manage_memberships`.
   *
   * A link is login authority, so this is administrative, not self-service: an
   * administrator reads it to see which idP subject can become that user.
   */
  listMemberIdentities(organizationId: string, userId: string): Promise<ExternalIdentityList>;
  /**
   * Link an IdP `(provider, subject)` to a member, enabling OIDC login for that
   * account. `manage_memberships`, and the target must not outrank the caller
   * (403). Re-linking the same pair is idempotent; a subject already linked to a
   * *different* account is refused (422).
   */
  linkMemberIdentity(
    organizationId: string,
    userId: string,
    input: ExternalIdentityLinkInput,
  ): Promise<ExternalIdentity>;
  /**
   * Associate a CAC with an existing member, enabling CAC login for that
   * account. `manage_memberships`, and the target must not outrank the caller.
   * The EDIPI is hashed server-side and never returned. 404 when CAC is off.
   */
  linkMemberCacIdentity(
    organizationId: string,
    userId: string,
    input: CacIdentityLinkInput,
  ): Promise<ExternalIdentity>;
  /**
   * Unlink an identity, revoking the sessions established through it.
   * `manage_memberships`. Returns how many live sessions were terminated.
   */
  unlinkMemberIdentity(
    organizationId: string,
    userId: string,
    identityId: string,
  ): Promise<UnlinkExternalIdentityResult>;
  /** Members of one organization (with role and lifecycle status). */
  listMembers(organizationId: string): Promise<MembershipList>;

  /**
   * Add an existing user to the organization. Needs `manage_memberships`, and
   * the caller may not grant a role above their own (403). An unknown user, a
   * user who is already a member, or a manager who is not a member is a 422.
   */
  inviteMember(organizationId: string, input: MemberInviteInput): Promise<Membership>;
  /** Change a member's organization role. Requires `manage_roles`. */
  changeMemberRole(
    organizationId: string,
    membershipId: string,
    input: MemberRoleChangeInput,
  ): Promise<Membership>;
  /** Suspend a member (reversible pause, removes authority). `manage_memberships`. */
  suspendMember(organizationId: string, membershipId: string): Promise<Membership>;
  /** Reactivate a suspended member. `manage_memberships`. */
  reactivateMember(organizationId: string, membershipId: string): Promise<Membership>;
  /** Deprovision a member (terminal offboarding). `manage_memberships`. */
  deprovisionMember(organizationId: string, membershipId: string): Promise<Membership>;
  /** Set or clear a member's reporting line. `manage_memberships`. */
  setMemberManager(
    organizationId: string,
    membershipId: string,
    input: MemberManagerChangeInput,
  ): Promise<Membership>;
  /**
   * One page of the organization's administrative audit trail. Requires
   * `view_audit` (a member without it gets 403; a non-member gets 404). Filters
   * and paging are server-side, and `meta.total` counts the *filtered set*, not
   * the page.
   */
  listAuditEvents(organizationId: string, query?: AuditQuery): Promise<AuditEventList>;
  /**
   * Export the filtered audit trail as an RFC 4180 CSV download. Requires
   * `export_audit`, which the server does **not** imply from `view_audit` — an
   * auditor who may read the trail on screen is refused here (403), and a
   * non-member gets 404. The file is capped server-side; `truncated` on the
   * result tells the caller they hold the newest slice, not the whole trail.
   */
  exportAuditEvents(organizationId: string, query?: AuditQuery): Promise<AuditExportFile>;

  // -- agents & approvals (owner-scoped: the caller owns every agent here) --

  /** The agents the caller owns, oldest first. `meta.total` is the exact count. */
  listAgents(): Promise<AgentList>;
  /**
   * One of the caller's agents' approval requests, one status at a time
   * (pending by default). `meta.total` counts the whole status set, not the page.
   */
  listApprovalRequests(agentId: string, status?: ApprovalStatus): Promise<ApprovalRequestList>;
  /**
   * Half-signed two-person requests awaiting the caller's *second* signature,
   * across every owner the caller shares a co-signing tenant with.
   *
   * This is the co-signature inbox: the server has always let a tenant approver
   * supply the second signature, but nothing let them find the request. A caller
   * with no co-signing authority gets an empty page (not an error), so the UI can
   * render "nothing to sign" without special-casing authorization.
   */
  listCoSignableApprovals(limit?: number, offset?: number): Promise<ApprovalRequestList>;
  /** Open a human approval request for one sensitive action the agent will take. */
  openApprovalRequest(
    agentId: string,
    input: ApprovalRequestOpenInput,
  ): Promise<ApprovalRequest>;
  /** Approve or deny a pending request (human only). */
  decideApprovalRequest(
    approvalId: string,
    input: ApprovalDecisionInput,
  ): Promise<ApprovalRequest>;
  /** Withdraw an approval that was granted but not yet spent. */
  revokeApprovalRequest(approvalId: string, reason?: string): Promise<ApprovalRequest>;
}

/** The default backend origin when VITE_API_BASE_URL is not set. */
const DEFAULT_BASE_URL = "http://127.0.0.1:8000";

function resolveBaseUrl(): string {
  const configured = import.meta.env.VITE_API_BASE_URL;
  // An explicitly-provided value always wins. The empty string means "same
  // origin": requests go to /api/v1/... on the page's own origin. That is how
  // the Docker image serves the SPA behind a reverse proxy that forwards /api
  // to the backend, so no hostname is baked into the build and no CORS is
  // needed. When the variable is unset, fall back to the local dev default.
  if (configured !== undefined) {
    return configured.trim().replace(/\/+$/, "");
  }
  return DEFAULT_BASE_URL;
}

/** Parse the backend error envelope into an ApiError. */
async function toApiError(response: Response): Promise<ApiError> {
  const status = response.status;
  let code: string | null = null;
  let message = response.statusText || `Request failed with status ${status}`;
  let requestId: string | null = response.headers.get("X-Request-ID");
  let details: ValidationDetail[] = [];

  try {
    const body: unknown = await response.json();
    if (body && typeof body === "object") {
      const record = body as Record<string, unknown>;
      if (typeof record.request_id === "string") {
        requestId = record.request_id;
      }
      const error = record.error;
      if (error && typeof error === "object") {
        const errorRecord = error as Record<string, unknown>;
        if (typeof errorRecord.code === "string") code = errorRecord.code;
        if (typeof errorRecord.message === "string") message = errorRecord.message;
        if (Array.isArray(errorRecord.details)) {
          details = errorRecord.details.flatMap((detail) => {
            if (!detail || typeof detail !== "object") return [];
            const d = detail as Record<string, unknown>;
            const loc = Array.isArray(d.loc) ? d.loc.map((part) => String(part)) : [];
            return [
              {
                loc,
                msg: typeof d.msg === "string" ? d.msg : "",
                type: typeof d.type === "string" ? d.type : "",
              },
            ];
          });
        }
      }
    }
  } catch {
    // Non-JSON body: keep the status-derived defaults.
  }

  return new ApiError({ message, status, code, requestId, details });
}

export class HttpNotesApi implements NotesApi {
  private readonly baseUrl: string;
  private demoUserId: string | null;
  /**
   * True once a request proved an ambient browser session (OIDC or CAC).
   *
   * The client does not know *how* the session was created -- that is the
   * backend's business -- only that the cookie works. Until it is proven, an
   * authenticated call fails fast instead of firing a request the server would
   * reject with 401.
   */
  private sessionActive: boolean;

  constructor(baseUrl: string = resolveBaseUrl()) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    this.demoUserId = null;
    this.sessionActive = false;
  }

  selectIdentity(userId: string | null): void {
    this.demoUserId = userId;
    if (userId !== null) {
      // A demo identity is a header credential; it does not need the cookie.
      this.sessionActive = false;
    }
  }

  selectedIdentity(): string | null {
    return this.demoUserId;
  }

  private headers(): Record<string, string> {
    const headers: Record<string, string> = { Accept: "application/json" };
    if (this.demoUserId) {
      headers["X-Demo-User-ID"] = this.demoUserId;
    }
    return headers;
  }

  private async request<T>(
    method: string,
    path: string,
    options: { body?: unknown; requireAuth?: boolean } = {},
  ): Promise<T> {
    const response = await this.rawRequest(method, path, options);
    if (response.status === 204) {
      return undefined as T;
    }
    return (await response.json()) as T;
  }

  /**
   * Perform an authenticated request and return the raw {@link Response} after
   * the shared error handling, without assuming a JSON body. Used by endpoints
   * that return a file (CSV export); every other call goes through
   * {@link request}, which parses JSON.
   */
  private async rawRequest(
    method: string,
    path: string,
    options: { body?: unknown; requireAuth?: boolean } = {},
  ): Promise<Response> {
    const requireAuth = options.requireAuth ?? true;
    if (requireAuth && !this.demoUserId && !this.sessionActive) {
      // No identity and no proven session: this is an authentication failure,
      // not a network one. Represent it consistently so the UI can prompt for a
      // login.
      throw new ApiError({
        message: "Not authenticated",
        status: 401,
        code: "unauthenticated",
      });
    }

    const headers = this.headers();
    let body: string | undefined;
    if (options.body !== undefined) {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(options.body);
    }

    let response: Response;
    try {
      response = await fetch(`${this.baseUrl}${path}`, {
        method,
        headers,
        // The session cookie is HttpOnly and same-origin by default; including
        // credentials also makes a cross-origin dev API work when CORS allows it.
        credentials: "include",
        ...(body !== undefined ? { body } : {}),
      });
    } catch (cause) {
      throw new ApiError({
        message:
          cause instanceof Error
            ? `Could not reach the backend: ${cause.message}`
            : "Could not reach the backend",
        status: 0,
      });
    }

    if (!response.ok) {
      throw await toApiError(response);
    }
    return response;
  }

  async getAuthMethods(): Promise<AuthMethods> {
    try {
      return await this.request<AuthMethods>("GET", "/api/v1/auth/methods", {
        requireAuth: false,
      });
    } catch (error) {
      // An older backend has no discovery route. Treat that as "no browser
      // login" rather than failing the whole bootstrap; the demo selector is
      // discovered separately and still works.
      if (error instanceof ApiError && error.isNotFound) {
        return { cac_enabled: false, oidc_login_enabled: false, demo_enabled: false };
      }
      throw error;
    }
  }

  loginUrl(provider: "cac" | "oidc"): string {
    const path = provider === "cac" ? "/api/v1/auth/cac/login" : "/api/v1/auth/login";
    return `${this.baseUrl}${path}`;
  }

  async logout(): Promise<void> {
    try {
      await this.request<void>("POST", "/api/v1/auth/logout", { requireAuth: false });
    } finally {
      // Even if the network call failed, the local identity must not survive a
      // user's explicit logout.
      this.demoUserId = null;
      this.sessionActive = false;
    }
  }

  async getDemoIdentities(): Promise<DemoIdentityList> {
    try {
      return await this.request<DemoIdentityList>("GET", "/api/v1/demo/identities", {
        requireAuth: false,
      });
    } catch (error) {
      // A 404 means demo mode is disabled (or production); surface that as an
      // explicit "disabled" result rather than an error.
      if (error instanceof ApiError && error.isNotFound) {
        return { enabled: false, header: "X-Demo-User-ID", items: [], meta: emptyMeta() };
      }
      throw error;
    }
  }

  async getCurrentUser(): Promise<CurrentUser | null> {
    if (this.demoUserId) {
      return this.request<CurrentUser>("GET", "/api/v1/me");
    }
    try {
      // No demo identity: probe for an ambient OIDC/CAC session. A 401 is the
      // normal "not signed in" answer, not an error.
      const user = await this.request<CurrentUser>("GET", "/api/v1/me", {
        requireAuth: false,
      });
      this.sessionActive = true;
      return user;
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        this.sessionActive = false;
        return null;
      }
      throw error;
    }
  }

  listUsers(query: UserListQuery = {}): Promise<UserList> {
    const params = new URLSearchParams();
    if (query.limit !== undefined) params.set("limit", String(query.limit));
    if (query.offset !== undefined) params.set("offset", String(query.offset));
    const suffix = params.toString() ? `?${params.toString()}` : "";
    return this.request<UserList>("GET", `/api/v1/users${suffix}`);
  }

  listNotes(query: NoteListQuery = {}): Promise<NoteList> {
    const params = new URLSearchParams();
    if (query.q) params.set("q", query.q);
    if (query.view) params.set("view", query.view);
    if (query.folder_id) params.set("folder_id", query.folder_id);
    if (query.starred) params.set("starred", "true");
    if (query.sort) params.set("sort", query.sort);
    if (query.limit !== undefined) params.set("limit", String(query.limit));
    if (query.offset !== undefined) params.set("offset", String(query.offset));
    const suffix = params.toString();
    return this.request<NoteList>("GET", `/api/v1/notes${suffix ? `?${suffix}` : ""}`);
  }

  createNote(input: NoteCreateInput): Promise<Note> {
    return this.request<Note>("POST", "/api/v1/notes", { body: input });
  }

  getNote(noteId: string): Promise<Note> {
    return this.request<Note>("GET", `/api/v1/notes/${encodeURIComponent(noteId)}`);
  }

  getNoteContext(noteId: string): Promise<NoteContext> {
    return this.request<NoteContext>(
      "GET",
      `/api/v1/notes/${encodeURIComponent(noteId)}/context`,
    );
  }

  reviewNote(noteId: string, question?: NoteJudgmentQuestion): Promise<NoteJudgment> {
    const query = question ? `?question=${encodeURIComponent(question)}` : "";
    return this.request<NoteJudgment>(
      "POST",
      `/api/v1/decisioning/notes/${encodeURIComponent(noteId)}/review${query}`,
    );
  }

  updateNote(noteId: string, input: NoteUpdateInput): Promise<Note> {
    return this.request<Note>("PUT", `/api/v1/notes/${encodeURIComponent(noteId)}`, {
      body: input,
    });
  }

  deleteNote(noteId: string): Promise<void> {
    return this.request<void>("DELETE", `/api/v1/notes/${encodeURIComponent(noteId)}`);
  }

  moveNote(noteId: string, input: NoteMoveInput): Promise<Note> {
    return this.request<Note>("PATCH", `/api/v1/notes/${encodeURIComponent(noteId)}/folder`, {
      body: input,
    });
  }

  starNote(noteId: string): Promise<Note> {
    return this.request<Note>("PUT", `/api/v1/notes/${encodeURIComponent(noteId)}/star`);
  }

  unstarNote(noteId: string): Promise<Note> {
    return this.request<Note>("DELETE", `/api/v1/notes/${encodeURIComponent(noteId)}/star`);
  }

  listFolders(): Promise<FolderList> {
    return this.request<FolderList>("GET", "/api/v1/folders");
  }

  createFolder(input: FolderInput): Promise<Folder> {
    return this.request<Folder>("POST", "/api/v1/folders", { body: input });
  }

  renameFolder(folderId: string, input: FolderInput): Promise<Folder> {
    return this.request<Folder>("PATCH", `/api/v1/folders/${encodeURIComponent(folderId)}`, {
      body: input,
    });
  }

  deleteFolder(folderId: string): Promise<void> {
    return this.request<void>("DELETE", `/api/v1/folders/${encodeURIComponent(folderId)}`);
  }

  listPermissions(noteId: string): Promise<PermissionList> {
    return this.request<PermissionList>(
      "GET",
      `/api/v1/notes/${encodeURIComponent(noteId)}/permissions`,
    );
  }

  grantPermission(noteId: string, input: PermissionGrantInput): Promise<Permission> {
    return this.request<Permission>(
      "POST",
      `/api/v1/notes/${encodeURIComponent(noteId)}/permissions`,
      { body: input },
    );
  }

  revokePermission(noteId: string, userId: string): Promise<void> {
    return this.request<void>(
      "DELETE",
      `/api/v1/notes/${encodeURIComponent(noteId)}/permissions/${encodeURIComponent(userId)}`,
    );
  }

  listOrganizations(): Promise<OrganizationList> {
    return this.request<OrganizationList>("GET", "/api/v1/organizations");
  }

  listTeamPermissions(noteId: string): Promise<TeamPermissionList> {
    return this.request<TeamPermissionList>(
      "GET",
      `/api/v1/notes/${encodeURIComponent(noteId)}/permissions/teams`,
    );
  }

  grantTeamPermission(noteId: string, input: TeamPermissionGrantInput): Promise<TeamPermission> {
    return this.request<TeamPermission>(
      "POST",
      `/api/v1/notes/${encodeURIComponent(noteId)}/permissions/teams`,
      { body: input },
    );
  }

  revokeTeamPermission(noteId: string, teamId: string): Promise<void> {
    return this.request<void>(
      "DELETE",
      `/api/v1/notes/${encodeURIComponent(noteId)}/permissions/teams/${encodeURIComponent(teamId)}`,
    );
  }

  // -- Ask Bluestaq -------------------------------------------------------

  async getAskStatus(): Promise<AskStatus | null> {
    try {
      return await this.request<AskStatus>("GET", "/api/v1/ask/status");
    } catch (error) {
      // A 404 means this backend does not serve Ask (older build, or the
      // feature switched off). That is not an error the user should see: the
      // entry point simply does not exist.
      if (error instanceof ApiError && error.isNotFound) {
        return null;
      }
      throw error;
    }
  }

  askQuestion(input: AskInput): Promise<AskAnswer> {
    return this.request<AskAnswer>("POST", "/api/v1/ask", { body: input });
  }

  // -- Organization administration ----------------------------------------

  listMyOrganizations(): Promise<OrganizationList> {
    return this.request<OrganizationList>("GET", "/api/v1/organizations");
  }

  listOrgUnits(organizationId: string): Promise<OrgUnitList> {
    return this.request<OrgUnitList>(
      "GET",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/units`,
    );
  }

  listTeams(organizationId: string): Promise<TeamList> {
    return this.request<TeamList>(
      "GET",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/teams`,
    );
  }

  createOrgUnit(organizationId: string, input: OrgUnitCreateInput): Promise<OrgUnit> {
    return this.request<OrgUnit>(
      "POST",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/units`,
      { body: input },
    );
  }

  moveOrgUnit(organizationId: string, unitId: string, input: OrgUnitMoveInput): Promise<OrgUnit> {
    return this.request<OrgUnit>(
      "PATCH",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/units/${encodeURIComponent(unitId)}/parent`,
      { body: input },
    );
  }

  renameOrgUnit(
    organizationId: string,
    unitId: string,
    input: OrgUnitRenameInput,
  ): Promise<OrgUnit> {
    return this.request<OrgUnit>(
      "PATCH",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/units/${encodeURIComponent(unitId)}`,
      { body: input },
    );
  }

  renameTeam(organizationId: string, teamId: string, input: TeamRenameInput): Promise<Team> {
    return this.request<Team>(
      "PATCH",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/teams/${encodeURIComponent(teamId)}`,
      { body: input },
    );
  }

  createTeam(organizationId: string, input: TeamCreateInput): Promise<Team> {
    return this.request<Team>(
      "POST",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/teams`,
      { body: input },
    );
  }

  listTeamMembers(organizationId: string, teamId: string): Promise<TeamMembershipList> {
    return this.request<TeamMembershipList>(
      "GET",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/teams/${encodeURIComponent(
        teamId,
      )}/members`,
    );
  }

  addTeamMember(
    organizationId: string,
    teamId: string,
    input: TeamMemberAddInput,
  ): Promise<TeamMembership> {
    return this.request<TeamMembership>(
      "POST",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/teams/${encodeURIComponent(
        teamId,
      )}/members`,
      { body: input },
    );
  }

  removeTeamMember(organizationId: string, teamId: string, userId: string): Promise<void> {
    return this.request<void>(
      "DELETE",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/teams/${encodeURIComponent(
        teamId,
      )}/members/${encodeURIComponent(userId)}`,
    );
  }

  listMemberIdentities(organizationId: string, userId: string): Promise<ExternalIdentityList> {
    return this.request<ExternalIdentityList>(
      "GET",
      `/api/v1/organizations/${encodeURIComponent(
        organizationId,
      )}/members/${encodeURIComponent(userId)}/identities`,
    );
  }

  linkMemberIdentity(
    organizationId: string,
    userId: string,
    input: ExternalIdentityLinkInput,
  ): Promise<ExternalIdentity> {
    return this.request<ExternalIdentity>(
      "POST",
      `/api/v1/organizations/${encodeURIComponent(
        organizationId,
      )}/members/${encodeURIComponent(userId)}/identities`,
      { body: input },
    );
  }

  linkMemberCacIdentity(
    organizationId: string,
    userId: string,
    input: CacIdentityLinkInput,
  ): Promise<ExternalIdentity> {
    return this.request<ExternalIdentity>(
      "POST",
      `/api/v1/organizations/${encodeURIComponent(
        organizationId,
      )}/members/${encodeURIComponent(userId)}/cac-identity`,
      { body: input },
    );
  }

  unlinkMemberIdentity(
    organizationId: string,
    userId: string,
    identityId: string,
  ): Promise<UnlinkExternalIdentityResult> {
    return this.request<UnlinkExternalIdentityResult>(
      "DELETE",
      `/api/v1/organizations/${encodeURIComponent(
        organizationId,
      )}/members/${encodeURIComponent(userId)}/identities/${encodeURIComponent(identityId)}`,
    );
  }

  listMembers(organizationId: string): Promise<MembershipList> {
    return this.request<MembershipList>(
      "GET",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/members`,
    );
  }

  inviteMember(organizationId: string, input: MemberInviteInput): Promise<Membership> {
    return this.request<Membership>(
      "POST",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/members`,
      { body: input },
    );
  }

  changeMemberRole(
    organizationId: string,
    membershipId: string,
    input: MemberRoleChangeInput,
  ): Promise<Membership> {
    return this.request<Membership>(
      "PATCH",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/members/${encodeURIComponent(membershipId)}/role`,
      { body: input },
    );
  }

  suspendMember(organizationId: string, membershipId: string): Promise<Membership> {
    return this.request<Membership>(
      "POST",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/members/${encodeURIComponent(membershipId)}/suspend`,
    );
  }

  reactivateMember(organizationId: string, membershipId: string): Promise<Membership> {
    return this.request<Membership>(
      "POST",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/members/${encodeURIComponent(membershipId)}/reactivate`,
    );
  }

  deprovisionMember(organizationId: string, membershipId: string): Promise<Membership> {
    return this.request<Membership>(
      "POST",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/members/${encodeURIComponent(membershipId)}/deprovision`,
    );
  }

  setMemberManager(
    organizationId: string,
    membershipId: string,
    input: MemberManagerChangeInput,
  ): Promise<Membership> {
    return this.request<Membership>(
      "PATCH",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/members/${encodeURIComponent(membershipId)}/manager`,
      { body: input },
    );
  }

  listAuditEvents(organizationId: string, query: AuditQuery = {}): Promise<AuditEventList> {
    const search = auditQueryString(query);
    return this.request<AuditEventList>(
      "GET",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/audit-events${
        search ? `?${search}` : ""
      }`,
    );
  }

  async exportAuditEvents(
    organizationId: string,
    query: AuditQuery = {},
  ): Promise<AuditExportFile> {
    // Paging is meaningless for an export (the server caps the whole result), so
    // it is not sent — only the filter dimensions the viewer also exposes.
    const search = auditQueryString(query, false);
    const response = await this.rawRequest(
      "GET",
      `/api/v1/organizations/${encodeURIComponent(organizationId)}/audit-events/export${
        search ? `?${search}` : ""
      }`,
    );
    const blob = await response.blob();
    // The export responses are generated by the server; when a header is absent
    // (an older backend, or a proxy that strips it) fall back to a conservative
    // reading rather than claiming a complete file we cannot prove is complete.
    const rowsHeader = response.headers.get("X-Audit-Export-Rows");
    const rowCount = rowsHeader !== null && /^\d+$/.test(rowsHeader) ? Number(rowsHeader) : 0;
    const truncated = response.headers.get("X-Audit-Export-Truncated") === "true";
    return { blob, rowCount, truncated, filename: filenameFromDisposition(response) };
  }

  listAgents(): Promise<AgentList> {
    return this.request<AgentList>("GET", "/api/v1/agents");
  }

  listApprovalRequests(
    agentId: string,
    status: ApprovalStatus = "pending",
  ): Promise<ApprovalRequestList> {
    // Status is pushed to the server (it is a stored column) so a page of one
    // status is a page of *that* status, and `meta.total` counts the whole set.
    const search = new URLSearchParams({ status });
    return this.request<ApprovalRequestList>(
      "GET",
      `/api/v1/agents/${encodeURIComponent(agentId)}/approvals?${search.toString()}`,
    );
  }

  listCoSignableApprovals(
    limit = 50,
    offset = 0,
  ): Promise<ApprovalRequestList> {
    // The route is a literal path registered before `/approvals/{id}`; the query
    // only carries the window. `meta.total` is the size of the whole set.
    const search = new URLSearchParams({ limit: String(limit), offset: String(offset) });
    return this.request<ApprovalRequestList>(
      "GET",
      `/api/v1/agents/approvals/co-signable?${search.toString()}`,
    );
  }

  openApprovalRequest(
    agentId: string,
    input: ApprovalRequestOpenInput,
  ): Promise<ApprovalRequest> {
    return this.request<ApprovalRequest>(
      "POST",
      `/api/v1/agents/${encodeURIComponent(agentId)}/approvals`,
      { body: input },
    );
  }

  decideApprovalRequest(
    approvalId: string,
    input: ApprovalDecisionInput,
  ): Promise<ApprovalRequest> {
    return this.request<ApprovalRequest>(
      "POST",
      `/api/v1/agents/approvals/${encodeURIComponent(approvalId)}/decision`,
      { body: input },
    );
  }

  revokeApprovalRequest(approvalId: string, reason?: string): Promise<ApprovalRequest> {
    return this.request<ApprovalRequest>(
      "POST",
      `/api/v1/agents/approvals/${encodeURIComponent(approvalId)}/revoke`,
      { body: reason === undefined ? {} : { reason } },
    );
  }
}

function emptyMeta(): { total: number; limit: number; offset: number } {
  return { total: 0, limit: 0, offset: 0 };
}

/**
 * Serialise an {@link AuditQuery} to a query string. Unset fields are omitted
 * entirely (not sent as empty strings), because the endpoint treats "absent" and
 * "empty" differently — an absent filter means "do not filter". Shared by the
 * viewer read and the CSV export so the two cannot drift on which dimensions
 * they honour.
 */
function auditQueryString(query: AuditQuery, includePaging = true): string {
  const params = new URLSearchParams();
  if (query.action) params.set("action", query.action);
  if (query.actor_user_id) params.set("actor_user_id", query.actor_user_id);
  if (query.resource_type) params.set("resource_type", query.resource_type);
  if (query.result) params.set("result", query.result);
  if (query.correlation_id) params.set("correlation_id", query.correlation_id);
  if (query.since) params.set("since", query.since);
  if (query.until) params.set("until", query.until);
  if (includePaging && query.limit !== undefined) params.set("limit", String(query.limit));
  if (includePaging && query.offset !== undefined) params.set("offset", String(query.offset));
  return params.toString();
}

/**
 * Extract the filename from a `Content-Disposition` header, preferring the
 * RFC 5987 `filename*=UTF-8''…` form when present. Returns null when the header
 * is missing or carries no filename, so the caller can choose its own default.
 */
function filenameFromDisposition(response: Response): string | null {
  const header = response.headers.get("Content-Disposition");
  if (!header) return null;
  const extended = /filename\*=UTF-8''([^;]+)/i.exec(header);
  if (extended?.[1]) {
    try {
      return decodeURIComponent(extended[1]);
    } catch {
      // Malformed percent-encoding: fall through to the plain form.
    }
  }
  const plain = /filename="?([^";]+)"?/i.exec(header);
  return plain?.[1] ?? null;
}
