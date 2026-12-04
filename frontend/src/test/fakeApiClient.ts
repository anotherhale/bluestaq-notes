/**
 * A FakeApiClient for component tests.
 *
 * It implements the same {@link NotesApi} interface as the real HTTP client but
 * keeps everything in memory. Crucially, it reproduces the *backend's*
 * authorization rules (ownership, READ/WRITE, revocation, optimistic
 * concurrency, 403-vs-404 semantics) rather than being permissive, so the UI is
 * exercised against realistic success AND failure paths — including the
 * cross-user isolation cases.
 *
 * It is a test double, not a second implementation of the product: it exists so
 * component tests never touch the network. The real backend is exercised
 * separately by the integration suite in src/test/integration.
 */

import { ApiError } from "../api/errors";
import type { NotesApi } from "../api/client";
import type {
  Agent,
  AgentCapability,
  AgentList,
  AgentStatus,
  ApprovalDecisionInput,
  ApprovalRequest,
  ApprovalRequestList,
  ApprovalRequestOpenInput,
  ApprovalStatus,
  AskAnswer,
  AskFinding,
  AskInput,
  AskSource,
  AskStatus,
  AuditAction,
  AuditEvent,
  AuditEventList,
  AuditExportFile,
  AuditQuery,
  AuditResult,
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
  MembershipStatus,
  Note,
  NoteContext,
  NoteCreateInput,
  NoteJudgment,
  NoteJudgmentQuestion,
  NoteList,
  NoteListQuery,
  NoteMoveInput,
  NoteUpdateInput,
  Organization,
  OrganizationList,
  OrganizationRole,
  OrganizationStatus,
  OrgCapability,
  OrgUnit,
  OrgUnitCreateInput,
  OrgUnitList,
  OrgUnitMoveInput,
  OrgUnitRenameInput,
  OrgUnitType,
  Permission,
  PermissionGrantInput,
  PermissionList,
  Team,
  TeamCreateInput,
  TeamList,
  TeamPermission,
  TeamPermissionGrantInput,
  TeamPermissionList,
  TeamMemberAddInput,
  TeamMembership,
  TeamMembershipList,
  TeamRenameInput,
  TeamRole,
  TeamStatus,
  UnitStatus,
  UnlinkExternalIdentityResult,
  UserList,
  UserListQuery,
} from "../api/types";

interface FakeUser {
  id: string;
  email: string;
  display_name: string;
  status: "active" | "suspended" | "disabled";
}

interface FakePermission {
  note_id: string;
  user_id: string;
  permission: "read" | "write";
  granted_by: string;
  created_at: string;
}

interface FakeNote {
  id: string;
  owner_id: string;
  title: string;
  content: string;
  version: number;
  folder_id: string | null;
  /** Bound on the first team share; scopes later grants to one tenant. */
  organization_id?: string | null;
  created_at: string;
  updated_at: string;
}

/** An explicit note-to-team grant, resolved against live membership. */
interface FakeTeamPermission {
  note_id: string;
  team_id: string;
  permission: "read" | "write";
  granted_by: string;
  created_at: string;
}

interface FakeFolder {
  id: string;
  owner_id: string;
  name: string;
  created_at: string;
  updated_at: string;
}

/** A per-user star: (note, user). */
interface FakeStar {
  note_id: string;
  user_id: string;
}

interface FakeOrganization {
  id: string;
  slug: string;
  name: string;
  status: OrganizationStatus;
  version: number;
  created_at: string;
  updated_at: string;
}

interface FakeMembership {
  id: string;
  organization_id: string;
  user_id: string;
  role: OrganizationRole;
  status: MembershipStatus;
  manager_user_id: string | null;
  title: string | null;
  created_at: string;
  updated_at: string;
}

interface FakeUnit {
  id: string;
  organization_id: string;
  name: string;
  slug: string;
  unit_type: OrgUnitType;
  parent_id: string | null;
  status: UnitStatus;
  version: number;
  created_at: string;
  updated_at: string;
}

interface FakeTeam {
  id: string;
  organization_id: string;
  unit_id: string;
  name: string;
  slug: string;
  parent_team_id: string | null;
  status: TeamStatus;
  version: number;
  created_at: string;
  updated_at: string;
}

/** A person's membership in one team. Mirrors `TeamMembershipRow`. */
interface FakeTeamMembership {
  id: string;
  team_id: string;
  user_id: string;
  role: TeamRole;
  status: MembershipStatus;
  created_at: string;
  updated_at: string;
}

/** An IdP login link. `live_sessions` models the sessions unlink revokes. */
interface FakeExternalIdentity {
  id: string;
  user_id: string;
  provider: string;
  subject: string;
  created_at: string;
  live_sessions: number;
}

/** The wire shape: the fake's bookkeeping fields are never exposed. */
function toWireIdentity(identity: FakeExternalIdentity): ExternalIdentity {
  return {
    id: identity.id,
    provider: identity.provider,
    subject: identity.subject,
    created_at: identity.created_at,
  };
}

/** Stable non-EDIPI stand-in for the server's peppered CAC subject hash. */
function fakeCacSubject(edipi: string): string {
  let hash = 0x811c9dc5;
  for (const char of edipi) {
    hash ^= char.charCodeAt(0);
    hash = Math.imul(hash, 0x01000193) >>> 0;
  }
  return `cac:v1:${hash.toString(16).padStart(8, "0")}`;
}

/** A registered service principal, owned by one user. Mirrors `AgentRow`. */
interface FakeAgent {
  id: string;
  owner_user_id: string;
  display_name: string;
  runtime_identity: string;
  capabilities: AgentCapability[];
  status: AgentStatus;
  max_token_ttl_seconds: number;
  version: number;
  created_at: string;
  updated_at: string;
  revoked_at: string | null;
}

/** A human approval for one sensitive agent action. Mirrors `ApprovalRequestRow`. */
interface FakeApproval {
  id: string;
  agent_id: string;
  capability: AgentCapability;
  resource_ref: string;
  status: ApprovalStatus;
  requested_at: string;
  decided_at: string | null;
  decided_by_user_id: string | null;
  reason: string | null;
  expires_at: string | null;
  consumed_at: string | null;
  revoked_at: string | null;
  revoked_by_user_id: string | null;
  revoke_reason: string | null;
  /** How many distinct humans must approve; 1 ordinary, 2 for the policy control. */
  required_approvals: number;
  second_approver_user_id: string | null;
}

/**
 * The role -> capability matrix, copied faithfully from
 * `domain/organization/value_objects.py::ROLE_CAPABILITIES`. The fake computes
 * the caller's capabilities the same way the server does, so a UI test that
 * checks capability-gated controls is exercising the real rule, not a guess.
 */
const ROLE_CAPABILITIES: Record<OrganizationRole, OrgCapability[]> = {
  org_owner: [
    "view_organization",
    "manage_organization",
    "manage_units",
    "manage_teams",
    "manage_memberships",
    "manage_roles",
    "view_audit",
    "export_audit",
    "approve_agent_action",
  ],
  org_admin: [
    "view_organization",
    "manage_organization",
    "manage_units",
    "manage_teams",
    "manage_memberships",
    "manage_roles",
    "view_audit",
    "export_audit",
    "approve_agent_action",
  ],
  org_security_admin: ["view_organization", "view_audit"],
  org_auditor: ["view_organization", "view_audit"],
  org_member: ["view_organization"],
};

export const FAKE_ALICE = "11111111-1111-1111-1111-111111111111";
export const FAKE_BOB = "22222222-2222-2222-2222-222222222222";
export const FAKE_CAROL = "33333333-3333-3333-3333-333333333333";

/**
 * Capabilities that require an explicit human approval, copied from
 * `domain/agent/value_objects.py::SENSITIVE_CAPABILITIES`. The fake refuses an
 * approval request for any other capability, exactly as the server does.
 */
const SENSITIVE_CAPABILITIES: ReadonlySet<AgentCapability> = new Set([
  "share_note",
  "revoke_share",
  "delete_note",
  "org_search",
]);

const ISO = "2026-11-14T12:00:00Z";

/** The opening question the backend suggests, mirrored so tests can assert on it. */
const ASK_SUGGESTED_QUESTION =
  "What are the biggest unresolved issues across our engineering projects?";
const ASK_MAX_QUESTION_LENGTH = 2000;

