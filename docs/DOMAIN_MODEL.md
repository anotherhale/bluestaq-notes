# Domain Model

The domain is pure Python with no framework dependencies. The currently implemented domain is split into three
bounded contexts — **identity**, **organization**, and **notes** — under `src/notes_service/domain/`.
The proposed enterprise expansion adds an **authorization** domain capability;
its canonical target model is documented in
[Authorization Domain Model](AUTHORIZATION_DOMAIN_MODEL.md). This is a target
design, not a claim that the authorization domain has already been implemented.

## Bounded contexts

```
domain/
├── errors.py            # shared domain error taxonomy
├── identity/            # who a caller is
│   ├── value_objects.py
│   ├── entities.py
│   └── principal.py
├── organization/        # tenants, units, teams, memberships
│   ├── value_objects.py
│   ├── entities.py
│   └── tenant_access.py
└── notes/               # notes and their sharing
    ├── value_objects.py
    ├── permission.py
    ├── team_permission.py
    └── note.py
```

## Identity context

### Value objects (`identity/value_objects.py`)

| Type | Description | Key rules |
|---|---|---|
| `UserId` | `uuid.UUID` subclass | `new()`, `parse()` |
| `Email` | normalised (`strip().lower()`) address | validated shape, ≤ 320 chars, `domain` property |
| `UserStatus` | `StrEnum`: `active`, `suspended`, `disabled` | `can_authenticate` is true only for `active` |
| `ExternalIdentityId` | `uuid.UUID` subclass | identifies an IdP link |
| `ProviderSubject` | frozen dataclass `(provider, subject)` | non-empty, bounded lengths |

### Entities (`identity/entities.py`)

- **`User`** — a local account: `id: UserId`, `email: Email`,
  `display_name`, `status: UserStatus`, `created_at`, `updated_at`. Factory
  `User.register(...)` defaults status to `active`. `is_active` gates
  authentication.
- **`ExternalIdentity`** — links a `(provider, subject)` pair to a `UserId`.
  This is how an OIDC `sub` is mapped to a local account. `link(...)` is the
  factory.

### `Principal` (`identity/principal.py`)

The authenticated caller, produced by the identity provider and passed into
every use case. Carries the authoritative `user_id` plus non-authoritative
provenance (`provider`, `subject`, `claims`). **The domain never derives
ownership from anything except `principal.user_id`.**

## Notes context

### Value objects (`notes/value_objects.py`)

| Type | Description | Key rules |
|---|---|---|
| `NoteId` | `uuid.UUID` subclass | `new()`, `parse()` |
| `NoteTitle` | `str` subclass | trimmed, non-blank, ≤ `MAX_TITLE_LENGTH` (200), no NUL |
| `NoteContent` | `str` subclass | **sanitised HTML** (see below); may be empty, ≤ `MAX_CONTENT_BYTES` (64 KiB UTF-8), no NUL |
| `NoteVersion` | `int` subclass | ≥ 1, `next()` increments by one |
| `FolderId` | `uuid.UUID` subclass | `new()`, `parse()` |
| `FolderName` | `str` subclass | trimmed, non-blank, ≤ `MAX_FOLDER_NAME_LENGTH` (100), no NUL |
| `PermissionLevel` | `StrEnum`: `read`, `write` | ordered via `rank`; `includes()`; `parse()` |

`NoteContent` is the sanitisation boundary. Every value is run through
`sanitize_html` (`notes/rich_text.py`, backed by `nh3`) **on construction**, so
the invariant holds on both write and read and cannot be bypassed by a new
transport. The allowlist is exactly the editor's vocabulary (`p`, `br`, `hr`,
`h1`–`h3`, `strong`/`b`, `em`/`i`, `u`, `s`, `ul`/`ol`/`li`, `blockquote`,
`code`/`pre`, `a[href]`); scripts, iframes, event handlers and
`javascript:`/`data:` URLs are removed. Plain text remains valid input, so the
move from plain text to HTML needs no migration.

### `NotePermission` (`notes/permission.py`)

An entity: one `(note, user) → level` grant with audit fields
(`granted_by`, `created_at`). Invariant: a user cannot grant a permission to
themselves. `upgrade_to(level)` replaces the level on re-share.

### `TeamNotePermission` (`notes/team_permission.py`)

An entity: one `(note, team) → level` grant with audit fields. It is a distinct
relation from direct-user sharing. A grant is **inert on its own**: the note
also carries `active_team_ids`, the authoritative projection of the caller's
current team membership for that request. `Note.effective_level` only counts a
team grant whose team id appears in `active_team_ids`, so suspending a
membership, archiving a team, or suspending the tenant removes access on the
next request without touching the grant row.

