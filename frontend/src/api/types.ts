/**
 * Wire types mirroring the backend's Pydantic schemas exactly.
 *
 * These describe the JSON on the wire — nothing more. They are derived from the
 * backend's actual `presentation/schemas.py` and OpenAPI document, not invented.
 * Keep them faithful: if the backend changes a field, this file changes.
 *
 * Timestamps are ISO-8601 strings in UTC (e.g. "2026-11-14T16:03:38.315289Z").
 */

/** A user as exposed for sharing (`UserResponse`). */
export interface User {
  id: string;
  email: string;
  display_name: string;
}

/** The authenticated caller (`CurrentUserResponse`). */
export interface CurrentUser extends User {
  status: "active" | "suspended" | "disabled";
}

/** A selectable development demo identity (`DemoIdentityResponse`). */
export type DemoIdentity = User;

/** `GET /api/v1/demo/identities` (`DemoIdentityListResponse`). */
export interface DemoIdentityList {
  enabled: boolean;
  /** The request header that selects an identity, e.g. "X-Demo-User-ID". */
  header: string;
  items: DemoIdentity[];
  meta: PageMeta;
}

/** A note without its content, as returned by the list endpoint. */
export interface NoteSummary {
  id: string;
  owner_id: string;
  title: string;
  version: number;
  folder_id: string | null;
  is_starred: boolean;
  caller_permission: PermissionLevel | null;
  created_at: string;
  updated_at: string;
}

/** A full note, as returned by create/get/update. */
export interface Note extends NoteSummary {
  content: string;
}

/** A folder owned by the current user. */
export interface Folder {
  id: string;
  owner_id: string;
  name: string;
  created_at: string;
  updated_at: string;
}

export type PermissionLevel = "read" | "write";

/** The list scopes the backend understands (`view` query parameter). */
export type NotesView = "all" | "owned" | "shared";

/** Sort keys accepted by `GET /notes?sort=`. */
export type NoteSort =
  | "updated_at"
  | "-updated_at"
  | "created_at"
  | "-created_at"
  | "title"
  | "-title";

/** Query parameters accepted by `GET /api/v1/notes`. */
export interface NoteListQuery {
  q?: string;
  view?: NotesView;
  folder_id?: string | null;
  starred?: boolean;
  sort?: NoteSort;
  limit?: number;
  offset?: number;
}

/** A permission grant (`PermissionResponse`). */
export interface Permission {
  user_id: string;
  permission: PermissionLevel;
  granted_by: string;
  created_at: string;
}

export interface PageMeta {
  total: number;
  limit: number;
  offset: number;
}

export interface NoteList {
  items: NoteSummary[];
  meta: PageMeta;
}

export interface UserList {
  items: User[];
  meta: PageMeta;
}

/** Paging for `GET /users`, whose default window is smaller than a tenant's roster. */
export interface UserListQuery {
  limit?: number;
  offset?: number;
}

export interface PermissionList {
  items: Permission[];
  meta: PageMeta;
}

export interface ShareableTeam extends Team {
  organization_name: string;
}

export interface TeamPermission {
  team_id: string;
  permission: PermissionLevel;
  granted_by: string;
  created_at: string;
}

export interface TeamPermissionList {
  items: TeamPermission[];
  meta: PageMeta;
}

export interface FolderList {
  items: Folder[];
  meta: PageMeta;
}

/** Request body for creating a note. */
export interface NoteCreateInput {
  title: string;
  content: string;
  folder_id?: string | null;
}

/** Request body for updating a note (includes the expected version). */
export interface NoteUpdateInput {
  title: string;
  content: string;
  version: number;
}

/** Request body for moving a note (`null` moves it to the root). */
export interface NoteMoveInput {
  folder_id: string | null;
}

/** Request body for creating/renaming a folder. */
export interface FolderInput {
  name: string;
}

/** Request body for granting/upgrading a permission. */
export interface PermissionGrantInput {
  user_id: string;
  permission: PermissionLevel;
}

// ---------------------------------------------------------------------------
// Organization administration (`/api/v1/organizations/...`).
//
// Mirrors `presentation/schemas.py` exactly. These are the tenant-admin types
// the admin console renders. `caller_role` / `caller_capabilities` are the
// caller's *own* view, computed server-side; the console uses them to decide
// which controls to offer, but the server remains the sole authority.
// ---------------------------------------------------------------------------