/** Crude tag strip: enough to make an excerpt out of HTML note content. */
function stripHtml(html: string): string {
  return html
    .replace(/<[^>]+>/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/**
 * The server's `DEFAULT_PAGE_SIZE` for note lists.
 *
 * The fake has to page even when a caller sends no `limit`: a double that
 * returned every note would let a client silently depend on an unbounded list
 * that the real route does not provide.
 */
const DEFAULT_PAGE_SIZE = 20;

let idCounter = 0;
function nextId(prefix: string): string {
  idCounter += 1;
  return `${prefix}-0000-4000-8000-${String(idCounter).padStart(12, "0")}`;
}

function notFound(): ApiError {
  return new ApiError({ message: "note not found", status: 404, code: "not_found" });
}
function forbidden(message: string): ApiError {
  return new ApiError({ message, status: 403, code: "forbidden" });
}
function invalidInput(message: string): ApiError {
  return new ApiError({ message, status: 422, code: "invalid_input" });
}
function unauthenticated(): ApiError {
  return new ApiError({ message: "Not authenticated", status: 401, code: "unauthenticated" });
}

export class FakeApiClient implements NotesApi {
  private users: FakeUser[];
  private notes: FakeNote[] = [];
  private permissions: FakePermission[] = [];
  private teamPermissions: FakeTeamPermission[] = [];
  private folders: FakeFolder[] = [];
  private stars: FakeStar[] = [];
  private organizations: FakeOrganization[] = [];
  private memberships: FakeMembership[] = [];
  private units: FakeUnit[] = [];
  private teams: FakeTeam[] = [];
  private teamMemberships: FakeTeamMembership[] = [];
  private externalIdentities: FakeExternalIdentity[] = [];
  private auditEvents: AuditEvent[] = [];
  private agents: FakeAgent[] = [];
  private approvals: FakeApproval[] = [];
  private selected: string | null = null;
  private sessionUserId: string | null = null;
  private demoEnabled: boolean;
  private cacEnabled: boolean;

  /** Set to true to simulate the backend being unreachable (status 0). */
  public failNetwork = false;

  /** False simulates a backend that serves no Ask endpoint (a 404 on status). */
  public askAvailable = true;
  /** When set, `askQuestion` throws this instead of answering. */
  public failAskWith: ApiError | null = null;
  /**
   * A malformed answer to return once, then clear.
   *
   * The fake computes answers that are internally consistent, which means the
   * view's defences against an inconsistent one can never be exercised through it
   * otherwise. A citation naming a source the answer does not carry is the case
   * that matters: it must not render as a button that goes nowhere.
   */
  public nextAskAnswer: AskAnswer | null = null;
  /**
   * When set, the next generated answer reports this composer provenance.
   *
   * The fake always composes deterministically, so without a knob the view's
   * "a model worded this" and "the model failed, the fixed procedure worded it"
   * disclosures could never be exercised.
   */
  public nextComposer: { composer: string; composition_fallback: boolean } | null = null;
  /** Every accepted `askQuestion` call, for assertions about follow-ups. */
  public askCalls: { question: string; history: string[] }[] = [];
  private askTurns = 0;

  constructor(
    options: {
      demoEnabled?: boolean;
      users?: FakeUser[];
      /** Simulates an ambient OIDC/CAC session with no demo identity. */
      sessionUserId?: string;
      cacEnabled?: boolean;
    } = {},
  ) {
    this.demoEnabled = options.demoEnabled ?? true;
    this.sessionUserId = options.sessionUserId ?? null;
    this.cacEnabled = options.cacEnabled ?? false;
    this.users =
      options.users ??
      [
        { id: FAKE_ALICE, email: "alice@example.com", display_name: "Alice Anderson", status: "active" },
        { id: FAKE_BOB, email: "bob@example.com", display_name: "Bob Baker", status: "active" },
        { id: FAKE_CAROL, email: "carol@example.com", display_name: "Carol Chen", status: "active" },
      ];
  }

  // -- test helpers -----------------------------------------------------

  /**
   * Seed an organization with memberships, a unit and a team, as if it already
   * existed in the backend. Returns the organization so tests can reference it.
   */
  seedOrganization(
    input: {
      name?: string;
      slug?: string;
      status?: OrganizationStatus;
      members?: {
        userId: string;
        role: OrganizationRole;
        status?: MembershipStatus;
        managerUserId?: string | null;
      }[];
    } = {},
  ): FakeOrganization {
    const org: FakeOrganization = {
      id: nextId("org"),
      slug: input.slug ?? "acme",
      name: input.name ?? "Acme Corp",
      status: input.status ?? "active",
      version: 1,
      created_at: ISO,
      updated_at: ISO,
    };
    this.organizations.push(org);
    for (const member of input.members ?? []) {
      this.memberships.push({
        id: nextId("membership"),
        organization_id: org.id,
        user_id: member.userId,
        role: member.role,
        status: member.status ?? "active",
        manager_user_id: member.managerUserId ?? null,
        title: null,
        created_at: ISO,
        updated_at: ISO,
      });
    }
    const unit: FakeUnit = {
      id: nextId("unit"),
      organization_id: org.id,
      name: "Engineering",
      slug: "engineering",
      unit_type: "department",
      parent_id: null,
      status: "active",
      version: 1,
      created_at: ISO,
      updated_at: ISO,
    };
    this.units.push(unit);
    this.teams.push({
      id: nextId("team"),
      organization_id: org.id,
      unit_id: unit.id,
      name: "Platform",
      slug: "platform",
      parent_team_id: null,
      status: "active",
      version: 1,
      created_at: ISO,
      updated_at: ISO,
    });
    return org;
  }

  /**
   * Seed a team membership as if it already existed. Returns the membership so
   * a test can reference its id.
   */
  seedTeamMember(
    teamId: string,
    userId: string,
    role: TeamRole = "team_member",
  ): FakeTeamMembership {
    const membership: FakeTeamMembership = {
      id: nextId("tm"),
      team_id: teamId,
      user_id: userId,
      role,
      status: "active",
      created_at: ISO,
      updated_at: ISO,
    };
    this.teamMemberships.push(membership);
    return membership;
  }

  /**
   * Seed an active team in an organization's first unit and add memberships,
   * so a test can exercise explicit team sharing without the admin console.
   */
  seedTeam(organizationId: string, name: string, members: string[] = []): FakeTeam {
    const unit = this.units.find((candidate) => candidate.organization_id === organizationId);
    if (!unit) throw notFound();
    const team: FakeTeam = {
      id: nextId("team"),
      organization_id: organizationId,
      unit_id: unit.id,
      name,
      slug: name.toLowerCase().replace(/[^a-z0-9]+/g, "-"),
      parent_team_id: null,
      status: "active",
      version: 1,
      created_at: ISO,
      updated_at: ISO,
    };
    this.teams.push(team);
    for (const userId of members) this.seedTeamMember(team.id, userId);
    return team;
  }

  /**
   * Test helper: attach an IdP login to a member as if it were already linked.
   * `liveSessions` models the sessions that unlinking revokes.
   */
  seedExternalIdentity(
    userId: string,
    provider: string,
    subject: string,
    liveSessions = 0,
  ): ExternalIdentity {
    const identity: FakeExternalIdentity = {
      id: nextId("ident"),
      user_id: userId,
      provider,
      subject,
      created_at: ISO,
      live_sessions: liveSessions,
    };
    this.externalIdentities.push(identity);
    return toWireIdentity(identity);
  }

  /**
   * Test helper: the teams seeded for an organization, so a test can reference
   * a team id (e.g. to seed team members) without reaching into internals.
   */
  teamsFor(organizationId: string): Team[] {
    return this.teams.filter((team) => team.organization_id === organizationId);
  }

  /** Seed a note directly, as if it already existed in the backend. */
  seedNote(ownerId: string, title: string, content = "", folderId: string | null = null): FakeNote {
    const note: FakeNote = {
      id: nextId("note"),
      owner_id: ownerId,
      title,
      content,
      version: 1,
      folder_id: folderId,
      created_at: ISO,
      updated_at: ISO,
    };
    this.notes.push(note);
    return note;
  }

  /**
   * Seed an agent owned by `ownerId`, as if it had been registered. Returns the
   * agent so tests can reference its id. The capability set defaults to the
   * sensitive ones so a test can immediately open an approval against it.
   */
  seedAgent(
    ownerId: string,
    input: {
      displayName?: string;
      runtimeIdentity?: string;
      capabilities?: AgentCapability[];
      status?: AgentStatus;
    } = {},
  ): FakeAgent {
    const agent: FakeAgent = {
      id: nextId("agent"),
      owner_user_id: ownerId,
      display_name: input.displayName ?? "Test Agent",
      runtime_identity: input.runtimeIdentity ?? `rt-${idCounter}`,
      capabilities: input.capabilities ?? ["share_note", "delete_note", "read_note"],
      status: input.status ?? "active",
      max_token_ttl_seconds: 300,
      version: 1,
      created_at: ISO,
      updated_at: ISO,
      revoked_at: input.status === "revoked" ? ISO : null,
    };
    this.agents.push(agent);
    return agent;
  }

  /**
   * Seed an approval request directly, bypassing the open endpoint, so a test
   * can set up states the public API cannot reach on its own — notably a
   * two-signature request (`requiredApprovals: 2`) that only the tool gateway
   * opens in production.
   */
  seedApproval(
    agent: FakeAgent,
    input: {
      capability?: AgentCapability;
      resourceRef?: string;
      requiredApprovals?: 1 | 2;
      firstApprover?: string | null;
      secondApprover?: string | null;
      status?: ApprovalStatus;
    } = {},
  ): FakeApproval {
    const required = input.requiredApprovals ?? 1;
    const first = input.firstApprover ?? null;
    const second = input.secondApprover ?? null;
    const decided = first !== null;
    const fullyApproved = required === 1 ? decided : second !== null;
    const status =
      input.status ??
      (fullyApproved ? "approved" : "pending");
    const approval: FakeApproval = {
      id: nextId("approval"),
      agent_id: agent.id,
      capability: input.capability ?? "delete_note",
      resource_ref: input.resourceRef ?? "note:seed",
      status,
      requested_at: ISO,
      decided_at: decided ? ISO : null,
      decided_by_user_id: first,
      reason: null,
      expires_at: null,
      consumed_at: null,
      revoked_at: null,
      revoked_by_user_id: null,
      revoke_reason: null,
      required_approvals: required,
      second_approver_user_id: second,
    };
    this.approvals.push(approval);
    return approval;
  }

  /** Seed a folder directly. */
  seedFolder(ownerId: string, name: string): FakeFolder {
    const folder: FakeFolder = {
      id: nextId("folder"),
      owner_id: ownerId,
      name,
      created_at: ISO,
      updated_at: ISO,
    };
    this.folders.push(folder);
    return folder;
  }

  /** Seed a per-user star directly. */
  seedStar(noteId: string, userId: string): void {
    if (!this.stars.some((s) => s.note_id === noteId && s.user_id === userId)) {
      this.stars.push({ note_id: noteId, user_id: userId });
    }
  }

  /** Seed a permission grant directly. */
  seedPermission(noteId: string, userId: string, level: "read" | "write"): void {
    this.permissions.push({
      note_id: noteId,
      user_id: userId,
      permission: level,
      granted_by: this.ownerOf(noteId),
      created_at: ISO,
    });
  }

  /** Bump a note's version without going through the client (simulates another writer). */
  mutateNoteExternally(noteId: string, content: string): void {
    const note = this.requireNote(noteId);
    note.content = content;
    note.version += 1;
  }

  /** Synchronous read of a note's persisted state, for assertions. */
  getNoteSync(noteId: string): FakeNote | null {
    return this.notes.find((note) => note.id === noteId) ?? null;
  }

  /** Synchronous read of all persisted notes, for assertions. */
  listNotesSync(): FakeNote[] {
    return [...this.notes];
  }

  /** Synchronous read of a star, for assertions. */
  isStarredSync(noteId: string, userId: string): boolean {
    return this.isStarred(noteId, userId);
  }

  private guard(): void {
    if (this.failNetwork) {
      throw new ApiError({ message: "Could not reach the backend", status: 0 });
    }
  }

  private currentUserId(): string {
    const id = this.selected ?? this.sessionUserId;
    if (!id) throw unauthenticated();
    return id;
  }

  private user(userId: string): FakeUser | null {
    return this.users.find((user) => user.id === userId) ?? null;
  }

  private ownerOf(noteId: string): string {
    const note = this.requireNote(noteId);
    return note.owner_id;
  }

  private requireNote(noteId: string): FakeNote {
    const note = this.notes.find((candidate) => candidate.id === noteId);
    if (!note) throw notFound();
    return note;
  }

  private isStarred(noteId: string, userId: string): boolean {
    return this.stars.some((s) => s.note_id === noteId && s.user_id === userId);
  }

  private callerPermission(noteId: string, userId: string): "read" | "write" | null {
    const note = this.requireNote(noteId);
    if (note.owner_id === userId) return "write";
    return this.levelFor(noteId, userId);
  }

  private levelFor(noteId: string, userId: string): "read" | "write" | null {
    const note = this.requireNote(noteId);
    const levels: ("read" | "write")[] = [];
    const grant = this.permissions.find(
      (permission) => permission.note_id === noteId && permission.user_id === userId,
    );
    if (grant) levels.push(grant.permission);
    for (const teamGrant of this.teamPermissions) {
      if (teamGrant.note_id !== noteId) continue;
      if (!this.teamGrantApplies(note, teamGrant.team_id, userId)) continue;
      levels.push(teamGrant.permission);
    }
    if (levels.length === 0) return null;
    return levels.includes("write") ? "write" : "read";
  }

  /** Whether a team grant is live for `userId` right now. */
  private teamGrantApplies(note: FakeNote, teamId: string, userId: string): boolean {
    const team = this.teams.find((candidate) => candidate.id === teamId && candidate.status === "active");
    if (!team) return false;
    if (note.organization_id && note.organization_id !== team.organization_id) return false;
    const teamMembership = this.teamMemberships.find(
      (membership) =>
        membership.team_id === teamId &&
        membership.user_id === userId &&
        membership.status === "active",
    );
    if (!teamMembership) return false;
    const organization = this.organizations.find(
      (candidate) => candidate.id === team.organization_id && candidate.status === "active",
    );
    if (!organization) return false;
    const organizationMembership = this.membership(organization.id, userId);
    return organizationMembership !== null && organizationMembership.status === "active";
  }

  private canRead(noteId: string, userId: string): boolean {
    const note = this.requireNote(noteId);
    return note.owner_id === userId || this.levelFor(noteId, userId) !== null;
  }

  private canWrite(noteId: string, userId: string): boolean {
    const note = this.requireNote(noteId);
    if (note.owner_id === userId) return true;
    return this.levelFor(noteId, userId) === "write";
  }

  // -- NotesApi ---------------------------------------------------------

  selectIdentity(userId: string | null): void {
    this.selected = userId;
  }

  selectedIdentity(): string | null {
    return this.selected;
  }

  async getAuthMethods(): Promise<AuthMethods> {
    this.guard();
    return {
      cac_enabled: this.cacEnabled,
      oidc_login_enabled: false,
      demo_enabled: this.demoEnabled,
    };
  }

  loginUrl(provider: "cac" | "oidc"): string {
    return `/api/v1/auth/${provider}/login`;
  }

  async logout(): Promise<void> {
    this.guard();
    this.selected = null;
    this.sessionUserId = null;
  }

  async getDemoIdentities(): Promise<DemoIdentityList> {
    this.guard();
    if (!this.demoEnabled) {
      return { enabled: false, header: "X-Demo-User-ID", items: [], meta: { total: 0, limit: 0, offset: 0 } };
    }
    const items = this.users
      .filter((user) => user.status === "active")
      .map(({ id, email, display_name }) => ({ id, email, display_name }));
    return {
      enabled: true,
      header: "X-Demo-User-ID",
      items,
      meta: { total: items.length, limit: 20, offset: 0 },
    };
  }

  async getCurrentUser(): Promise<CurrentUser | null> {
    this.guard();
    const id = this.selected ?? this.sessionUserId;
    if (!id) return null;
    const user = this.user(id);
    if (!user) throw unauthenticated();
    return { id: user.id, email: user.email, display_name: user.display_name, status: user.status };
  }

  async listUsers(query: UserListQuery = {}): Promise<UserList> {
    this.guard();
    this.currentUserId();
    const all = this.users.map(({ id, email, display_name }) => ({ id, email, display_name }));
    // The route is paged and defaults to 20 (`DEFAULT_PAGE_SIZE`), which the
    // invite picker must not mistake for the whole tenant.
    const limit = query.limit ?? 20;
    const offset = query.offset ?? 0;
    return {
      items: all.slice(offset, offset + limit),
      meta: { total: all.length, limit, offset },
    };
  }

  async listNotes(query: NoteListQuery = {}): Promise<NoteList> {
    this.guard();
    const userId = this.currentUserId();
    let candidates = this.notes.filter((note) => this.canRead(note.id, userId));

    const view = query.view ?? "all";
    if (view === "owned") {
      candidates = candidates.filter((note) => note.owner_id === userId);
    } else if (view === "shared") {
      candidates = candidates.filter((note) => note.owner_id !== userId);
    }
    if (query.folder_id) {
      candidates = candidates.filter((note) => note.folder_id === query.folder_id);
    }
    if (query.starred) {
      candidates = candidates.filter((note) => this.isStarred(note.id, userId));
    }
    if (query.q) {
      const needle = query.q.toLowerCase();
      candidates = candidates.filter(
        (note) =>
          note.title.toLowerCase().includes(needle) ||
          note.content.toLowerCase().includes(needle),
      );
    }

    const limit = query.limit ?? DEFAULT_PAGE_SIZE;
    const offset = query.offset ?? 0;
    // The route validates these before it queries (`Query(ge=1)` / `Query(ge=0)`),
    // so a caller that sends nonsense gets a 422 rather than a quiet clamp.
    if (limit < 1) throw invalidInput("limit must be at least 1");
    if (offset < 0) throw invalidInput("offset must be at least 0");

    const sort = query.sort ?? "-updated_at";
    const desc = sort.startsWith("-");
    const key = desc ? sort.slice(1) : sort;
    candidates = [...candidates].sort((a, b) => {
      let cmp = 0;
      if (key === "title") cmp = a.title.localeCompare(b.title);
      else if (key === "created_at") cmp = a.created_at.localeCompare(b.created_at);
      else cmp = a.updated_at.localeCompare(b.updated_at);
      // Secondary key mirrors `SqlAlchemyNoteRepository._order_by`: seeded
      // notes share a timestamp, and a total order is what makes an offset
      // window exact instead of merely plausible.
      return (desc ? -cmp : cmp) || a.id.localeCompare(b.id);
    });

    const items = candidates.slice(offset, offset + limit).map((note) => ({
      id: note.id,
      owner_id: note.owner_id,
      title: note.title,
      version: note.version,
      folder_id: note.folder_id,
      is_starred: this.isStarred(note.id, userId),
      caller_permission: this.callerPermission(note.id, userId),
      created_at: note.created_at,
      updated_at: note.updated_at,
    }));
    // `total` is the size of the caller's whole authorized, filtered set — not
    // the page — so a client can tell whether another page exists.
    return { items, meta: { total: candidates.length, limit, offset } };
  }

  async getNote(noteId: string): Promise<Note> {
    this.guard();
    const userId = this.currentUserId();
    const note = this.requireNote(noteId);
    // Unreadable notes are hidden as 404, matching the backend.
    if (!this.canRead(noteId, userId)) throw notFound();
    return {
      ...note,
      is_starred: this.isStarred(noteId, userId),
      caller_permission: this.callerPermission(noteId, userId),
    };
  }

  async getNoteContext(noteId: string): Promise<NoteContext> {
    this.guard();
    const userId = this.currentUserId();
    this.requireNote(noteId);
    if (!this.canRead(noteId, userId)) throw notFound();
    return {
      note_id: noteId,
      projects: [],
      teams: [],
      labels: [],
      related: [],
      is_historical: false,
    };
  }

  /**
   * Mirrors the backend: authorization first (404 for an unreadable note), then
   * a deterministic advisory. The double reports `advisory_only: true` and the
   * same explanation shape, so a component cannot come to depend on a response
   * the real route never produces.
   */
  async reviewNote(noteId: string, question?: NoteJudgmentQuestion): Promise<NoteJudgment> {
    this.guard();
    const userId = this.currentUserId();
    const note = this.requireNote(noteId);
    if (!this.canRead(noteId, userId)) throw notFound();
    const asked = question ?? "sharing_risk_category";
    const ownerOnly = !this.permissions.some((permission) => permission.note_id === noteId);
    const choice = asked === "sharing_risk_category" ? "low_risk" : null;
    const confidence = 0.8;
    const threshold = 0.5;
    const accepted = confidence >= threshold;
    return {
      note_id: noteId,
      note_version: note.version,
      question: asked,
      prompt:
        asked === "sharing_risk_category"
          ? "Which risk category best describes this sharing operation?"
          : "Does this request warrant additional human scrutiny beyond the standard review path?",
      advisory_only: true,
      provider_name: "stub",
      model: null,
      enabled: true,
      outcome: accepted ? "decided" : "abstained",
      accepted,
      confidence,
      threshold,
      score: asked === "scrutiny_required" ? 0.8 : null,
      choice,
      probabilities: choice ? [[choice, 0.8]] : [],
      abstention_reason: accepted ? null : "low_confidence",
      explanation: accepted
        ? `Advisory only: confidence ${confidence.toFixed(2)} is at or above the threshold ${threshold.toFixed(2)}. Authorization is unchanged and a human still decides.`
        : `Withheld: confidence ${confidence.toFixed(2)} is below the threshold ${threshold.toFixed(2)}, so this is treated as no opinion.`,
      context_hash: "0".repeat(64),
      latency_ms: 1,
      scope: "none",
      state: `caller_is_owner: ${note.owner_id === userId ? "true" : "false"}\nsharing_scope: ${
        ownerOnly ? "owner_only" : "shared"
      }\nnote_title: ${note.title}`,
      state_fields: ["caller_is_owner", "note_title", "sharing_scope"],
      excluded_context_fields: [],
      over_cap_context_fields: [],
      excerpt_truncated: false,
      provider_mode: "stub",
      multi_note: false,
      anchor: null,
      sources: [],
      context_truncated: false,
    };
  }

  async createNote(input: NoteCreateInput): Promise<Note> {
    this.guard();
    const userId = this.currentUserId();
    if (!input.title.trim()) {
      throw new ApiError({ message: "title must not be empty", status: 422, code: "invalid_input" });
    }
    const folderId = input.folder_id ?? null;
    if (folderId) {
      const folder = this.folders.find((f) => f.id === folderId);
      if (!folder || folder.owner_id !== userId) {
        throw new ApiError({
          message: "folder does not exist or is not owned by you",
          status: 422,
          code: "invalid_input",
        });
      }
    }
    const note: FakeNote = {
      id: nextId("note"),
      owner_id: userId,
      title: input.title.trim(),
      content: input.content,
      version: 1,
      folder_id: folderId,
      created_at: ISO,
      updated_at: ISO,
    };
    this.notes.push(note);
    return { ...note, is_starred: false, caller_permission: "write" };
  }

  async updateNote(noteId: string, input: NoteUpdateInput): Promise<Note> {
    this.guard();
    const userId = this.currentUserId();
    const note = this.requireNote(noteId);
    if (!this.canRead(noteId, userId)) throw notFound();
    if (!this.canWrite(noteId, userId)) {
      throw forbidden("you do not have permission to modify this note");
    }
    if (input.version !== note.version) {
      throw new ApiError({
        message: `note has been modified by another client; current version is ${note.version}`,
        status: 409,
        code: "conflict",
      });
    }
    note.title = input.title.trim();
    note.content = input.content;
    note.version += 1;
    note.updated_at = ISO;
    return {
      ...note,
      is_starred: this.isStarred(noteId, userId),
      caller_permission: this.callerPermission(noteId, userId),
    };
  }

  async deleteNote(noteId: string): Promise<void> {
    this.guard();
    const userId = this.currentUserId();
    const note = this.requireNote(noteId);
    if (!this.canRead(noteId, userId)) throw notFound();
    if (note.owner_id !== userId) {
      throw forbidden("only the note owner may delete this note");
    }
    this.notes = this.notes.filter((candidate) => candidate.id !== noteId);
    this.permissions = this.permissions.filter((permission) => permission.note_id !== noteId);
    this.stars = this.stars.filter((star) => star.note_id !== noteId);
  }

  async listPermissions(noteId: string): Promise<PermissionList> {
    this.guard();
    const userId = this.currentUserId();
    const note = this.requireNote(noteId);
    if (!this.canRead(noteId, userId)) throw notFound();
    if (note.owner_id !== userId) {
      throw forbidden("only the note owner may view permissions");
    }
    const items: Permission[] = this.permissions
      .filter((permission) => permission.note_id === noteId)
      .map((permission) => ({
        user_id: permission.user_id,
        permission: permission.permission,
        granted_by: permission.granted_by,
        created_at: permission.created_at,
      }));
    return { items, meta: { total: items.length, limit: 20, offset: 0 } };
  }

  async grantPermission(noteId: string, input: PermissionGrantInput): Promise<Permission> {
    this.guard();
    const userId = this.currentUserId();
    const note = this.requireNote(noteId);
    if (!this.canRead(noteId, userId)) throw notFound();
    if (note.owner_id !== userId) {
      throw forbidden("only the note owner may manage permissions");
    }
    if (input.user_id === note.owner_id) {
      throw new ApiError({
        message: "the note owner already has full access",
        status: 422,
        code: "invalid_input",
      });
    }
    const target = this.user(input.user_id);
    if (!target || target.status !== "active") {
      throw new ApiError({
        message: "target user does not exist or is not active",
        status: 422,
        code: "invalid_input",
      });
    }
    const existing = this.permissions.find(
      (permission) => permission.note_id === noteId && permission.user_id === input.user_id,
    );
    if (existing) {
      existing.permission = input.permission;
      existing.granted_by = userId;
    } else {
      this.permissions.push({
        note_id: noteId,
        user_id: input.user_id,
        permission: input.permission,
        granted_by: userId,
        created_at: ISO,
      });
    }
    return {
      user_id: input.user_id,
      permission: input.permission,
      granted_by: userId,
      created_at: ISO,
    };
  }

  async moveNote(noteId: string, input: NoteMoveInput): Promise<Note> {
    this.guard();
    const userId = this.currentUserId();
    const note = this.requireNote(noteId);
    if (!this.canRead(noteId, userId)) throw notFound();
    // Only the owner may reorganise a note; a WRITE collaborator may not.
    if (note.owner_id !== userId) {
      throw forbidden("only the note owner may move this note");
    }
    if (input.folder_id !== null) {
      const folder = this.folders.find((f) => f.id === input.folder_id);
      if (!folder || folder.owner_id !== userId) {
        throw new ApiError({
          message: "folder does not exist or is not owned by you",
          status: 422,
          code: "invalid_input",
        });
      }
    }
    note.folder_id = input.folder_id;
    note.updated_at = ISO;
    return {
      ...note,
      is_starred: this.isStarred(noteId, userId),
      caller_permission: this.callerPermission(noteId, userId),
    };
  }

  async starNote(noteId: string): Promise<Note> {
    this.guard();
    const userId = this.currentUserId();
    if (!this.canRead(noteId, userId)) throw notFound();
    this.seedStar(noteId, userId);
    return this.getNote(noteId);
  }

  async unstarNote(noteId: string): Promise<Note> {
    this.guard();
    const userId = this.currentUserId();
    if (!this.canRead(noteId, userId)) throw notFound();
    this.stars = this.stars.filter((s) => !(s.note_id === noteId && s.user_id === userId));
    return this.getNote(noteId);
  }

  async listFolders(): Promise<FolderList> {
    this.guard();
    const userId = this.currentUserId();
    const items: Folder[] = this.folders
      .filter((folder) => folder.owner_id === userId)
      .map((folder) => ({ ...folder }));
    return { items, meta: { total: items.length, limit: 20, offset: 0 } };
  }

  async createFolder(input: FolderInput): Promise<Folder> {
    this.guard();
    const userId = this.currentUserId();
    const name = input.name.trim();
    if (!name) {
      throw new ApiError({ message: "name must not be empty", status: 422, code: "invalid_input" });
    }
    if (this.folders.some((f) => f.owner_id === userId && f.name === name)) {
      throw new ApiError({
        message: "a folder with that name already exists",
        status: 409,
        code: "conflict",
      });
    }
    return { ...this.seedFolder(userId, name) };
  }

  async renameFolder(folderId: string, input: FolderInput): Promise<Folder> {
    this.guard();
    const userId = this.currentUserId();
    const folder = this.folders.find((f) => f.id === folderId);
    // A folder that is not yours is hidden as 404, matching the backend.
    if (!folder || folder.owner_id !== userId) throw notFound();
    const name = input.name.trim();
    if (!name) {
      throw new ApiError({ message: "name must not be empty", status: 422, code: "invalid_input" });
    }
    if (this.folders.some((f) => f.owner_id === userId && f.name === name && f.id !== folderId)) {
      throw new ApiError({
        message: "a folder with that name already exists",
        status: 409,
        code: "conflict",
      });
    }
    folder.name = name;
    folder.updated_at = ISO;
    return { ...folder };
  }

  async deleteFolder(folderId: string): Promise<void> {
    this.guard();
    const userId = this.currentUserId();
    const folder = this.folders.find((f) => f.id === folderId);
    if (!folder || folder.owner_id !== userId) throw notFound();
    // Notes in the folder move to the root; they are never deleted with it.
    for (const note of this.notes) {
      if (note.folder_id === folderId) note.folder_id = null;
    }
    this.folders = this.folders.filter((f) => f.id !== folderId);
  }

  async revokePermission(noteId: string, userId: string): Promise<void> {
    this.guard();
    const actor = this.currentUserId();
    const note = this.requireNote(noteId);
    if (!this.canRead(noteId, actor)) throw notFound();
    if (note.owner_id !== actor) {
      throw forbidden("only the note owner may manage permissions");
    }
    const before = this.permissions.length;
    this.permissions = this.permissions.filter(
      (permission) => !(permission.note_id === noteId && permission.user_id === userId),
    );
    if (this.permissions.length === before) throw notFound();
  }

  // -- Ask Bluestaq ------------------------------------------------------

  async getAskStatus(): Promise<AskStatus | null> {
    this.guard();
    this.currentUserId();
    if (!this.askAvailable) return null;
    return {
      enabled: true,
      provider: {
        name: "stub",
        mode: "stub",
        model: null,
        judgment_enabled: false,
        scope: "none",
        is_live: false,
      },
      suggested_questions: [ASK_SUGGESTED_QUESTION],
      max_question_length: ASK_MAX_QUESTION_LENGTH,
      max_history_turns: 6,
    };
  }

  /**
   * Answer from the notes the *current* caller can read, right now.
   *
   * The fake deliberately recomputes readability per call rather than caching a
   * transcript: that is the property the real endpoint has (a share revoked
   * between two turns is gone on the second), and a double that remembered the
   * first answer would let a UI bug depend on evidence outliving permission.
   *
   * It is not a second composer — findings are one per matched note, unranked
   * beyond match count — because the UI is what these tests exercise.
   */
  async askQuestion(input: AskInput): Promise<AskAnswer> {
    this.guard();
    const userId = this.currentUserId();
    if (this.failAskWith) throw this.failAskWith;
    if (this.nextAskAnswer) {
      const poisoned = this.nextAskAnswer;
      this.nextAskAnswer = null;
      this.askCalls.push({ question: input.question.trim(), history: [...(input.history ?? [])] });
      return poisoned;
    }

    const question = input.question.trim();
    if (!question) throw invalidInput("question must not be empty");
    if (question.length > ASK_MAX_QUESTION_LENGTH) {
      throw invalidInput("question is too long");
    }
    this.askCalls.push({ question, history: [...(input.history ?? [])] });

    const terms = question
      .toLowerCase()
      .split(/[^a-z0-9]+/)
      .filter((term) => term.length > 3);

    const readable = this.notes.filter((note) => this.canRead(note.id, userId));
    const matches = readable
      .map((note) => {
        const haystack = `${note.title} ${note.content}`.toLowerCase();
        const score = terms.filter((term) => haystack.includes(term)).length;
        return { note, score };
      })
      .filter((entry) => entry.score > 0)
      .sort((a, b) => b.score - a.score || a.note.title.localeCompare(b.note.title))
      .slice(0, 4);

    const sources: AskSource[] = matches.map((entry, index) => ({
      id: `s${index + 1}`,
      note_id: entry.note.id,
      title: entry.note.title,
      owner_display_name:
        this.user(entry.note.owner_id)?.display_name ?? entry.note.owner_id.slice(0, 8),
      updated_at: entry.note.updated_at,
      section: null,
      excerpt: stripHtml(entry.note.content).slice(0, 280),
      topic: "general",
    }));

    const findings: AskFinding[] = sources.map((source, index) => ({
      priority: index + 1,
      topic: source.topic,
      title: source.title,
      summary: source.excerpt || `${source.title} records this work.`,
      status: "unknown",
      confidence: 0.5,
      rationale: "This note matched the question's wording.",
      citations: [{ source_id: source.id, quote: source.excerpt }],
      caveats: [],
    }));

    const turn = (input.conversation_id ? this.askTurns + 1 : 1) as number;
    this.askTurns = turn;
    const conversationId = input.conversation_id ?? nextId("conv");
    const provenance = this.nextComposer ?? {
      composer: "deterministic",
      composition_fallback: false,
    };
    this.nextComposer = null;

    return {
      conversation_id: conversationId,
      turn,
      question,
      mode: "deterministic",
      headline: findings.length
        ? `${findings.length} note${findings.length === 1 ? "" : "s"} you can read document this.`
        : "No notes you can read document this question.",
      findings,
      sources,
      caveats: findings.length
        ? ["This is a demonstration answer composed without a judgment service."]
        : ["Nothing was found among the notes this account can open."],
      provider: {
        name: "stub",
        mode: "stub",
        model: null,
        enabled: false,
        advisory: "disabled",
        scope: "none",
        decided_count: 0,
        abstained_count: 0,
        abstention_reasons: [],
        is_live: false,
      },
      diagnostics: {
        correlation_id: nextId("corr"),
        turn,
        history_turns: input.history?.length ?? 0,
        candidate_count: readable.length,
        authorized_count: readable.length,
        evidence_count: sources.length,
        citation_count: findings.reduce((sum, finding) => sum + finding.citations.length, 0),
        retrieval_ms: 1,
        advisory_ms: 0,
        composition_ms: 1,
        total_ms: 2,
        scan_truncated: false,
        composition_fallback: provenance.composition_fallback,
        composer: provenance.composer,
      },
    };
  }

  // -- organization administration --------------------------------------

  private membership(organizationId: string, userId: string): FakeMembership | null {
    return (
      this.memberships.find(
        (m) => m.organization_id === organizationId && m.user_id === userId,
      ) ?? null
    );
  }

  private capabilitiesOf(role: OrganizationRole): OrgCapability[] {
    return ROLE_CAPABILITIES[role];
  }

  /**
   * The organization view for one caller, with that caller's own role and
   * capabilities. Exactly what the server returns: no other member's data.
   */
  private organizationView(org: FakeOrganization, membership: FakeMembership): Organization {
    return {
      ...org,
      caller_role: membership.role,
      caller_capabilities: this.capabilitiesOf(membership.role),
    };
  }

  /**
   * Resolve an organization the caller belongs to, or throw 404.
   *
   * A non-member gets 404, not 403: the server does not confirm an organization
   * exists to someone with no membership, and the fake must not leak that
   * distinction to the UI (it would teach the UI to render the wrong state).
   */
  private requireOrganization(organizationId: string): {
    org: FakeOrganization;
    membership: FakeMembership;
  } {
    const org = this.organizations.find((o) => o.id === organizationId);
    const membership = this.membership(organizationId, this.currentUserId());
    if (!org || !membership || membership.status === "deprovisioned") {
      throw notFound();
    }
    return { org, membership };
  }

  /**
   * Append one audit event, exactly as a successful mutation would.
   *
   * The real backend writes the event inside the mutation's own transaction, so
   * it exists iff the mutation committed. A fake mutator only calls this on the
   * success path (after all guards pass), which reproduces that "event iff
   * committed" invariant closely enough for a UI test.
   */
  private recordAudit(
    organizationId: string,
    actorUserId: string,
    action: AuditAction,
    resourceType: string,
    resourceId: string,
    metadata: Record<string, string> = {},
  ): void {
    this.auditEvents.push({
      id: nextId("audit"),
      organization_id: organizationId,
      actor_user_id: actorUserId,
      action,
      resource_type: resourceType,
      resource_id: resourceId,
      result: "success",
      occurred_at: ISO,
      correlation_id: null,
      metadata,
    });
  }

  /**
   * Seed a pre-existing audit event, so a test can render a non-empty trail
   * without first performing the mutation through the client.
   */
  seedAuditEvent(input: {
    organizationId: string;
    actorUserId: string;
    action: AuditAction;
    resourceType?: string;
    resourceId?: string;
    result?: AuditResult;
    occurredAt?: string;
    metadata?: Record<string, string>;
  }): void {
    this.auditEvents.push({
      id: nextId("audit"),
      organization_id: input.organizationId,
      actor_user_id: input.actorUserId,
      action: input.action,
      resource_type: input.resourceType ?? "membership",
      resource_id: input.resourceId ?? nextId("res"),
      result: input.result ?? "success",
      occurred_at: input.occurredAt ?? ISO,
      correlation_id: null,
      metadata: input.metadata ?? {},
    });
  }

  async listMyOrganizations(): Promise<OrganizationList> {
    this.guard();
    const userId = this.currentUserId();
    const items = this.organizations
      .map((org) => {
        const membership = this.membership(org.id, userId);
        return membership && membership.status !== "deprovisioned"
          ? this.organizationView(org, membership)
          : null;
      })
      .filter((x): x is Organization => x !== null);
    return { items, meta: { total: items.length, limit: items.length, offset: 0 } };
  }

  async listOrgUnits(organizationId: string): Promise<OrgUnitList> {
    this.guard();
    this.requireOrganization(organizationId);
    const items = this.units.filter((u) => u.organization_id === organizationId);
    return { items, meta: { total: items.length, limit: items.length, offset: 0 } };
  }

  async listTeams(organizationId: string): Promise<TeamList> {
    this.guard();
    this.requireOrganization(organizationId);
    const items = this.teams.filter((t) => t.organization_id === organizationId);
    return { items, meta: { total: items.length, limit: items.length, offset: 0 } };
  }

  async listOrganizations(): Promise<OrganizationList> {
    return this.listMyOrganizations();
  }

  async listTeamPermissions(noteId: string): Promise<TeamPermissionList> {
    this.guard();
    const userId = this.currentUserId();
    const note = this.requireNote(noteId);
    if (!this.canRead(noteId, userId)) throw notFound();
    if (note.owner_id !== userId) throw forbidden("only the note owner may view permissions");
    const items = this.teamPermissions
      .filter((permission) => permission.note_id === noteId)
      .map((permission) => ({
        team_id: permission.team_id,
        permission: permission.permission,
        granted_by: permission.granted_by,
        created_at: permission.created_at,
      }));
    return { items, meta: { total: items.length, limit: items.length, offset: 0 } };
  }

  async grantTeamPermission(
    noteId: string,
    input: TeamPermissionGrantInput,
  ): Promise<TeamPermission> {
    this.guard();
    const userId = this.currentUserId();
    const note = this.requireNote(noteId);
    if (!this.canRead(noteId, userId)) throw notFound();
    if (note.owner_id !== userId) throw forbidden("only the note owner may manage permissions");
    const team = this.teams.find(
      (candidate) => candidate.id === input.team_id && candidate.status === "active",
    );
    const organization = team
      ? this.organizations.find((candidate) => candidate.id === team.organization_id)
      : null;
    const ownerMembership = organization
      ? this.membership(organization.id, note.owner_id)
      : null;
    if (
      !team ||
      !organization ||
      organization.status !== "active" ||
      !ownerMembership ||
      ownerMembership.status !== "active"
    ) {
      throw invalidInput("target team or owner organization membership is not active");
    }
    if (note.organization_id && note.organization_id !== organization.id) {
      throw invalidInput("a note cannot be shared across organizations");
    }
    note.organization_id = organization.id;
    const existing = this.teamPermissions.find(
      (permission) => permission.note_id === noteId && permission.team_id === input.team_id,
    );
    if (existing) {
      existing.permission = input.permission;
      existing.granted_by = userId;
      return {
        team_id: existing.team_id,
        permission: existing.permission,
        granted_by: existing.granted_by,
        created_at: existing.created_at,
      };
    }
    const permission: FakeTeamPermission = {
      note_id: noteId,
      team_id: input.team_id,
      permission: input.permission,
      granted_by: userId,
      created_at: ISO,
    };
    this.teamPermissions.push(permission);
    return {
      team_id: permission.team_id,
      permission: permission.permission,
      granted_by: permission.granted_by,
      created_at: permission.created_at,
    };
  }

  async revokeTeamPermission(noteId: string, teamId: string): Promise<void> {
    this.guard();
    const userId = this.currentUserId();
    const note = this.requireNote(noteId);
    if (!this.canRead(noteId, userId)) throw notFound();
    if (note.owner_id !== userId) throw forbidden("only the note owner may manage permissions");
    const before = this.teamPermissions.length;
    this.teamPermissions = this.teamPermissions.filter(
      (permission) => !(permission.note_id === noteId && permission.team_id === teamId),
    );
    if (before === this.teamPermissions.length) throw notFound();
  }


  async createOrgUnit(
    organizationId: string,
    input: OrgUnitCreateInput,
  ): Promise<OrgUnit> {
    this.guard();
    const { membership: actor } = this.requireOrganization(organizationId);
    if (!this.capabilitiesOf(actor.role).includes("manage_units")) {
      throw forbidden("you do not have permission to manage units");
    }
    if (input.parent_id) this.requireUnit(organizationId, input.parent_id);
    if (
      this.units.some(
        (u) => u.organization_id === organizationId && u.slug === input.slug,
      )
    ) {
      throw invalidInput("a unit with this slug already exists in the organization");
    }
    const unit: FakeUnit = {
      id: nextId("unit"),
      organization_id: organizationId,
      name: input.name,
      slug: input.slug,
      unit_type: input.unit_type,
      parent_id: input.parent_id ?? null,
      status: "active",
      version: 1,
      created_at: ISO,
      updated_at: ISO,
    };
    this.units.push(unit);
    this.recordAudit(organizationId, actor.user_id, "unit.created", "unit", unit.id);
    return unit;
  }

  async moveOrgUnit(
    organizationId: string,
    unitId: string,
    input: OrgUnitMoveInput,
  ): Promise<OrgUnit> {
    this.guard();
    const { membership: actor } = this.requireOrganization(organizationId);
    if (!this.capabilitiesOf(actor.role).includes("manage_units")) {
      throw forbidden("you do not have permission to manage units");
    }
    const unit = this.requireUnit(organizationId, unitId);
    if (input.parent_id !== null) {
      if (input.parent_id === unitId) throw invalidInput("a unit cannot be its own parent");
      this.requireUnit(organizationId, input.parent_id);
      // Walk up from the prospective parent: meeting the unit means a cycle.
      let cursor: string | null = input.parent_id;
      let hops = 0;
      while (cursor !== null && hops <= 32) {
        if (cursor === unitId) throw invalidInput("moving this unit would create a cycle");
        cursor = this.units.find((u) => u.id === cursor)?.parent_id ?? null;
        hops += 1;
      }
    }
    unit.parent_id = input.parent_id;
    unit.version += 1;
    unit.updated_at = ISO;
    this.recordAudit(organizationId, actor.user_id, "unit.moved", "unit", unit.id);
    return unit;
  }

  async renameOrgUnit(
    organizationId: string,
    unitId: string,
    input: OrgUnitRenameInput,
  ): Promise<OrgUnit> {
    this.guard();
    const { membership: actor } = this.requireOrganization(organizationId);
    if (!this.capabilitiesOf(actor.role).includes("manage_units")) {
      throw forbidden("you do not have permission to manage units");
    }
    // A unit in another organization is absent, not a validation error: the
    // server answers 404 so existence does not leak across tenants.
    const unit = this.units.find(
      (u) => u.id === unitId && u.organization_id === organizationId,
    );
    if (!unit) throw notFound();
    const name = input.name.trim();
    // The server validates the name in the domain, not only in the schema.
    if (!name) throw invalidInput("name must not be empty");
    if (name.length > 120) throw invalidInput("name must be at most 120 characters");
    const previous = unit.name;
    unit.name = name;
    unit.version += 1;
    unit.updated_at = ISO;
    this.recordAudit(organizationId, actor.user_id, "unit.renamed", "unit", unit.id, {
      slug: unit.slug,
      previous_name: previous,
      name,
    });
    return unit;
  }

  async renameTeam(
    organizationId: string,
    teamId: string,
    input: TeamRenameInput,
  ): Promise<Team> {
    this.guard();
    const { membership: actor } = this.requireOrganization(organizationId);
    if (!this.capabilitiesOf(actor.role).includes("manage_teams")) {
      throw forbidden("you do not have permission to manage teams");
    }
    const team = this.teams.find(
      (t) => t.id === teamId && t.organization_id === organizationId,
    );
    if (!team) throw notFound();
    const name = input.name.trim();
    if (!name) throw invalidInput("name must not be empty");
    if (name.length > 120) throw invalidInput("name must be at most 120 characters");
    const previous = team.name;
    team.name = name;
    team.version += 1;
    team.updated_at = ISO;
    this.recordAudit(organizationId, actor.user_id, "team.renamed", "team", team.id, {
      slug: team.slug,
      previous_name: previous,
      name,
    });
    return team;
  }

  async createTeam(organizationId: string, input: TeamCreateInput): Promise<Team> {
    this.guard();
    const { membership: actor } = this.requireOrganization(organizationId);
    if (!this.capabilitiesOf(actor.role).includes("manage_teams")) {
      throw forbidden("you do not have permission to manage teams");
    }
    this.requireUnit(organizationId, input.unit_id);
    if (
      this.teams.some(
        (t) => t.unit_id === input.unit_id && t.slug === input.slug,
      )
    ) {
      throw invalidInput("a team with this slug already exists in the unit");
    }
    const team: FakeTeam = {
      id: nextId("team"),
      organization_id: organizationId,
      unit_id: input.unit_id,
      name: input.name,
      slug: input.slug,
      parent_team_id: input.parent_team_id ?? null,
      status: "active",
      version: 1,
      created_at: ISO,
      updated_at: ISO,
    };
    this.teams.push(team);
    this.recordAudit(organizationId, actor.user_id, "team.created", "team", team.id);
    return team;
  }

  async listTeamMembers(
    organizationId: string,
    teamId: string,
  ): Promise<TeamMembershipList> {
    this.guard();
    const { membership: actor } = this.requireOrganization(organizationId);
    // Reading a roster needs view_organization, which every member holds.
    if (!this.capabilitiesOf(actor.role).includes("view_organization")) {
      throw forbidden("you do not have permission to view the organization");
    }
    this.requireTeam(organizationId, teamId);
    // Removal is a soft delete, so only active rows are roster members -- the
    // same filter the SQL repository applies.
    const items = this.teamMemberships.filter(
      (m) => m.team_id === teamId && m.status === "active",
    );
    return { items, meta: { total: items.length, limit: items.length, offset: 0 } };
  }

  async addTeamMember(
    organizationId: string,
    teamId: string,
    input: TeamMemberAddInput,
  ): Promise<TeamMembership> {
    this.guard();
    const { membership: actor } = this.requireOrganization(organizationId);
    if (!this.capabilitiesOf(actor.role).includes("manage_teams")) {
      throw forbidden("you do not have permission to manage teams");
    }
    this.requireTeam(organizationId, teamId);
    // A team never substitutes for organization membership: the target must be
    // an active organization member before they can join a team.
    const orgMembership = this.memberships.find(
      (m) =>
        m.organization_id === organizationId &&
        m.user_id === input.user_id &&
        m.status === "active",
    );
    if (!orgMembership) {
      throw invalidInput("user is not an active member of this organization");
    }
    const existing = this.teamMemberships.find(
      (m) => m.team_id === teamId && m.user_id === input.user_id,
    );
    const role: TeamRole = input.role ?? "team_member";
    if (existing) {
      if (existing.status === "active") {
        throw invalidInput("user is already a member of this team");
      }
      // Rejoining revives the soft-deleted row, keeping the unique pair.
      existing.status = "active";
      existing.role = role;
      existing.updated_at = ISO;
      this.recordAudit(organizationId, actor.user_id, "team_member.added", "team_membership", existing.id, {
        team_id: teamId,
        user_id: input.user_id,
      });
      return existing;
    }
    const membership: FakeTeamMembership = {
      id: nextId("tm"),
      team_id: teamId,
      user_id: input.user_id,
      role,
      status: "active",
      created_at: ISO,
      updated_at: ISO,
    };
    this.teamMemberships.push(membership);
    this.recordAudit(organizationId, actor.user_id, "team_member.added", "team_membership", membership.id, {
      team_id: teamId,
      user_id: input.user_id,
    });
    return membership;
  }

  async removeTeamMember(
    organizationId: string,
    teamId: string,
    userId: string,
  ): Promise<void> {
    this.guard();
    const { membership: actor } = this.requireOrganization(organizationId);
    if (!this.capabilitiesOf(actor.role).includes("manage_teams")) {
      throw forbidden("you do not have permission to manage teams");
    }
    this.requireTeam(organizationId, teamId);
    const membership = this.teamMemberships.find(
      (m) => m.team_id === teamId && m.user_id === userId,
    );
    if (!membership) throw notFound();
    membership.status = "deprovisioned";
    membership.updated_at = ISO;
    this.recordAudit(organizationId, actor.user_id, "team_member.removed", "team_membership", membership.id, {
      team_id: teamId,
      user_id: userId,
    });
  }

  async listMemberIdentities(
    organizationId: string,
    userId: string,
  ): Promise<ExternalIdentityList> {
    this.guard();
    const { membership: actor } = this.requireOrganization(organizationId);
    if (!this.capabilitiesOf(actor.role).includes("manage_memberships")) {
      throw forbidden("you do not have permission to manage memberships");
    }
    this.requireTargetMember(organizationId, userId);
    // Listing deliberately has no rank guard: an admin may see which logins can
    // become even a more privileged account, they just may not change them.
    const items = this.externalIdentities
      .filter((identity) => identity.user_id === userId)
      .map(toWireIdentity);
    return { items };
  }

  async linkMemberIdentity(
    organizationId: string,
    userId: string,
    input: ExternalIdentityLinkInput,
  ): Promise<ExternalIdentity> {
    this.guard();
    this.requireIdentityAdmin(organizationId, userId);
    const provider = input.provider.trim();
    const subject = input.subject.trim();
    if (!provider || !subject) throw invalidInput("provider and subject are required");
    const existing = this.externalIdentities.find(
      (identity) => identity.provider === provider && identity.subject === subject,
    );
    if (existing) {
      if (existing.user_id === userId) {
        // Re-linking the same pair is a no-op, not a conflict.
        return toWireIdentity(existing);
      }
      throw invalidInput("this identity is already linked to another account");
    }
    const identity: FakeExternalIdentity = {
      id: nextId("ident"),
      user_id: userId,
      provider,
      subject,
      created_at: ISO,
      live_sessions: 0,
    };
    this.externalIdentities.push(identity);
    return toWireIdentity(identity);
  }

  async linkMemberCacIdentity(
    organizationId: string,
    userId: string,
    input: CacIdentityLinkInput,
  ): Promise<ExternalIdentity> {
    this.guard();
    this.requireIdentityAdmin(organizationId, userId);
    const edipi = input.edipi.trim();
    // Mirrors the default server-side EDIPI policy: ten ASCII digits.
    if (!/^[0-9]{10}$/.test(edipi)) {
      throw invalidInput("invalid CAC identity reference");
    }
    // The real backend stores an opaque, peppered hash. The fake only needs a
    // stable non-EDIPI stand-in so the UI never receives the identifier.
    const subject = fakeCacSubject(edipi);
    const existing = this.externalIdentities.find(
      (identity) => identity.provider === "cac" && identity.subject === subject,
    );
    if (existing) {
      if (existing.user_id === userId) {
        return toWireIdentity(existing);
      }
      throw invalidInput("this CAC is already associated with another account");
    }
    const identity: FakeExternalIdentity = {
      id: nextId("ident"),
      user_id: userId,
      provider: "cac",
      subject,
      created_at: ISO,
      live_sessions: 0,
    };
    this.externalIdentities.push(identity);
    return toWireIdentity(identity);
  }

  async unlinkMemberIdentity(
    organizationId: string,
    userId: string,
    identityId: string,
  ): Promise<UnlinkExternalIdentityResult> {
    this.guard();
    this.requireIdentityAdmin(organizationId, userId);
    const identity = this.externalIdentities.find(
      (candidate) => candidate.id === identityId && candidate.user_id === userId,
    );
    if (!identity) {
      // Another member's link (or an unknown id) is reported as absent.
      throw notFound();
    }
    this.externalIdentities = this.externalIdentities.filter(
      (candidate) => candidate.id !== identity.id,
    );
    return { sessions_revoked: identity.live_sessions };
  }

  /** Resolve a target that must be a member of this organization, or 404. */
  private requireTargetMember(organizationId: string, userId: string): FakeMembership {
    if (!this.users.some((user) => user.id === userId)) throw notFound();
    const target = this.memberships.find(
      (m) => m.organization_id === organizationId && m.user_id === userId,
    );
    if (!target) throw notFound();
    return target;
  }

  /** The identity-link admin gate: `manage_memberships` and no rank gap. */
  private requireIdentityAdmin(organizationId: string, userId: string): FakeMembership {
    const { membership: actor } = this.requireOrganization(organizationId);
    if (!this.capabilitiesOf(actor.role).includes("manage_memberships")) {
      throw forbidden("you do not have permission to manage memberships");
    }
    const target = this.requireTargetMember(organizationId, userId);
    const rank: Record<OrganizationRole, number> = {
      org_member: 1,
      org_auditor: 2,
      org_security_admin: 3,
      org_admin: 4,
      org_owner: 5,
    };
    if (rank[target.role] > rank[actor.role]) {
      throw forbidden("cannot manage identity links for a more privileged account");
    }
    return actor;
  }

  /**
   * Resolve a team that belongs to the organization, or throw 404. A team under
   * a different organization is treated as absent, exactly as the server does.
   */
  private requireTeam(organizationId: string, teamId: string): FakeTeam {
    const team = this.teams.find(
      (t) => t.id === teamId && t.organization_id === organizationId,
    );
    if (!team) throw notFound();
    return team;
  }

  private requireUnit(organizationId: string, unitId: string): FakeUnit {
    const unit = this.units.find(
      (u) => u.id === unitId && u.organization_id === organizationId,
    );
    if (!unit) throw invalidInput("unit does not exist in this organization");
    return unit;
  }

  async listMembers(organizationId: string): Promise<MembershipList> {
    this.guard();
    this.requireOrganization(organizationId);
    const items = this.memberships.filter((m) => m.organization_id === organizationId);
    return { items, meta: { total: items.length, limit: items.length, offset: 0 } };
  }

  /**
   * Add an existing user to the organization.
   *
   * The guard order is the server's, and it matters: capability is checked
   * before the role ceiling (403), and the role ceiling before any state check
   * (422), so an org_admin asking for org_owner is refused for the reason the
   * server would give.
   */
  async inviteMember(
    organizationId: string,
    input: MemberInviteInput,
  ): Promise<Membership> {
    this.guard();
    const { membership: actor } = this.requireOrganization(organizationId);
    if (!this.capabilitiesOf(actor.role).includes("manage_memberships")) {
      throw forbidden("you do not have permission to manage memberships");
    }
    if (RANK[input.role] > RANK[actor.role]) {
      throw forbidden("cannot assign a role more privileged than your own");
    }
    if (!this.users.some((user) => user.id === input.user_id)) {
      throw invalidInput("user does not exist");
    }
    if (this.membership(organizationId, input.user_id)) {
      throw invalidInput("user is already a member of this organization");
    }
    const managerUserId = input.manager_user_id ?? null;
    if (managerUserId !== null && !this.membership(organizationId, managerUserId)) {
      throw invalidInput("manager is not a member of this organization");
    }
    const created: FakeMembership = {
      id: nextId("membership"),
      organization_id: organizationId,
      user_id: input.user_id,
      role: input.role,
      status: "active",
      manager_user_id: managerUserId,
      title: input.title ?? null,
      created_at: ISO,
      updated_at: ISO,
    };
    this.memberships.push(created);
    this.recordAudit(organizationId, actor.user_id, "member.invited", "membership", created.id, {
      user_id: created.user_id,
      role: created.role,
    });
    return { ...created };
  }

  async changeMemberRole(
    organizationId: string,
    membershipId: string,
    input: MemberRoleChangeInput,
  ): Promise<Membership> {
    this.guard();
    const { membership: actor } = this.requireOrganization(organizationId);
    if (!this.capabilitiesOf(actor.role).includes("manage_roles")) {
      throw forbidden("you do not have permission to manage roles");
    }
    const target = this.memberships.find(
      (m) => m.id === membershipId && m.organization_id === organizationId,
    );
    if (!target) throw notFound();
    // A member may never assign a role above their own: an org_admin cannot mint
    // an org_owner. The server enforces this; the fake mirrors it.
    if (RANK[input.role] > RANK[actor.role]) {
      throw forbidden("you may not assign a role above your own");
    }
    // Demoting the last active administrator would strand the organization.
    if (!isAdministrative(input.role) && target.role === "org_owner") {
      const owners = this.memberships.filter(
        (m) =>
          m.organization_id === organizationId &&
          m.role === "org_owner" &&
          m.status === "active",
      );
      if (owners.length <= 1) {
        throw forbidden("cannot demote the last organization owner");
      }
    }
    target.role = input.role;
    target.updated_at = ISO;
    this.recordAudit(organizationId, actor.user_id, "member.role_changed", "membership", target.id);
    return { ...target };
  }

  async suspendMember(organizationId: string, membershipId: string): Promise<Membership> {
    const { target, actor } = this.requireLifecycleTarget(organizationId, membershipId);
    // Deprovisioning is terminal: a deprovisioned membership cannot be paused.
    if (target.status === "deprovisioned") {
      throw invalidInput("a deprovisioned membership cannot be suspended");
    }
    // Removing administrative authority must not strand the organization.
    this.assertNotLastAdmin(organizationId, target);
    target.status = "suspended";
    target.updated_at = ISO;
    this.recordAudit(organizationId, actor.user_id, "member.suspended", "membership", target.id);
    return { ...target };
  }

  async reactivateMember(organizationId: string, membershipId: string): Promise<Membership> {
    const { target, actor } = this.requireLifecycleTarget(organizationId, membershipId);
    // Offboarding is terminal, so this is a rejected state change (422), not a
    // permission failure (403): the caller may well be allowed to manage members.
    if (target.status === "deprovisioned") {
      throw invalidInput("a deprovisioned membership cannot be reactivated");
    }
    target.status = "active";
    target.updated_at = ISO;
    this.recordAudit(organizationId, actor.user_id, "member.reactivated", "membership", target.id);
    return { ...target };
  }

  async deprovisionMember(organizationId: string, membershipId: string): Promise<Membership> {
    const { target, actor } = this.requireLifecycleTarget(organizationId, membershipId);
    this.assertNotLastAdmin(organizationId, target);
    target.status = "deprovisioned";
    target.manager_user_id = null;
    target.updated_at = ISO;
    this.recordAudit(
      organizationId,
      actor.user_id,
      "member.deprovisioned",
      "membership",
      target.id,
    );
    return { ...target };
  }

  async setMemberManager(
    organizationId: string,
    membershipId: string,
    input: MemberManagerChangeInput,
  ): Promise<Membership> {
    const { target, actor } = this.requireLifecycleTarget(organizationId, membershipId);
    const managerUserId = input.manager_user_id;
    if (managerUserId !== null) {
      // A person cannot be their own manager (domain invariant).
      if (managerUserId === target.user_id) {
        throw invalidInput("a person cannot be their own manager");
      }
      const manager = this.memberships.find(
        (m) => m.organization_id === organizationId && m.user_id === managerUserId,
      );
      // The manager must be an active member of the *same* organization.
      if (!manager || manager.status !== "active") {
        throw invalidInput("manager is not an active member of this organization");
      }
      // Assigning this manager must not create a reporting cycle.
      this.assertNoReportingCycle(organizationId, target.user_id, managerUserId);
    }
    target.manager_user_id = managerUserId;
    target.updated_at = ISO;
    this.recordAudit(
      organizationId,
      actor.user_id,
      "member.manager_changed",
      "membership",
      target.id,
    );
    return { ...target };
  }

  /**
   * Walk the reporting line upward from the proposed manager. If it reaches the
   * member being assigned, the new edge would close a cycle. Mirrors
   * `SetMemberManager._assert_no_reporting_cycle`, capped at the same depth.
   */
  private assertNoReportingCycle(
    organizationId: string,
    memberUserId: string,
    managerUserId: string,
  ): void {
    let current: string | null = managerUserId;
    let depth = 0;
    while (current !== null && depth < 32) {
      if (current === memberUserId) {
        throw invalidInput("this reporting line would create a cycle");
      }
      const next: FakeMembership | undefined = this.memberships.find(
        (m) => m.organization_id === organizationId && m.user_id === current,
      );
      current = next?.manager_user_id ?? null;
      depth += 1;
    }
  }

  /** Shared preconditions for the three lifecycle actions. */
  private requireLifecycleTarget(
    organizationId: string,
    membershipId: string,
  ): { target: FakeMembership; actor: FakeMembership } {
    this.guard();
    const { membership: actor } = this.requireOrganization(organizationId);
    if (!this.capabilitiesOf(actor.role).includes("manage_memberships")) {
      throw forbidden("you do not have permission to manage memberships");
    }
    const target = this.memberships.find(
      (m) => m.id === membershipId && m.organization_id === organizationId,
    );
    if (!target) throw notFound();
    return { target, actor };
  }

  /**
   * Refuse an action that would leave the organization with no administrator.
   * Mirrors `OrganizationUseCase._assert_not_last_admin`: only an *active*
   * administrative membership counts, so a member already suspended or
   * deprovisioned can be acted on freely.
   */
  private assertNotLastAdmin(organizationId: string, target: FakeMembership): void {
    const administrative = target.role === "org_owner" || target.role === "org_admin";
    if (!administrative || target.status !== "active") return;
    const activeAdmins = this.memberships.filter(
      (m) =>
        m.organization_id === organizationId &&
        (m.role === "org_owner" || m.role === "org_admin") &&
        m.status === "active",
    );
    if (activeAdmins.length <= 1) {
      throw invalidInput("cannot remove the last administrator of the organization");
    }
  }

  // -- agents & approvals (owner-scoped, mirroring the server) -----------

  async listAgents(): Promise<AgentList> {
    this.guard();
    const caller = this.currentUserId();
    // The server lists only the caller's own agents; a non-owner never sees
    // another user's agent. Mirror that: filter to the caller, oldest first.
    const mine = this.agents
      .filter((agent) => agent.owner_user_id === caller)
      .map((agent) => this.agentView(agent));
    return { items: mine, meta: { total: mine.length, limit: mine.length, offset: 0 } };
  }

  async listApprovalRequests(
    agentId: string,
    status: ApprovalStatus = "pending",
  ): Promise<ApprovalRequestList> {
    this.guard();
    const agent = this.requireOwnedAgent(agentId);
    // Status is a stored value; filter on it exactly, and report the total of
    // the filtered set (not the page) so "3 denied" cannot read as "first 3".
    const items = this.approvals
      .filter((a) => a.agent_id === agent.id && a.status === status)
      .sort((a, b) => (a.requested_at < b.requested_at ? -1 : 1))
      .map((a) => this.approvalView(a));
    return { items, meta: { total: items.length, limit: items.length, offset: 0 } };
  }

  async listCoSignableApprovals(
    limit = 50,
    offset = 0,
  ): Promise<ApprovalRequestList> {
    this.guard();
    const caller = this.currentUserId();
    // The co-signature inbox mirrors the server's discovery rule: a request is
    // co-signable by this caller iff the *decision* path would admit them — a
    // half-signed two-person request whose owner the caller may approve for,
    // i.e. the caller holds `approve_agent_action` in a tenant the owner shares.
    // No authority at all is an empty page, never a 403 (discovery must not leak
    // whether a tenant has pending work to someone who cannot act on it).
    const candidates = this.approvals
      .filter((approval) => {
        const agent = this.agents.find((a) => a.id === approval.agent_id);
        if (!agent) return false;
        return this.mayCoSign(caller, agent.owner_user_id, approval);
      })
      .sort((a, b) => (a.requested_at < b.requested_at ? -1 : 1));
    const total = candidates.length;
    const items = candidates
      .slice(offset, offset + limit)
      .map((a) => this.approvalView(a));
    return { items, meta: { total, limit, offset } };
  }

  /**
   * Whether `caller` may supply the second signature of `approval` on behalf of
   * `owner`. The single source of truth shared by discovery and decision, so the
   * inbox can never offer a button the decision path would 404 on.
   *
   * Mirrors `_holds_agent_approval_in_shared_tenant`: there must exist ONE
   * operational organization in which the caller holds `approve_agent_action`
   * *and* the owner is an active member. Requiring the two facts of the same
   * organization (not "caller approves somewhere" + "they share some org") is
   * the point — otherwise an admin of org A could co-sign for an owner of org B
   * merely because both also belong to a third org C with no approval authority.
   */
  private mayCoSign(
    caller: string,
    owner: string,
    approval: FakeApproval,
  ): boolean {
    if (
      approval.required_approvals !== 2 ||
      approval.decided_by_user_id === null ||
      approval.status !== "pending" ||
      approval.second_approver_user_id !== null ||
      caller === owner
    ) {
      return false;
    }
    const operationalOrgs = new Set(
      this.organizations
        .filter((org) => org.status === "active")
        .map((org) => org.id),
    );
    const callerApproverOrgs = new Set(
      this.memberships
        .filter(
          (m) =>
            m.user_id === caller &&
            m.status === "active" &&
            operationalOrgs.has(m.organization_id) &&
            this.capabilitiesOf(m.role).includes("approve_agent_action"),
        )
        .map((m) => m.organization_id),
    );
    if (callerApproverOrgs.size === 0) return false;
    return this.memberships.some(
      (m) =>
        m.user_id === owner &&
        m.status === "active" &&
        callerApproverOrgs.has(m.organization_id),
    );
  }

  async openApprovalRequest(
    agentId: string,
    input: ApprovalRequestOpenInput,
  ): Promise<ApprovalRequest> {
    this.guard();
    const agent = this.requireOwnedAgent(agentId);
    // The agent must hold the capability: approval gates its *use*, it does not
    // grant it. A capability the agent does not hold is a 422, matching the
    // server's refusal to open a request that could never be spent.
    if (!agent.capabilities.includes(input.capability)) {
      throw invalidInput(`agent does not hold capability ${input.capability}`);
    }
    // Only sensitive capabilities need approval; opening one for a benign
    // capability is a 422 (the server refuses it rather than storing dead work).
    if (!SENSITIVE_CAPABILITIES.has(input.capability)) {
      throw invalidInput(`capability ${input.capability} is not sensitive`);
    }
    // Reuse an identical open request rather than piling up duplicates, exactly
    // as the tool gateway does; otherwise open a fresh single-signature request.
    const existing = this.approvals.find(
      (a) =>
        a.agent_id === agent.id &&
        a.status === "pending" &&
        a.capability === input.capability &&
        a.resource_ref === input.resource_ref,
    );
    if (existing) {
      return this.approvalView(existing);
    }
    const approval: FakeApproval = {
      id: nextId("approval"),
      agent_id: agent.id,
      capability: input.capability,
      resource_ref: input.resource_ref,
      status: "pending",
      requested_at: ISO,
      decided_at: null,
      decided_by_user_id: null,
      reason: null,
      expires_at: null,
      consumed_at: null,
      revoked_at: null,
      revoked_by_user_id: null,
      revoke_reason: null,
      required_approvals: 1,
      second_approver_user_id: null,
    };
    this.approvals.push(approval);
    return this.approvalView(approval);
  }

  async decideApprovalRequest(
    approvalId: string,
    input: ApprovalDecisionInput,
  ): Promise<ApprovalRequest> {
    this.guard();
    const approval = this.requireDecidableApproval(approvalId);
    const caller = this.currentUserId();
    // Separation of duties: the owner signs first; the second signature (for a
    // two-person request) must come from a *different* human. The aggregate
    // refuses a same-human second click, and so does the fake.
    if (approval.required_approvals === 2 && approval.decided_by_user_id !== null) {
      if (caller === approval.decided_by_user_id) {
        throw invalidInput("the second approval must come from a different human");
      }
      if (input.approve) {
        approval.second_approver_user_id = caller;
        approval.status = "approved";
      } else {
        // A refusal after a partial approval ends the control; the first
        // approver's grant stays visible in decided_by_user_id.
        approval.status = "denied";
      }
      approval.reason = input.reason ?? null;
      return this.approvalView(approval);
    }
    approval.decided_by_user_id = caller;
    approval.decided_at = ISO;
    approval.reason = input.reason ?? null;
    if (input.approve) {
      // A one-signature request is approved now; a two-signature request stays
      // pending — one signature is a partial approval, not an approval.
      approval.status = approval.required_approvals === 1 ? "approved" : "pending";
    } else {
      approval.status = "denied";
    }
    return this.approvalView(approval);
  }

  async revokeApprovalRequest(approvalId: string, reason?: string): Promise<ApprovalRequest> {
    this.guard();
    const approval = this.requireOwnedApproval(approvalId);
    // Only a granted-but-unspent approval can be withdrawn. A pending request is
    // denied, not revoked; a spent one is history.
    if (approval.status !== "approved" || approval.consumed_at !== null) {
      throw invalidInput("only an approved, unspent request can be revoked");
    }
    approval.status = "revoked";
    approval.revoked_at = ISO;
    approval.revoked_by_user_id = this.currentUserId();
    approval.revoke_reason = reason ?? null;
    return this.approvalView(approval);
  }

  private agentView(agent: FakeAgent): Agent {
    return {
      id: agent.id,
      display_name: agent.display_name,
      runtime_identity: agent.runtime_identity,
      capabilities: [...agent.capabilities],
      status: agent.status,
      max_token_ttl_seconds: agent.max_token_ttl_seconds,
      version: agent.version,
      created_at: agent.created_at,
      updated_at: agent.updated_at,
      revoked_at: agent.revoked_at,
    };
  }

  private approvalView(approval: FakeApproval): ApprovalRequest {
    // The wire contract does NOT expose required_approvals / second_approver;
    // the fake must not either, or a UI test would rely on a field the real
    // server never sends.
    return {
      id: approval.id,
      agent_id: approval.agent_id,
      capability: approval.capability,
      resource_ref: approval.resource_ref,
      status: approval.status,
      requested_at: approval.requested_at,
      decided_at: approval.decided_at,
      decided_by_user_id: approval.decided_by_user_id,
      reason: approval.reason,
      expires_at: approval.expires_at,
      consumed_at: approval.consumed_at,
      revoked_at: approval.revoked_at,
      revoked_by_user_id: approval.revoked_by_user_id,
      revoke_reason: approval.revoke_reason,
    };
  }

  /** The caller's own agent, or 404 — a non-owner must not learn it exists. */
  private requireOwnedAgent(agentId: string): FakeAgent {
    const agent = this.agents.find((a) => a.id === agentId);
    if (!agent || agent.owner_user_id !== this.currentUserId()) {
      throw notFound();
    }
    return agent;
  }

  private requireOwnedApproval(approvalId: string): FakeApproval {
    const approval = this.approvals.find((a) => a.id === approvalId);
    if (!approval) throw notFound();
    const agent = this.agents.find((a) => a.id === approval.agent_id);
    if (!agent || agent.owner_user_id !== this.currentUserId()) {
      throw notFound();
    }
    return approval;
  }

  /** A pending, unexpired approval the caller may decide, or the right refusal. */
  private requireDecidableApproval(approvalId: string): FakeApproval {
    const approval = this.approvals.find((a) => a.id === approvalId);
    if (!approval) throw notFound();
    const agent = this.agents.find((a) => a.id === approval.agent_id);
    if (!agent) throw notFound();
    const caller = this.currentUserId();
    const isOwner = agent.owner_user_id === caller;
    // A second signatory may act only on a half-signed two-person request, under
    // exactly the rule discovery uses — one predicate, so the inbox can never
    // offer a button the decision path would refuse (and vice versa).
    if (!isOwner && !this.mayCoSign(caller, agent.owner_user_id, approval)) {
      throw notFound();
    }
    if (approval.status !== "pending") {
      throw invalidInput("approval request is already decided");
    }
    return approval;
  }

  async listAuditEvents(organizationId: string, query: AuditQuery = {}): Promise<AuditEventList> {
    this.guard();
    const { membership } = this.requireOrganization(organizationId);
    // A member without `view_audit` is a *known but insufficient* caller: 403,
    // not 404 (ADR-008). A non-member never reaches here — requireOrganization
    // already threw 404.
    if (!this.capabilitiesOf(membership.role).includes("view_audit")) {
      throw forbidden("you do not have permission to view the audit trail");
    }
    const filtered = this.filteredAuditEvents(organizationId, query);
    const total = filtered.length;
    const offset = query.offset ?? 0;
    const limit = query.limit ?? total;
    const page = filtered.slice(offset, offset + limit);
    return { items: page, meta: { total, limit, offset } };
  }

  async exportAuditEvents(
    organizationId: string,
    query: AuditQuery = {},
  ): Promise<AuditExportFile> {
    this.guard();
    const { org, membership } = this.requireOrganization(organizationId);
    // `export_audit` is required and is deliberately NOT implied by `view_audit`
    // (mirrors the server): an auditor who may read the trail is still refused a
    // bulk extract (403). A non-member never reaches here (404 from require).
    if (!this.capabilitiesOf(membership.role).includes("export_audit")) {
      throw forbidden("you do not have permission to export the audit trail");
    }
    const filtered = this.filteredAuditEvents(organizationId, query);
    const truncated = filtered.length > FAKE_AUDIT_EXPORT_CAP;
    const rows = filtered.slice(0, FAKE_AUDIT_EXPORT_CAP);
    const csv = fakeAuditCsv(rows);
    return {
      blob: new Blob([csv], { type: "text/csv;charset=utf-8" }),
      rowCount: rows.length,
      truncated,
      filename: `audit-events-${org.id}.csv`,
    };
  }

  /**
   * Apply the same server-side filters the viewer and export share, newest
   * first. Kept in one place so the list and export paths cannot diverge on which
   * dimensions they honour.
   */
  private filteredAuditEvents(organizationId: string, query: AuditQuery): AuditEvent[] {
    const filtered = this.auditEvents
      .filter((e) => e.organization_id === organizationId)
      .filter((e) => (query.action ? e.action === query.action : true))
      .filter((e) => (query.actor_user_id ? e.actor_user_id === query.actor_user_id : true))
      .filter((e) => (query.resource_type ? e.resource_type === query.resource_type : true))
      .filter((e) => (query.result ? e.result === query.result : true))
      .filter((e) => (query.correlation_id ? e.correlation_id === query.correlation_id : true))
      .filter((e) => (query.since ? e.occurred_at >= query.since : true))
      .filter((e) => (query.until ? e.occurred_at < query.until : true));
    // Newest first; ties broken by insertion order reversed for determinism.
    return filtered.slice().reverse();
  }
}

/**
 * The row cap the real server applies to an export (`MAX_AUDIT_EXPORT_ROWS`).
 * Mirrored so a fake-backed UI test can exercise the truncation notice without
 * seeding ten thousand events.
 */
export const FAKE_AUDIT_EXPORT_CAP = 10000;

/** Minimal CSV serialiser for the fake: header + one line per event. */
function fakeAuditCsv(events: AuditEvent[]): string {
  const header = "occurred_at,action,actor_user_id,resource_type,resource_id,result";
  const escape = (value: string): string =>
    /[",\n\r]/.test(value) ? `"${value.replace(/"/g, '""')}"` : value;
  const lines = events.map((e) =>
    [
      e.occurred_at,
      e.action,
      e.actor_user_id,
      e.resource_type,
      e.resource_id,
      e.result,
    ]
      .map(escape)
      .join(","),
  );
  return [header, ...lines].join("\r\n") + "\r\n";
}

/** Administrative role ranking, mirroring `OrganizationRole.rank`. */
const RANK: Record<OrganizationRole, number> = {
  org_member: 1,
  org_auditor: 2,
  org_security_admin: 3,
  org_admin: 4,
  org_owner: 5,
};

function isAdministrative(role: OrganizationRole): boolean {
  return role === "org_owner" || role === "org_admin";
}