Team grants never confer ownership actions: a WRITE team grant permits content
updates only, not delete, move, or permission administration. A note must be
bound to an organization before it can be shared with a team, and the team must
belong to the same organization. See [ADR-019](ADR/ADR-019-team-note-sharing.md).

### `Note` aggregate root (`notes/note.py`)

Owns the note's fields **and** its permission set, so sharing invariants are
enforced in one place.

```
Note
├── id: NoteId
├── owner_id: UserId            # exactly one owner, fixed at creation
├── title: NoteTitle
├── content: NoteContent        # sanitised HTML
├── version: NoteVersion        # optimistic concurrency
├── folder_id: FolderId | None  # owner-scoped organisation only
├── created_at / updated_at
└── permissions: list[NotePermission]
```

**Invariants (enforced in the aggregate):**

1. Exactly one owner, set at creation and never transferable.
2. The owner is never represented by a `NotePermission` (implicitly full
   access) — no self-grant.
3. A user holds at most one permission; `WRITE` supersedes `READ`.
4. Only the owner may `update_content`, `grant_permission`,
   `revoke_permission`, or change `folder_id`.
5. At most `MAX_PERMISSIONS_PER_NOTE` (100) grants.
6. Content mutations bump `version`; sharing and folder changes touch
   `updated_at` only.

**Behavioural methods:**

- `Note.create(owner_id, title, content, folder_id=None, note_id=None)` — factory.
- `update_content(actor_id, title, content, expected_version, now=None)` —
  owner-only; checks the expected version and increments it.
- `move_to_folder(actor_id, folder_id, now=None)` — owner-only; sets the folder
  (or the root). Never changes the owner or the permission set.
- `grant_permission(actor_id, target_user_id, level, now=None)` — owner-only;
  inserts or upgrades a grant.
- `revoke_permission(actor_id, target_user_id, now=None) -> bool` — owner-only;
  returns whether a grant was removed.
- Queries: `is_owned_by`, `effective_level`, `can_read`, `can_write`,
  `can_manage`.

### `Folder` aggregate root (`notes/folder.py`)

A flat, owner-scoped container. There is deliberately **no** parent/child
hierarchy — the need is "group my notes", and a flat model keeps move/delete
semantics unambiguous (ADR-009).

```
Folder
├── id: FolderId
├── owner_id: UserId
├── name: FolderName            # unique per owner
└── created_at / updated_at
```

- `Folder.create(owner_id, name, folder_id=None)` — factory.
- `rename(actor_id, name, now=None)` — owner-only.
- `assert_owned_by(actor_id)` — raises `InvariantViolation` otherwise.

Folders are **not** a sharing boundary: sharing a note never grants access to
its folder, and deleting a folder reassigns its notes to the root rather than
deleting them.

### `NoteStar` (`notes/star.py`)

A per-user bookmark: `(note_id, user_id)`. It is intentionally **not** a field
on `Note`, so one collaborator starring a note does not star it for everyone.
Any user who may read a note may star it.

## Error taxonomy (`domain/errors.py`)

- `DomainError` — base.
- `ValidationError` — invalid input (bad title, malformed id).
- `InvariantViolation` — an operation would break an aggregate invariant.
- `VersionConflict(expected, actual)` — optimistic-concurrency failure.

These carry no HTTP knowledge; the presentation layer maps them to status
codes (see `docs/ADR/ADR-008-http-error-semantics.md`).

## Where authorization lives

The aggregate enforces **structural** invariants and exposes query helpers, but
the authoritative "may this principal do this?" decision is made by the
`AuthorizationProvider` port in the application layer (ADR-004). This keeps the
policy replaceable while the invariants stay in the domain.

## Persistence mapping

The domain knows nothing about SQLAlchemy. The mapping lives entirely in
`infrastructure/db/repositories.py`, which translates `UserRow`/`NoteRow`/
`NotePermissionRow`/`TeamNotePermissionRow`/`FolderRow`/`NoteStarRow` rows to
and from these domain objects. Organization and team aggregates are mapped in
`infrastructure/db/organization_repositories.py`. See
`docs/ADR/ADR-005-sqlalchemy-repository-uow.md`.


## Enterprise authorization target (proposed)

The current identity and Notes domain types remain authoritative for the
implemented application. The proposed authorization model introduces typed
actors, scopes, capabilities, roles, scoped role assignments, resource grants,
policies, delegations, authorization contexts/requests/decisions, and
obligations. These concepts must not duplicate existing `UserId`,
`Principal`, or Notes `PermissionLevel`; adapters should bridge the existing
identity and Notes permission model into the unified policy evaluator.

See [Authorization Domain Model](AUTHORIZATION_DOMAIN_MODEL.md) for canonical
concepts, invariants, application ports, compatibility requirements, and
implementation sequencing. ADR-004 remains the accepted description of the
current authorization provider contract; ADR-011 records the proposed
enterprise target.