export type OrganizationStatus = "active" | "suspended" | "archived";

export type OrganizationRole =
  | "org_owner"
  | "org_admin"
  | "org_security_admin"
  | "org_auditor"
  | "org_member";

/** Administrative capability (`OrgPermission`). The unit the console gates on. */
export type OrgCapability =
  | "view_organization"
  | "manage_organization"
  | "manage_units"
  | "manage_teams"
  | "manage_memberships"
  | "manage_roles"
  | "view_audit"
  | "export_audit"
  | "approve_agent_action";

export type MembershipStatus = "active" | "suspended" | "deprovisioned";

export type UnitStatus = "active" | "archived";

export type TeamStatus = "active" | "archived";

export type OrgUnitType = "division" | "department" | "branch" | "program";

/** `OrganizationResponse`. */
export interface Organization {
  id: string;
  slug: string;
  name: string;
  status: OrganizationStatus;
  version: number;
  created_at: string;
  updated_at: string;
  /** The caller's own role in this organization (never another member's). */
  caller_role: OrganizationRole;
  /** The caller's own capabilities, derived from `caller_role` server-side. */
  caller_capabilities: OrgCapability[];
}

export interface OrganizationList {
  items: Organization[];
  meta: PageMeta;
}

/** `OrganizationUnitResponse`. */
export interface OrgUnit {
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

export interface OrgUnitList {
  items: OrgUnit[];
  meta: PageMeta;
}

/** Request body for creating a unit. `parent_id` null places it at the root. */
export interface OrgUnitCreateInput {
  name: string;
  slug: string;
  unit_type: OrgUnitType;
  parent_id?: string | null;
}

/** Request body for re-parenting a unit. `parent_id` null promotes it to root. */
export interface OrgUnitMoveInput {
  parent_id: string | null;
}

/**
 * Request body for renaming a unit. The slug is the stable handle and is
 * deliberately absent: a rename cannot repoint links or lookups.
 */
export interface OrgUnitRenameInput {
  name: string;
}

/** `TeamResponse`. */
export interface Team {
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

export interface TeamList {
  items: Team[];
  meta: PageMeta;
}

/** Request body for creating a team inside a unit. */
export interface TeamCreateInput {
  unit_id: string;
  name: string;
  slug: string;
  parent_team_id?: string | null;
}

/** Request body for renaming a team; the slug stays as the stable handle. */
export interface TeamRenameInput {
  name: string;
}

/** `MembershipResponse`. */
export interface Membership {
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

export interface MembershipList {
  items: Membership[];
  meta: PageMeta;
}

/** Request body for changing a member's organization role. */
export interface MemberRoleChangeInput {
  role: OrganizationRole;
}

/** Request body for setting or clearing a member's reporting line. */
export interface MemberManagerChangeInput {
  /** The manager's user id, or `null` to remove the reporting line. */
  manager_user_id: string | null;
}

/**
 * Request body for inviting an existing user into the organization
 * (`MemberInviteRequest`).
 *
 * This adds a *user who already exists* on the platform; it does not create an
 * account or send mail. The server refuses a role above the caller's own, a
 * user who is already a member, and a manager who is not a member.
 */
export interface MemberInviteInput {
  user_id: string;
  role: OrganizationRole;
  manager_user_id?: string | null;
  title?: string | null;
}

/** The server's `MAX_TITLE_FIELD_LENGTH` for a membership title. */
export const MEMBER_TITLE_MAX_LENGTH = 120;

/** A person's role inside one team (`domain/organization/value_objects.py::TeamRole`). */
export type TeamRole = "team_lead" | "team_member";

/**
 * A person's membership in one team (`TeamMembershipResponse`).
 *
 * `status` reuses the organization `MembershipStatus`: team membership removal
 * is a soft delete, and only `active` rows appear on a team roster.
 */
export interface TeamMembership {
  id: string;
  team_id: string;
  user_id: string;
  role: TeamRole;
  status: MembershipStatus;
  created_at: string;
  updated_at: string;
}

export interface TeamMembershipList {
  items: TeamMembership[];
  meta: PageMeta;
}

/** Request body for adding an existing organization member to a team. */
export interface TeamMemberAddInput {
  user_id: string;
  /** Defaults to `team_member` server-side when omitted. */
  role?: TeamRole;
}

/**
 * An external IdP login linked to a member (`ExternalIdentityResponse`).
 *
 * The local account is implied by the URL it was read from, so the wire omits
 * `user_id`. A link *is* login authority: whoever controls this subject at this
 * provider becomes that user, which is why only `manage_memberships` holders
 * may read or change them.
 */
export interface ExternalIdentity {
  id: string;
  provider: string;
  subject: string;
  created_at: string;
}

/** `GET /organizations/{org}/members/{user}/identities` (no paging on this route). */
export interface ExternalIdentityList {
  items: ExternalIdentity[];
}

/** Request body for linking an IdP identity (`ExternalIdentityLinkRequest`). */
export interface ExternalIdentityLinkInput {
  provider: string;
  subject: string;
}

/**
 * Request body for associating a CAC with a member (`CacIdentityLinkRequest`).
 *
 * The EDIPI is sent once, at the administrative boundary, and is never returned
 * by the API: the stored subject is an opaque, deployment-peppered hash.
 */
export interface CacIdentityLinkInput {
  edipi: string;
}

/** `GET /api/v1/auth/methods` (`LoginMethodsResponse`). */
export interface AuthMethods {
  /** Whether the deployment accepts a CAC assertion from a trusted ingress. */
  cac_enabled: boolean;
  /** Whether browser OIDC login is configured. */
  oidc_login_enabled: boolean;
  /** Whether the development identity selector is available. */
  demo_enabled: boolean;
}

/**
 * Result of unlinking. `sessions_revoked` is reported rather than assumed, so an
 * operator can see that a live login actually stopped.
 */
export interface UnlinkExternalIdentityResult {
  sessions_revoked: number;
}

/**
 * A discrete administrative mutation recorded in the audit trail.
 *
 * Mirrors `domain/organization/audit.py::AuditAction`. Dotted
 * `resource.verb` strings, so a filter reads the same here, in the API and in
 * a log line.
 */
export type AuditAction =
  | "organization.created"
  | "organization.updated"
  | "unit.created"
  | "unit.moved"
  | "unit.renamed"
  | "team.created"
  | "team.renamed"
  | "team_member.added"
  | "team_member.removed"
  | "member.invited"
  | "member.role_changed"
  | "member.manager_changed"
  | "member.suspended"
  | "member.reactivated"
  | "member.deprovisioned"
  | "audit.exported";

/**
 * The outcome of the mutation. Every event a use case emits today is
 * `success`; `denied` is modelled server-side for a future policy that records
 * refusals and is allowed by the column check but nothing writes it yet.
 */
export type AuditResult = "success" | "denied";

/** `AuditEventResponse`. One immutable administrative action in an org. */
export interface AuditEvent {
  id: string;
  organization_id: string;
  /** The user who performed the action (the caller, never a request-body id). */
  actor_user_id: string;
  action: AuditAction;
  resource_type: string;
  resource_id: string;
  result: AuditResult;
  /** ISO 8601 instant the event was recorded. */
  occurred_at: string;
  /** Ties several events from one request together, when the caller supplied one. */
  correlation_id: string | null;
  /** Action-specific detail (e.g. a previous role). Never note content. */
  metadata: Record<string, string>;
}

export interface AuditEventList {
  items: AuditEvent[];
  meta: PageMeta;
}

/**
 * A freshly exported audit-trail CSV, held in memory as `blob` for the caller to
 * turn into a download. The server sends the row count and truncation flag as
 * headers rather than in the body, because the body *is* the CSV file — so the
 * UI has to surface them as a warning instead of parsing them out of the data.
 */
export interface AuditExportFile {
  blob: Blob;
  /** Rows actually written to the file (capped at the server's export limit). */
  rowCount: number;
  /** `true` when the trail was larger than the cap: the file is the newest slice. */
  truncated: boolean;
  /** The server's `Content-Disposition` filename, when present. */
  filename: string | null;
}

/**
 * Server-side filter for one audit-trail read. An unset field means "do not
 * filter"; that is deliberately different from an empty string.
 */
export interface AuditQuery {
  action?: AuditAction;
  actor_user_id?: string;
  resource_type?: string;
  result?: AuditResult;
  correlation_id?: string;
  /** ISO 8601; only events at or after this instant (inclusive). */
  since?: string;
  /** ISO 8601; only events strictly before this instant. */
  until?: string;
  limit?: number;
  offset?: number;
}

// -- agents & approvals ----------------------------------------------------
//
// Agents are personal: every agent is owned by the authenticated caller, and the
// server scopes every agent route that way (a non-owner gets 404, not 403, so an
// agent or approval id cannot be used to probe for someone else's). This UI is an
// *owner's* console, not org-scoped administration.

/**
 * A discrete thing an agent may do. Mirrors the server's `Capability` enum; the
 * set is deliberately enumerated rather than a generic "CRUD" grant so
 * authorization and audit can name the operation.
 */
export type AgentCapability =
  | "search_notes"
  | "read_note"
  | "create_note"
  | "update_note"
  | "append_to_note"
  | "list_shared_notes"
  | "list_teams"
  | "share_note"
  | "revoke_share"
  | "delete_note"
  | "org_search";

/**
 * Capabilities that require an explicit human approval before use (mirrors the
 * server's `SENSITIVE_CAPABILITIES`). Duplicated here only so the UI can label a
 * request; the server remains the enforcement point and refuses an approval
 * request for a non-sensitive capability.
 */
export const SENSITIVE_AGENT_CAPABILITIES: readonly AgentCapability[] = [
  "share_note",
  "revoke_share",
  "delete_note",
  "org_search",
];

export type AgentStatus = "active" | "revoked";

/** An agent as its owner sees it. The capability set is a ceiling, not a grant. */
export interface Agent {
  id: string;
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

export interface AgentList {
  items: Agent[];
  meta: PageMeta;
}

export type ApprovalStatus = "pending" | "approved" | "denied" | "revoked" | "expired";

/**
 * One human approval request for a sensitive agent action.
 *
 * The response does not expose `required_approvals`. A two-person request the
 * owner has already signed still reads `status: "pending"` with
 * `decided_by_user_id` set and no `second_approver_user_id`, so the UI derives
 * "awaiting a second signature" from those fields rather than guessing.
 */
export interface ApprovalRequest {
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
}

export interface ApprovalRequestList {
  items: ApprovalRequest[];
  meta: PageMeta;
}

export interface ApprovalDecisionInput {
  approve: boolean;
  reason?: string;
}

export interface ApprovalRequestOpenInput {
  capability: AgentCapability;
  resource_ref: string;
}

// -- Ask Bluestaq ---------------------------------------------------------
//
// Mirrors `presentation/schemas.py`'s Ask models. Two things here are load
// bearing rather than decorative:
//
//  * `AskCitation.source_id` refers to an `AskSource.id` in the *same* answer,
//    not to a note. The note is `AskSource.note_id`, and that is what the UI
//    opens through `getNote` — so a citation never becomes a read path that
//    bypasses authorization.
//  * `AskProvider` describes what a judgment service *did* for this answer,
//    while `AskProviderStatus` describes what the deployment *would* do. They
//    are separate types because conflating them lets a status page imply that a
//    judgment was applied when none was requested.

/** A claim-to-passage link. `source_id` indexes the answer's own `sources`. */
export interface AskCitation {
  source_id: string;
  quote: string;
}

/** One prioritised item, with the uncertainty that qualifies it. */
export interface AskFinding {
  priority: number;
  /** A theme key from the backend's catalogue (e.g. "observability"). */
  topic: string;
  title: string;
  summary: string;
  /** "open" | "in_progress" | "resolved" | "unknown" as recorded in the notes. */
  status: string;
  /** 0..1, computed from how much evidence supports the item. */
  confidence: number;
  rationale: string;
  citations: AskCitation[];
  caveats: string[];
}

/** A note passage the answer used, with the provenance needed to check it. */
export interface AskSource {
  /** Opaque id local to this answer ("s1", "s2", ...). Cited by `AskCitation`. */
  id: string;
  /** The id `getNote` accepts. Opening it re-checks authorization. */
  note_id: string;
  title: string;
  owner_display_name: string;
  updated_at: string;
  section: string | null;
  excerpt: string;
  topic: string;
}

/** Which judgment service was asked for this answer, and what it contributed. */
export interface AskProvider {
  name: string;
  mode: string;
  model: string | null;
  enabled: boolean;
  /** "disabled" | "advisory" — advisory means it may rank, never decide. */
  advisory: string;
  scope: string;
  decided_count: number;
  abstained_count: number;
  abstention_reasons: string[];
  is_live: boolean;
}

/** Operational facts about one turn. No note content appears in any field. */
export interface AskDiagnostics {
  correlation_id: string;
  turn: number;
  history_turns: number;
  candidate_count: number;
  authorized_count: number;
  evidence_count: number;
  citation_count: number;
  retrieval_ms: number;
  advisory_ms: number;
  composition_ms: number;
  total_ms: number;
  scan_truncated: boolean;
  composition_fallback: boolean;
  /** Which composer wrote the prose: deterministic, or the wired adapter. */
  composer: string;
}

/** A complete turn. */
export interface AskAnswer {
  conversation_id: string;
  turn: number;
  question: string;
  mode: string;
  headline: string;
  findings: AskFinding[];
  sources: AskSource[];
  caveats: string[];
  provider: AskProvider;
  diagnostics: AskDiagnostics;
}

/** How this deployment is configured to judge, before any question is asked. */
export interface AskProviderStatus {
  name: string;
  mode: string;
  model: string | null;
  judgment_enabled: boolean;
  scope: string;
  is_live: boolean;
}

/** `GET /api/v1/ask/status`. */
export interface AskStatus {
  enabled: boolean;
  provider: AskProviderStatus;
  suggested_questions: string[];
  max_question_length: number;
  max_history_turns: number;
}

/**
 * One turn's request body.
 *
 * There is no user, owner or permission field: the caller is whoever the request
 * authenticated as, and the server ignores anything else it might be sent.
 */
export interface AskInput {
  question: string;
  /** Echoed from the previous answer; a label, not a credential. */
  conversation_id?: string | null;
  /** Prior questions, oldest first. Their wording widens retrieval; nothing more. */
  history?: string[];
}


/**
 * `POST /api/v1/decisioning/notes/{id}/review` (`NoteJudgmentResponse`).
 *
 * An advisory opinion about one note the caller can read. `advisory_only` is
 * always true: nothing here grants access or changes the note. `state` is the
 * approved context the provider was shown, echoed back so a reviewer can see
 * exactly what left the process.
 */
export interface NoteJudgment {
  note_id: string;
  note_version: number;
  question: string;
  prompt: string;
  advisory_only: boolean;
  provider_name: string;
  model: string | null;
  enabled: boolean;
  outcome: string;
  accepted: boolean;
  confidence: number;
  threshold: number;
  score: number | null;
  choice: string | null;
  probabilities: [string, number][];
  abstention_reason: string | null;
  explanation: string;
  context_hash: string;
  latency_ms: number;
  scope: string;
  state: string;
  state_fields: string[];
  excluded_context_fields: string[];
  over_cap_context_fields: string[];
  /** The excerpt was cut at the disclosure cap, so the opinion is about a passage. */
  excerpt_truncated: boolean;
  /** The adapter kind (`stub`, `http`, `mcp`, `systemone`). */
  provider_mode: string;
  /** Whether the review assembled more than the anchor note. */
  multi_note: boolean;
  /** The anchor and the other sources actually included; empty in single-note mode. */
  anchor: ContextSource | null;
  sources: ContextSource[];
  context_truncated: boolean;
}

/** The questions a note review may ask (mirrors the backend's closed set). */
export type NoteJudgmentQuestion = "sharing_risk_category" | "scrutiny_required";

/**
 * The organization around one note, already filtered to what the caller may
 * read. A related note is navigable through the normal note route, which
 * re-checks authorization; the association itself grants nothing.
 */
export interface NoteContext {
  note_id: string;
  projects: ProjectSummary[];
  teams: TeamSummary[];
  labels: LabelSummary[];
  related: RelatedNote[];
  is_historical: boolean;
}

export interface ProjectSummary {
  id: string;
  name: string;
  slug: string;
  description: string;
  status: string;
}

export interface TeamSummary {
  id: string;
  name: string;
  slug: string;
}

export interface LabelSummary {
  id: string;
  name: string;
  slug: string;
}

export interface RelatedNote {
  note_id: string;
  title: string;
  relationship: string;
  direction: "outgoing" | "incoming";
  updated_at: string;
  historical: boolean;
  caller_permission: PermissionLevel | null;
}

/** One note actually included in a judgment context, with safe provenance. */
export interface ContextSource {
  note_id: string;
  title: string;
  updated_at: string;
  reasons: string[];
  historical: boolean;
  excerpt_included: boolean;
  excerpt_truncated: boolean;
}

export interface TeamPermissionGrantInput {
  team_id: string;
  permission: PermissionLevel;
}
