# API Reference

Base path: `/api/v1`. All request and response bodies are JSON. Interactive
documentation is served at `/docs` (Swagger UI) and the schema at
`/openapi.json`.

## Authentication

Every `/api/v1` data endpoint requires authentication.

- **Development/testing:** send the seeded user's id in the `X-Demo-User-ID`
  header. This is **development-only** and is refused when
  `ENVIRONMENT=production`.
- **Production:** send `Authorization: Bearer <jwt>` (OIDC; see
  `docs/SECURITY.md`).
- **Browser sessions:** OIDC authorization-code + PKCE and CAC/PKI logins both
  set the same `notes_session` cookie. Send it back with `credentials: include`.
  See `docs/CAC_AUTHENTICATION.md` for the CAC trust model.

Missing or invalid credentials → `401` with `WWW-Authenticate: Bearer`.

**Unauthenticated exceptions:** `GET /api/v1/auth/methods` (login capability
discovery), `GET /api/v1/demo/identities` (development demo discovery),
`GET /api/v1/auth/login` and `GET /api/v1/auth/callback` (OIDC entry points),
`GET /api/v1/auth/cac/login` (trusted-ingress CAC entry point), and the health
probes. These are login/bootstrap surfaces, not data endpoints.

**Exception — the tool gateway** (`/api/v1/agents/tools/*`) is agent-facing: it
accepts only `Authorization: Bearer <agent token>` and deliberately ignores
`X-Demo-User-ID`. See [Tool gateway](#tool-gateway-agents).

### `GET /api/v1/auth/methods`

Unauthenticated capability discovery for the login page.

**200**
```json
{
  "cac_enabled": true,
  "oidc_login_enabled": false,
  "demo_enabled": false
}
```

### `GET /api/v1/auth/cac/login`

Completes a CAC login from the certificate assertion a trusted ingress
forwarded, then sets the session cookie and redirects to `/`. Returns `404` when
CAC is not enabled. This route is for the ingress, not for direct browser
`fetch` calls: certificate selection and PIN entry happen during the TLS
handshake.

## Error envelope

Every failure uses the same shape:

```json
{
  "error": {
    "code": "not_found",
    "message": "note not found",
    "details": null
  },
  "request_id": "b3f1c2..."
}
```

`details` is populated only for request-validation errors (a list of
`{loc, msg, type}`).

### Status codes

| Status | When |
|---|---|
| `200` | Successful retrieval/update |
| `201` | Successful creation (note, permission) |
| `204` | Successful deletion (note, permission) |
| `400` | Malformed request (e.g. invalid `Content-Length`) |
| `401` | Missing/invalid authentication |
| `403` | Authenticated and can read, but not permitted to act |
| `404` | Resource not found **or** not readable by the caller |
| `409` | Optimistic-concurrency conflict |
| `413` | Request body too large |
| `422` | Request validation failure |
| `429` | Rate limit exceeded (`Retry-After` header) |
| `500` | Unexpected server error (details not leaked) |

`code` values: `unauthenticated`, `forbidden`, `not_found`, `conflict`,
`invalid_input`, `validation_error`, `rate_limited`, `payload_too_large`,
`internal_error`.

## Common headers

- `X-Request-ID` — correlation id, echoed on every response (inbound value
  honoured if well-formed).
- `Retry-After` — present on `429`.
- `WWW-Authenticate: Bearer` — present on `401`.

---

## Identity

### `GET /api/v1/me`

Resolve the authenticated caller.

**200**
```json
{
  "id": "11111111-1111-1111-1111-111111111111",
  "email": "alice@example.com",
  "display_name": "Alice Anderson",
  "status": "active"
}
```

`404` if the principal no longer maps to an active user.

---

## Users

### `GET /api/v1/users`

List users available for sharing. Returns only sharing-relevant fields.

Query: `limit` (1–100, default 20), `offset` (≥ 0, default 0).

**200**
```json
{
  "items": [
    { "id": "11111111-...", "email": "alice@example.com", "display_name": "Alice Anderson" }
  ],
  "meta": { "total": 4, "limit": 20, "offset": 0 }
}
```

---

## Notes

### `GET /api/v1/notes`

List notes the caller owns or has been granted access to (de-duplicated), or a
filtered view of them.

Query parameters:

| Param | Values | Meaning |
|---|---|---|
| `limit` | 1–100 (default 20) | Page size |
| `offset` | ≥ 0 (default 0) | Page offset |
| `sort` | `updated_at` \| `-updated_at` \| `created_at` \| `-created_at` \| `title` \| `-title` (default `-updated_at`) | Ordering; `-` = descending; unknown falls back to the default |
| `q` | free text | Case-insensitive match against title **or** content |
| `view` | `all` \| `owned` \| `shared` | All readable / owned by caller / shared *with* caller |
| `folder_id` | uuid | Only notes in that folder (must be a folder the caller owns) |
| `starred` | `true` | Only the caller's starred notes |

Search and filtering are applied to the caller's **authorized** set, so an
unauthorized note can never be returned even if it matches `q`.

**200** — items are summaries (no `content`):
```json
{
  "items": [
    {
      "id": "…", "owner_id": "…", "title": "…", "version": 1,
      "folder_id": "… | null",
      "is_starred": false,
      "caller_permission": "read | write | null",
      "created_at": "2026-11-14T15:53:25.351155Z",
      "updated_at": "2026-11-14T15:53:25.351160Z"
    }
  ],
  "meta": { "total": 1, "limit": 20, "offset": 0 }
}
```

`is_starred` and `caller_permission` are the **caller's own** values;
`caller_permission` is `"write"` for the owner and `null` only if the caller
cannot read the note (in which case it would not be listed).

### `POST /api/v1/notes`

Create a note owned by the caller. Ownership is taken from the principal, never
from the body.

Request:
```json
{ "title": "Meeting notes", "content": "<p>…</p>", "folder_id": "… | null" }
```
`title` is required, 1–200 chars, non-blank. `content` is optional sanitised HTML
(≤ 64 KiB; see [rich text](#rich-text-content)). `folder_id` is optional and must
be a folder the caller owns (`422` otherwise). Unknown fields are rejected
(`422`).

**201** — the created note (full representation).

### `GET /api/v1/notes/{note_id}`

Retrieve one note. `note_id` must be a UUID (`422` otherwise).

**200** — the note (full representation):
```json
{
  "id": "…", "owner_id": "…", "title": "…", "content": "<h1>…</h1>",
  "version": 2,
  "folder_id": "… | null",
  "is_starred": false,
  "caller_permission": "read | write | null",
  "created_at": "…Z", "updated_at": "…Z"
}
```
`404` if it does not exist or the caller cannot read it.

### `PUT /api/v1/notes/{note_id}`

Update title/content with optimistic concurrency control.

Request:
```json
{ "title": "…", "content": "<p>…</p>", "version": 2 }
```
`version` is the version the client last read and is **required** (`≥ 1`).

**200** — the updated note (version incremented).
`403` if the caller can read but not update (e.g. READ collaborator).
`404` if not readable.
`409` if `version` is stale.

### `PATCH /api/v1/notes/{note_id}/folder`

Move a note into a folder, or back to the root. **Owner only** — a WRITE
collaborator may edit content but not reorganise the owner's drive.

Request:
```json
{ "folder_id": "uuid | null" }
```
`null` moves the note to the root. A non-null `folder_id` must be a folder the
caller owns.

**200** — the updated note. `403` if the caller can read but is not the owner.
`404` if not readable. `422` if `folder_id` is not a folder the caller owns.
Moving a note does **not** change its owner or its sharing permissions.

### `PUT /api/v1/notes/{note_id}/star`

Star the note **for the caller** (per-user). Idempotent.

**200** — the updated note with `is_starred: true`. `404` if not readable.

### `DELETE /api/v1/notes/{note_id}/star`

Unstar the note for the caller. Idempotent.

**200** — the updated note with `is_starred: false`. `404` if not readable.

### `DELETE /api/v1/notes/{note_id}`

Delete a note. **Owner only.**

**204** on success. `403` if the caller can read but is not the owner
(e.g. a WRITE collaborator). `404` if not readable.

---

## Folders

Folders are flat and owner-scoped. They organise a user's own notes; they are
never a sharing boundary, and a folder never grants access to the notes inside
it.

### `GET /api/v1/folders`

List the caller's folders.

**200**:
```json
{
  "items": [
    { "id": "…", "owner_id": "…", "name": "Project Alpha",
      "created_at": "…Z", "updated_at": "…Z" }
  ],
  "meta": { "total": 1, "limit": 20, "offset": 0 }
}
```

### `POST /api/v1/folders`

Create a folder owned by the caller.

Request:
```json
{ "name": "Project Alpha" }
```
`name` is required, 1–100 chars, non-blank. Names are unique **per owner**.

**201** — the created folder. `409` if the caller already has a folder with that
name.

### `PATCH /api/v1/folders/{folder_id}`

Rename a folder. **Owner only.**

Request:
```json
{ "name": "Project Beta" }
```
**200** — the updated folder. `404` if it does not exist or the caller is not the
owner. `409` on a duplicate name.

### `DELETE /api/v1/folders/{folder_id}`

Delete a folder. **Owner only.** Notes inside are **not deleted** — they are
moved to the root (`folder_id` becomes `null`).

**204** on success. `404` if it does not exist or the caller is not the owner.

---

## Rich text content

Note `content` is a **sanitised HTML fragment**. The frontend editor (TipTap)
produces this HTML, but the backend never trusts it:

- Content is sanitised with `nh3` **in the domain** (`NoteContent`), on write
  **and** on read. Plain-text content from before this feature is valid HTML and
  is preserved unchanged (no migration was needed).
- Allowed tags: `p`, `br`, `hr`, `h1`–`h3`, `strong`, `b`, `em`, `i`, `u`, `s`,
  `ul`, `ol`, `li`, `blockquote`, `code`, `pre`, `a[href]`.
- Removed: `<script>`, `<style>`, `<iframe>`, all event-handler attributes
  (`onclick`, `onerror`, …), and `javascript:`/`data:` URLs.
- Safe external links gain `rel="noopener noreferrer"`.

Example round-trip:

```json
{ "title": "Plan", "content": "<h1>Q4</h1><p><strong>bold</strong></p><ul><li>one</li></ul>" }
```

Submitting `<script>alert(1)</script><p>ok</p>` stores and returns `<p>ok</p>`.

---

## Organizations and teams

The organization is the **tenant boundary**. Units and teams form trees inside
it, and people reach the tenant through memberships. None of these
administration endpoints grants access to note *content*: an organization admin
can restructure the org chart without thereby reading a colleague's private
note. Content authorization stays with the note policy (see
[Permissions](#permissions)).

All paths are under `/api/v1`. Organization-scoped endpoints require an active
membership, except `POST /organizations`, which any authenticated caller may use.
Mutating team endpoints additionally require the caller to hold `manage_teams`
in the organization; read-only team endpoints require an active membership.

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/organizations` | Organizations the caller actively belongs to |
| `POST` | `/organizations` | Create an organization (caller becomes owner) |
| `GET` | `/organizations/{organization_id}` | One organization |
| `PATCH` | `/organizations/{organization_id}` | Rename or change `status` (`active`/`suspended`/`archived`); optimistic `version` |
| `GET` | `/organizations/{organization_id}/units` | List units |
| `POST` | `/organizations/{organization_id}/units` | Create a unit |
| `PATCH` | `/organizations/{organization_id}/units/{unit_id}/parent` | Re-parent a unit (`null` promotes it to root) |
| `GET` | `/organizations/{organization_id}/teams` | List teams |
| `POST` | `/organizations/{organization_id}/teams` | Create a team (must belong to a unit) |
| `GET` | `/organizations/{organization_id}/members` | Paged member roster |
| `POST` | `/organizations/{organization_id}/members` | Add an existing user as a member |
| `PATCH` | `/organizations/{organization_id}/members/{membership_id}/role` | Change an org role |
| `PATCH` | `/organizations/{organization_id}/members/{membership_id}/manager` | Set/clear the reporting line |
| `GET` | `/organizations/{organization_id}/members/{user_id}/identities` | Linked IdP identities |
| `POST` | `/organizations/{organization_id}/members/{user_id}/identities` | Link an IdP identity |
| `DELETE` | `/organizations/{organization_id}/members/{user_id}/identities/{identity_id}` | Unlink an IdP identity |
| `POST` | `/organizations/{organization_id}/members/{membership_id}/suspend` | Suspend a member (removes all authority) |
| `POST` | `/organizations/{organization_id}/members/{membership_id}/reactivate` | Reactivate a suspended member |
| `POST` | `/organizations/{organization_id}/members/{membership_id}/deprovision` | Terminal offboarding |
| `GET` | `/organizations/{organization_id}/teams/{team_id}/members` | List a team's members |
| `POST` | `/organizations/{organization_id}/teams/{team_id}/members` | Add an org member to a team |
| `DELETE` | `/organizations/{organization_id}/teams/{team_id}/members/{user_id}` | Remove a person from a team |

Authorization rules that are easy to get wrong:

- **Membership is not a grant.** Being an organization member or a team member
  (including a team lead) never grants note access. Only an explicit
  `POST /notes/{id}/permissions/teams` grant does.
- **Live evaluation.** Team-derived access is recomputed on every request from
  *current* active team membership and *current* active organization
  membership. Removing or suspending a member, archiving a team, or
  suspending/archiving the organization removes access immediately.
- **Tenant match.** A team grant only applies to notes bound to the same
  organization. Cross-tenant grants are rejected with `422`.
- **No content authority from admin roles.** Organization owner/admin status
  does not bypass the note-content policy.

## Permissions

All permission endpoints are **owner-only**.

### `GET /api/v1/notes/{note_id}/permissions`

List collaborators on a note.

**200**
```json
{
  "items": [
    {
      "user_id": "22222222-…", "permission": "read",
      "granted_by": "11111111-…", "created_at": "…Z"
    }
  ],
  "meta": { "total": 1, "limit": 1, "offset": 0 }
}
```
`403` if the caller can read but is not the owner. `404` if not readable.

### `POST /api/v1/notes/{note_id}/permissions`

Grant or upgrade a collaborator's access. Re-sharing an existing collaborator at
a higher level upgrades the grant in place.

Request:
```json
{ "user_id": "22222222-…", "permission": "read" }
```
`permission` ∈ `read` | `write` (case-insensitive on input).

**201** — the grant:
```json
{ "user_id": "…", "permission": "read", "granted_by": "…", "created_at": "…Z" }
```
`403` if not the owner. `404` if the note is not readable.
`422` if the target user does not exist or is inactive, or if the target is the
owner.

### `DELETE /api/v1/notes/{note_id}/permissions/{user_id}`

Revoke a collaborator's access.

**204** on success. `404` if no such grant exists or the note is not readable.
`403` if the caller can read but is not the owner.

### `GET /api/v1/notes/{note_id}/permissions/teams`

List explicit team grants. Owner only.

**200** — the standard paginated envelope:
```json
{
  "items": [
    { "team_id": "…", "permission": "read", "granted_by": "…", "created_at": "…" }
  ],
  "meta": { "total": 1, "limit": 1, "offset": 0 }
}
```
An empty `items` array means no team grants. The envelope shape matches the direct-user permission listing and the frontend API contract.

### `POST /api/v1/notes/{note_id}/permissions/teams`

Grant or update a team's access. Owner only.

Request:
```json
{ "team_id": "…", "permission": "read" }
```

**201** — the team grant. `permission` is `read` or `write` (case-insensitive). The target team and organization must be active, and the note owner must be an active member of that organization. The first team grant binds the note to that organization; later team grants must target the same organization. Binding a note to an organization does not itself grant access.

### `DELETE /api/v1/notes/{note_id}/permissions/teams/{team_id}`

Revoke a team's grant.

**204** on success. `404` if no such grant exists or the note is not readable. `403` if the caller can read but is not the owner.

Team-derived access is evaluated from current active team membership and active organization membership on every request. Removing or suspending a member, archiving the team, or suspending/archiving the organization removes team-derived access immediately. Team membership alone never grants note access. READ allows reading only; WRITE allows reading and updating content, but not deletion, moving, or permission management.

---

## Organization audit trail

### `GET /api/v1/organizations/{organization_id}/audit-events`

Read a filtered, paged slice of the organization's administrative audit trail —
who changed what, when. Every administrative mutation (organization create/update,
unit create/move, team create, member invite/role/manager/suspend/reactivate/
deprovision, team-member add/remove) appends one event in the mutation's own
transaction. Gated on the `view_audit` capability (Auditor and Security-admin
hold it).

Query parameters (all optional; an unset one does not filter):

- `action` — one `AuditAction`, e.g. `member.role_changed`.
- `actor_user_id` — only events performed by this user.
- `resource_type` — only events touching this resource kind.
- `result` — `success` or `denied` (nothing writes `denied` yet).
- `correlation_id` — only events sharing this `X-Correlation-ID`.
- `since` — inclusive lower bound on `occurred_at`.
- `until` — **exclusive** upper bound, so adjacent windows do not double-count
  the boundary event.
- `limit` (`1..200`, default 50) and `offset` (`>= 0`).

Newest first. `meta.total` is the size of the **filtered** set, not `len(items)`,
so a caller can tell a complete trail from a capped page.

**200** with `{ "items": [...], "meta": { "total", "limit", "offset" } }`. Each
item carries `id`, `organization_id`, `actor_user_id`, `action`, `resource_type`,
`resource_id`, `result`, `occurred_at`, `correlation_id`, and a `metadata` object
of action-specific detail (never note content).

`404` if the caller is not a member (no tenant enumeration); `403` if the caller
is a member without `view_audit`. See `docs/ADR/ADR-019`.

### `GET /api/v1/organizations/{organization_id}/audit-events/export`

Download the same filtered trail as a CSV file (RFC 4180, UTF-8, CRLF line
endings, one header row). Accepts the same query parameters as the JSON viewer,
minus `limit`/`offset`: an export is the whole filtered set, not a page.

Gated on the **`export_audit`** capability, which is deliberately **not** implied
by `view_audit`. An auditor may read the trail on screen but may not pull a bulk
extract out of the system; only an owner or admin holds `export_audit`. The
ADR-008 refusal split is unchanged: a non-member gets `404`, a member without the
capability gets `403`.

**200** with `Content-Type: text/csv` and
`Content-Disposition: attachment; filename="audit-events-{organization_id}.csv"`.

Two response headers make truncation explicit rather than silent:

- `X-Audit-Export-Truncated` — `true` when the filtered trail exceeded the cap.
- `X-Audit-Export-Rows` — the number of data rows written.

The export is capped at `MAX_AUDIT_EXPORT_ROWS` (10,000). Over the cap the caller
receives the **newest** slice and a `true` truncation header; they are never told
a partial file is complete.

Cells are serialised by `domain/organization/audit_export.py`. Any cell beginning
with `=`, `+`, `-`, `@`, tab, or CR is prefixed with a single quote so a
spreadsheet opening the file cannot execute it as a formula (CSV formula
injection). Fields are quoted per RFC 4180, so commas, quotes, and newlines
inside `metadata` survive as one field.

Exporting is itself audited: the call appends one `audit.exported` event carrying
the filter used and the row count, so taking data out is as traceable as changing
it. That event is not included in its own export body.

---

## Tool gateway (agents)

Agent-only surface. It is the HTTP edge over the same governed use case that
application code calls, so audience, revocation, capability, approval, and audit
are enforced in exactly one place — this router adds no decisions of its own.

### `POST /api/v1/agents/tools/invoke`

**Authentication:** `Authorization: Bearer <agent token>` only. The
`X-Demo-User-ID` header is **ignored** here, so holding a demo user id is not
authority to invoke a tool. Missing or malformed credentials → `401`.

The token must have been minted for `TokenAudience.TOOL_GATEWAY`. A Notes-API
token presented here is refused with `403` even though it is otherwise valid.

**Request**

```json
{
  "tool": "read_note",
  "arguments": {"note_id": "b1f2..."},
  "idempotency_key": "run-42-step-7"
}
```

`idempotency_key` is required: a retry with the same key replays the recorded
outcome (`replayed: true`) instead of repeating the side effect. Reusing a key
with *different* arguments is a `409`, never a silent overwrite.

**Response — 200**

```json
{
  "id": "0d9c...",
  "tool": "read_note",
  "capability": "read_note",
  "status": "succeeded",
  "resource_ref": "note:b1f2...",
  "idempotency_key": "run-42-step-7",
  "invoked_at": "2026-11-25T02:40:11Z",
  "completed_at": "2026-11-25T02:40:11Z",
  "outcome": null,
  "replayed": false,
  "output": {"note": {"id": "b1f2...", "title": "..."}}
}
```

**Refusals** are audited and return a status, not a `500`:

| Status | When |
|---|---|
| `401` | No or malformed bearer token |
| `403` | Token audience is not the tool gateway; capability not granted; delegation revoked or attenuated below the tool |
| `409` | `idempotency_key` reused with different arguments |
| `422` | Unknown tool name, or arguments failing the tool's schema |

`output` is empty for a refusal; `outcome` carries the reason. The agent token is
never echoed in any response.

---

## Ask Bluestaq

Answers a question from the notes the caller can already read, and cites the
passage behind every claim. Design and security model: `docs/ASK_BLUESTAQ.md`.

The split between the two endpoints is the security story: `status` reads
settings and nothing else, and `POST /ask` takes no identity, owner, or
permission from the body — the caller is the authenticated principal, and every
note the answer can quote is one that principal could already open through
`GET /notes/{id}`.

### `GET /api/v1/ask/status`

```json
{
  "enabled": true,
  "provider": {
    "name": "stub",
    "mode": "deterministic",
    "model": null,
    "judgment_enabled": false,
    "scope": "none",
    "is_live": false
  },
  "suggested_questions": ["What are the biggest unresolved issues across our engineering projects?"],
  "max_question_length": 500,
  "max_history_turns": 8
}
```

`judgment_enabled` is what the process is *configured* to do; an answer reports
what a provider *actually did* (see `provider.advisory` below). Keeping them
separate stops a status page implying a judgement was applied when none was
requested.

### `POST /api/v1/ask`

Request:

```json
{
  "question": "What are the biggest unresolved issues across our engineering projects?",
  "conversation_id": "40f8f4b7-…",
  "history": ["What are the biggest unresolved issues across our engineering projects?"]
}
```

`extra="forbid"`: there is no `user_id`, `owner_id`, or `permission` field. For a
follow-up, `conversation_id` is echoed from the previous answer and `history`
carries the prior questions, oldest first (max `max_history_turns`). Neither is
trusted: the id is a correlation label, and the history only widens retrieval.
**Evidence is re-discovered and re-authorized on every turn**, so a permission
revoked between two questions takes effect on the second.

Response (abridged):

```json
{
  "conversation_id": "40f8f4b7-…",
  "turn": 1,
  "question": "…",
  "mode": "grounded",
  "headline": "4 documented themes stand out across 10 notes you can read. …",
  "findings": [
    {
      "priority": 1,
      "topic": "observability",
      "title": "Observability gaps",
      "summary": "2 notes you can read support this; … Most directly: \"We do not yet measure client-side failures…\" (System Reliability Goals / Gaps).",
      "status": "documented_open",
      "confidence": 0.62,
      "rationale": "Ranked 1: 2 notes support it, the newest is updated 3 days ago, …",
      "citations": [{"source_id": "s1", "quote": "We do not yet measure client-side failures…"}],
      "caveats": []
    }
  ],
  "sources": [
    {
      "id": "s1",
      "note_id": "6f1c…",
      "title": "System Reliability Goals",
      "owner_display_name": "Alex Morgan",
      "updated_at": "2026-11-20T15:55:00Z",
      "section": "Gaps",
      "excerpt": "We do not yet measure client-side failures…",
      "topic": "observability"
    }
  ],
  "caveats": ["These are documented statements from notes you can read. …"],
  "provider": {
    "name": "stub",
    "mode": "deterministic",
    "enabled": false,
    "advisory": "disabled",
    "scope": "none",
    "decided_count": 0,
    "abstained_count": 0,
    "abstention_reasons": [],
    "is_live": false
  },
  "diagnostics": {
    "correlation_id": "40f8f4b7-…",
    "turn": 1,
    "history_turns": 0,
    "candidate_count": 18,
    "authorized_count": 18,
    "evidence_count": 10,
    "citation_count": 12,
    "retrieval_ms": 31.2,
    "advisory_ms": 0.0,
    "composition_ms": 4.1,
    "total_ms": 42.0,
    "scan_truncated": false,
    "composition_fallback": false,
    "composer": "deterministic"
  }
}
```

| Field | Meaning |
|---|---|
| `mode` | `grounded` (findings cite evidence) or `no_evidence` (an explicit abstention, not an error). |
| `findings[].status` | `documented_open`, `conflicting`, `stale`, or `unknown`. `documented_open` means a note *said* the work was unfinished when written — not live issue-tracker state. |
| `findings[].citations[].source_id` | Points into `sources[].id`. A citation always resolves within this payload. |
| `sources[].note_id` | What `GET /notes/{id}` accepts. This is what makes a citation navigable through normal authorization rather than a privileged read path. |
| `provider.advisory` | `applied` (at least one opinion was used), `unavailable` (asked, formed no usable opinion), or `disabled` (switched off, nothing asked) — what actually happened, per answer. Per-item detail is in `decided_count` / `abstained_count`. |
| `diagnostics.composer` | Which composer worded this turn: `deterministic`, or the name of the adapter the deployment wired. Reported because a model-worded answer and a fixed-procedure one are different claims. |
| `diagnostics.composition_fallback` | `true` when the configured composer failed validation and the deterministic composer produced this answer. The answer is still grounded; only its prose is the fallback. |
| `diagnostics` | Counts, timings and provenance only. **No note content appears in any diagnostics field.** |

Errors: `401` unauthenticated; `422` for an empty, oversized, or over-long
history; `404` when `ASK_ENABLED=false` — the feature's absence is not a
permission the caller could gain, so it is not a `403`.

---

## Decisioning (advisory only)

The judgment surface is a demonstration of the `DecisionProvider` path, not an
approval API. Nothing here can grant, deny or change a permission; the approval
workflow remains the only path to a decision.

### `GET /api/v1/decisioning/status`

Authenticated, rate limited. Reports the provider this process would ask, the
model id (public configuration), the acceptance threshold, and the closed set of
scenario names. It does not report the endpoint or any credential.

```json
{
  "enabled": false,
  "provider_name": "stub",
  "model": null,
  "min_confidence": 0.5,
  "advisory_only": true,
  "scenarios": ["admin_access_review", "note_share_risk"]
}
```

### `POST /api/v1/decisioning/scenarios/{scenario}`

Authenticated, rate limited. Runs one synthetic scenario — the facts are written
into the use case, so no note, user or organisation record is read — and returns
each question's advisory result alongside **the exact approved state that was
sent** (`state`, `state_fields`, `excluded_context_fields`,
`over_cap_context_fields`).

Every question carries `outcome`, `accepted`, `confidence`, `score`/`choice`/
`probabilities`, `abstention_reason`, `threshold`, `explanation` and
`context_hash`. `advisory_only` is always `true`. An unknown scenario is `404`.

Errors: `401` unauthenticated; `404` unknown scenario; `429` rate limited.

> **Integration status.** The default provider is the offline stub, which
> abstains under any real threshold. The `systemone` adapter is implemented and
> has now been exercised against the live endpoint for the answer shapes the
> catalogue emits (`noul`, `choice`, `score`, a refusal, and an error) — see
> `docs/JEV_MCP_INTEGRATION.md` §6.1.1. What is still missing is an
> **authoritative vendor contract** (issue #7): an observation is not a
> contract, so a shape this adapter never exercises remains unverified.

### `POST /api/v1/decisioning/notes/{note_id}/review`

Authenticated, rate limited. Asks the configured provider one **closed question
about one note the caller can already read**, and returns its advisory answer
with the evidence behind it.

`?question=` selects from a closed set: `sharing_risk_category` (default) and
`scrutiny_required`. Any other value is `422`. The note is loaded through the
same authorization path as `GET /notes/{id}`, so an unreadable note — and a
malformed id — is `404`, and no fact about it reaches a provider.

```json
{
  "note_id": "c8118662-…",
  "note_version": 1,
  "question": "sharing_risk_category",
  "prompt": "Which risk category best describes this sharing operation?",
  "advisory_only": true,
  "provider_name": "systemone",
  "model": "jev-1.13-free",
  "enabled": true,
  "outcome": "decided",
  "accepted": true,
  "confidence": 0.68,
  "threshold": 0.5,
  "score": null,
  "choice": "low_risk",
  "probabilities": [["high_risk", 0.15], ["low_risk", 0.79], ["moderate_risk", 0.06]],
  "abstention_reason": null,
  "explanation": "Advisory only: confidence 0.68 is at or above the threshold 0.50. …",
  "context_hash": "0e45d85f…",
  "latency_ms": 259.55,
  "scope": "excerpts",
  "state": "caller_is_owner: true\ncollaborator_count: 0\n…",
  "state_fields": ["caller_is_owner", "collaborator_count", "content_excerpt", "…"],
  "excluded_context_fields": [],
  "over_cap_context_fields": [],
  "excerpt_truncated": true
}
```

`accepted` is the **application's** decision to use the opinion, not the model's
claim: a `decided` answer below the threshold, a provider error, or a provider
`refusal` all return `200` with `accepted: false`, `outcome: "abstained"` and an
`abstention_reason` (`low_confidence`, `provider_error`, `malformed_output`,
`provider_refused`, `disabled`). `enabled` mirrors the process configuration.

The provider sees an **envelope, not the note**. `scope` is `none` by default
(metadata only); note text is included only when the operator sets
`ASK_JUDGMENT_SCOPE=excerpts`, the same switch Ask uses, and then only a bounded
plain-text excerpt. `state` is echoed so a reviewer can see what the request
carries. When decisioning is disabled the excerpt is still present in `state`
though no provider was called — the echo is the *prepared* envelope, and issue
#78 tracks making that distinction explicit. No user id, note id or organisation
id is ever sent.

`excerpt_truncated` says whether that excerpt was **cut** at the disclosure cap
(200 characters, the context field cap). The cut is marked in the text itself with
an ellipsis, and the cap is shared with Ask's evidence excerpts — so a review and
an Ask answer about the same note disclose the same amount of it. `true` means the
text sent was the opening passage, not the whole note. It is `false` whenever no
text was sent, which is two cases: `scope` is `none`, or decisioning is disabled.
The flag describes what left the process, so when nothing left there is nothing
for it to describe.

Errors: `401` unauthenticated; `404` unknown or unreadable note; `422` a question
outside the closed set; `429` rate limited.

---

## Meta

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness probe → `{"status":"ok"}` (unauthenticated) |
| `GET /readiness` | Readiness probe → `{"status":"ready"}` (unauthenticated) |
| `GET /docs` | Swagger UI |
| `GET /openapi.json` | OpenAPI 3 schema |

---

## Worked example

See the README for a full multi-user `curl` walkthrough (create → share as READ
→ verify no write → upgrade to WRITE → verify write → revoke → verify denial).
