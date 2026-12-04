# AGENTS.md — repository knowledge

Persistent notes for agents working in this repository. Keep this file focused on
things that are easy to get wrong and expensive to rediscover.

## Agent framework: Pantheon

This repository uses the **Pantheon** skill framework, not NEXUS. Read
`PANTHEON.md` before coordinating any work; the nine skills live in
`.agents/skills/` and are catalogued in `.agents/skills/pantheon/README.md`.

- **ATHENA** (`athena-coordination`) coordinates: reconcile, plan, delegate,
  integrate, checkpoint, continue. It does not approve its own work.
- **THEMIS** (`themis-independent-pr-review`) reviews the exact commit SHA,
  read-only, and never merges.
- **HEPHAESTUS** implements; **APOLLO** verifies acceptance evidence; **METIS**
  plans and sequences; **HERMES** wires integrations; **ARGUS** reads signals;
  **MNEMOSYNE** owns durable context; **PROMETHEUS** researches.
- The `tools/nexus_*` CLIs and the `docs/NEXUS/` state paths are **preserved
  compatibility infrastructure**, not the agent framework. `nexus_review`,
  `nexus_merge`, `nexus_cycle`, `nexus_resume`, `nexus_select`, `nexus_retry`,
  `nexus_watch`, and `nexus_ci` remain the mechanical enforcement of the branch
  and review policy. Keep using them.

## Branches

- `main` is the **owner-controlled release branch**. No agent merges into `main`,
  pushes to it, or force-pushes it. The owner promotes `ai-dev` into `main`
  manually.
- `ai-dev` is the **autonomous integration branch**. Autonomous implementation
  PRs target `ai-dev`, and ATHENA merges THEMIS-approved PRs there.
- Work branches use `feat/`, `feature/`, `fix/`, `nexus/` or `security/`, cut from
  `ai-dev`. Those prefixes are in CI's `push` triggers, so a work branch gets its
  own run; a branch outside them gets CI only from the `pull_request` event. That
  asymmetry once made a green branch look like it had no workflow at all.
- The contract is `docs/NEXUS/branch-policy.json`, enforced by
  `tests/architecture/test_branch_policy.py`. That test also holds `PANTHEON.md`,
  `AGENTS.md`, every skill under `.agents/skills/`, and the CI workflow to the
  contract, so editing the policy means editing the JSON first and then the
  prose — not the other way round.

## Layout

- Backend (Python 3.12, FastAPI, SQLAlchemy 2.x, Alembic) lives in `src/notes_service/`
  with a DDD / hexagonal split: `domain/`, `application/` (ports + use cases),
  `infrastructure/`, `presentation/`, `bootstrap/`. The `notes-service` console
  script is the entry point (`init-db`, `serve`, ...).
- Frontend (React + TypeScript + Vite) lives in `frontend/`.
- Docs: `docs/` (ARCHITECTURE, DOMAIN_MODEL, SECURITY, API, ADR/), plus
  `OPENHANDS_SPEC.md`, `IMPLEMENTATION_PLAN.md`, and the root `README.md`.

## Backend

- Architecture boundary: `domain/` and `application/` must NOT import FastAPI,
  SQLAlchemy, or JWT libraries. This is enforced by an AST-based test in
  `tests/architecture/test_layering.py`; keep it green.
- Run gates: `.venv/bin/ruff format`, `.venv/bin/ruff check`, `.venv/bin/mypy`,
  `.venv/bin/python -m pytest`.
- Run them **bare, exactly as CI does** (`.github/workflows/ci.yml`). CI's
  `ruff format --check` is repo-wide and also formats Python inside Markdown
  fences, so a fenced Python block in `docs/` can fail the gate. Scoping a local
  run to `src tests` hides that: it passed locally, then CI failed on
  `docs/NEXUS/EXECUTION_LOG.md`. If you touch docs containing code blocks,
  format the doc file too.
- **The suite is isolated from your shell.** `Settings` reads the process
  environment and a `.env` in the cwd, so exporting the variables below and then
  running pytest used to turn the suite red for reasons unrelated to the change
  (issue #69). `tests/conftest.py` clears every `Settings` field's environment
  variable and disables `.env` loading for every test; the names are derived from
  `Settings.model_fields`, so a new setting is covered automatically. A test that
  exercises environment parsing sets what it needs with `monkeypatch.setenv`.
  `tests/bootstrap/test_settings_isolation.py` pins this, including a subprocess
  run of a real test under a deliberately polluted environment.
- Local run for the frontend:
  ```bash
  DATABASE_PROVIDER=sqlite DATABASE_URL="sqlite:///./notes.db" \
    ENVIRONMENT=development .venv/bin/notes-service init-db --seed
  DATABASE_PROVIDER=sqlite DATABASE_URL="sqlite:///./notes.db" \
    ENVIRONMENT=development CORS_ALLOW_ORIGINS="http://localhost:5173" \
    .venv/bin/notes-service serve --host 127.0.0.1 --port 8000
  ```

### Demo authentication

- Enabled only when `ENVIRONMENT=development` **and** demo auth is on. The
  production environment refuses to activate it.
- Requests select a demo identity with the `X-Demo-User-ID` header, whose value
  must be one of the seeded users. Unknown ids are rejected.
- Seeded demo users (stable UUIDs used by tests and the frontend):
  - Alice `11111111-1111-1111-1111-111111111111`
  - Bob   `22222222-2222-2222-2222-222222222222`
  - Carol `33333333-3333-3333-3333-333333333333`
- `seed`/`init-db --seed` also generate a deterministic demo dataset (13 users
  across 4 teams, ~400 notes, folders, READ/WRITE shares, stars, and two agents
  with narrowed delegations) via `infrastructure/db/demo_content.py` and
  `demo_agents.py`. Use `--users-only` to skip it. The generator is
  deterministic (uuid5 + SHA-256) and seeding is idempotent; do not assign demo
  UUIDs that collide with the test sentinels (`99999999-…`).
- The same generated seed creates the tenant structure: one organization
  (`bluestaq`), a `Teams` unit, the four teams, active organization/team
  memberships, and an **explicit team WRITE grant** on each team hub. That is
  what populates the Share dialog's team picker and
  `/notes/{id}/permissions/teams` on a fresh demo. Membership alone still grants
  no note access.
- **There are two demo datasets, and they are different rosters.** The generated
  set above is for volume and is what the tests use. The *showcase* set
  (`infrastructure/db/showcase_content.py`: 7 named personas, 36 hand-written
  notes, 26 folders, a deliberate READ/WRITE graph) is what a demo visitor
  should see; seed it with `notes-service showcase [--reset]`, or set
  `SEED_SHOWCASE_DATA=true` so the container seeds it *instead of* the generated
  set. Seeding both would put twenty identities in a seven-person demo, because
  the selector is built from `GET /api/v1/demo/identities`. `notes-service
  showcase` therefore refuses to mix the rosters: if the database already holds
  users outside the showcase set it prints `refusing to mix` and writes nothing.
  Both sets seed two agents with narrowed delegations and **no tokens**. `--reset`
  deletes every application row (schema and `alembic_version` untouched) and
  refuses to run outside `ENVIRONMENT=development`. Details: `docs/DEMO_DATA.md`.
  `tests/persistence/test_showcase_seed.py` pins the data invariants and
  `tests/api/test_showcase_permissions.py` pins the HTTP authorization story —
  the same rules as any seeded graph, so a regression fails both.
- `GET /api/v1/demo/identities` is an **unauthenticated** discovery endpoint: a
  client must learn which identities exist *before* it can authenticate, and it
  must not hardcode UUIDs. It returns `404` when demo mode is disabled
  (including in production). This is the only unauthenticated data endpoint
  besides the health probes.

### Security invariants (do not regress)

- Notes are private by default; only the owner may delete or manage sharing.
- Team access requires an explicit owner-created READ/WRITE grant. Team membership, team-lead/admin roles, and note-to-organization association alone never grant note-content access.
- A note binds to one organization on its first team share; later team grants must target that same tenant. Effective team access requires the user's active team membership, active organization membership, active team, active user, and operational organization on every request.
- Team-derived grants must be enforced in single-note authorization and SQL-level list/search/count queries before pagination. Jev/agent retrieval must reuse these authorized note paths and must not widen the requesting principal's authority.
- Inaccessible resources return **404**, not 403, for read/update paths to avoid
  leaking existence; a *known but insufficient* permission (e.g. a READ user
  attempting an update) returns **403**. This split is intentional — see
  `docs/ADR/ADR-008`.
- Optimistic concurrency: `PUT /notes/{id}` requires the current `version`; a
  stale value returns **409**. Never silently last-write-wins.
- No `owner_id` or caller identity is ever taken from a request body.
- CORS ships with an **empty allowlist** — a browser origin must be explicitly
  allowed via `CORS_ALLOW_ORIGINS`. This trips people up when wiring the
  frontend; the error looks like a network/CORS failure in the browser console.

### Team note grants: integration state (NEX-83, #88, #92)

- Explicit team sharing from `main` (#84, #86) is integrated on `ai-dev`; the
  decision record is ADR-021. `main` remains the owner-controlled release
  branch, so autonomous work targets `ai-dev` and never merges into `main`.
- `EvidenceDiscovery.discover` and `MultiNoteContextAssembler` resolve
  `uow.team_memberships.list_active_team_ids_for_user(...)` once and pass it to
  `list_accessible`/`count_accessible` **and** to `_can_read_note`, which
  hydrates `Note.active_team_ids` before the policy runs. That is the #92 fix;
  do not add a second authorization path for Ask, context or agent tools.
- Team grants, direct-user grants and ownership all resolve through
  `_accessible_note_ids` for list and count, so `meta.total` cannot describe
  rows the page withholds. Association-only membership remains 404 and is never
  cited.
- The `main` / `ai-dev` split is reconciled. The squadron scenario merged via
  #90 was reverted (`8e2289e`) and #91 is not merged because its diff carries
  that excluded content; do not reintroduce either.

### Note context and multi-note judgment (NEX-81)

- Projects, labels, and typed note relationships are explicit tenant-scoped
  tables (`projects`, `labels`, `note_projects`, `note_teams`, `note_labels`,
  `note_relationships`). Folders are still personal organisation and are never
  repurposed as projects/teams/labels.
- **An association never grants a read.** Project/team/label/relationship
  membership only discovers a candidate; `MultiNoteContextAssembler` re-loads it
  through the normal note-read policy. A private note linked to the anchor is
  silently absent, not a 403 and not a title in provenance.
- **Read permission is not external-disclosure approval.** The assembler applies
  `ASK_JUDGMENT_SCOPE` separately: `none` sends metadata only, `excerpts` sends
  bounded text via the one `bounded_text` helper. A readable-but-not-owned note
  (e.g. a security review shared READ) stays out of Jev.
- **Tenant metadata is filtered on read too.** `GET /notes/{id}/context` only
  returns projects, teams, and labels in organizations the caller is an active
  member of; a cross-tenant collaborator can read the note without learning the
  owner's other tenant's organization. The assembler applies the same rule.
- `MULTI_NOTE_CONTEXT_ENABLED` defaults **false** and preserves the single-note
  contract exactly. Enabling it must not change the disclosure scope.
- Typed relationships are directed; `supersedes`/`updates` mark the target
  historical. Self-links and cross-tenant edges are rejected by the domain/use
  case, and duplicate edges by a unique constraint.
- `OrganizeNoteContext` is owner-only and has no HTTP route yet; the showcase
  seed is its only caller. A future editor route must call it rather than writing
  association rows directly.
- Demo walkthrough: `docs/MULTI_NOTE_CONTEXT.md`; decision: ADR-020.

### Folders, stars, search, rich text (added on top of the above)

- **Folders are flat and owner-scoped** (`domain/notes/folder.py`). No parent
  hierarchy. A folder is *organisation only*, never a sharing boundary: sharing
  a note never shares its folder, and a folder never grants access to the notes
  in it. Deleting a folder reassigns its notes to the root — it never deletes
  notes.
- **Only the note owner may move a note** (`PATCH /notes/{id}/folder`). A WRITE
  collaborator gets **403** (they can read it, so it is not 404). A move never
  changes the owner or the permission set.
- **Stars are per-user** (`domain/notes/star.py`, `NoteStarRow`), not a boolean
  on the note. Note responses expose the *caller's own* `is_starred`. Any reader
  may star.
- **Rich text is sanitised HTML, as a domain invariant**: `NoteContent`
  sanitises via `nh3` on construction (`domain/notes/rich_text.py`), so it runs
  on write *and* read. Plain text is valid HTML, so no content migration was
  needed. Never trust client HTML; never add `dangerouslySetInnerHTML`.
- **Search/filter/sort is server-side** on `GET /notes` via
  `q`/`view`/`folder_id`/`starred`/`sort`/`limit`/`offset`, applied to the
  caller's authorized set (SQL `LIKE`). The frontend debounces and never fetches
  unauthorized notes to filter them.
- Note responses include `folder_id`, `is_starred`, and `caller_permission`
  (the caller's own effective level: `"write"` for owner, `"read"`/`"write"` for
  a collaborator, `null` if unreadable). `caller_permission` is how the client
  learns whether a collaborator may edit without the server leaking the full
  permission list to non-owners.
- Full contract: `docs/FRONTEND_INTEGRATION.md`; design: `docs/ADR/ADR-009`.

## Frontend

- Only `frontend/src/api/client.ts` calls `fetch`. Components depend on the
  `NotesApi` interface, not on HTTP. `App` accepts an injectable `api` prop for
  tests.
- The base URL comes from `VITE_API_BASE_URL` (default `http://127.0.0.1:8000`).
- Gates: `npm run typecheck`, `npm run lint`, `npm test`, `npm run build`, and
  `BACKEND_BASE_URL=... npm run test:integration` (needs a live dev backend).
- `vite` is pinned to `^5` because `vitest@2` bundles `vite@5`; mixing in
  `vite@6` causes a duplicate-vite type error in the config files.
- The UI intentionally does **not** display a READ/WRITE badge for collaborators:
  the API only exposes permission lists to owners, so a collaborator cannot know
  its own level. It shows Owned/Shared and lets the backend enforce. Do not
  "fix" this by guessing a level — it would be a lie.

### Whiteboard

- `src/board/` holds the whiteboard. `types.ts` and `layout.ts` are **pure**
  (no React, no DOM) and are where the geometry lives; keep them that way so they
  stay unit-testable.
- **DEF-03 (silent failure):** dnd-kit resolves `useDraggable`/`useDroppable`
  through React context. A droppable registered **above** the `DndContext` can
  never receive a drop — with no error and no warning. `BoardView` owns the one
  `DndContext` and renders `BoardCanvas` (the `useDroppable`) *inside* it. Pinned
  by `src/board/dragDrop.test.tsx`; if that test is deleted, the bug can return
  silently.
- Boards are **per-user, client-side** (`BoardStore` → `LocalStorageBoardStore`),
  and a card never mutates a note. This is deliberate: see ADR-010. Do not add
  board endpoints or board sharing without reading it first.
- A completed drag leaves dnd-kit's global pointer state behind, which breaks
  later tests in the *same file*. Keep real-drag tests in their own file
  (`dragDrop.test.tsx`) and use `userEvent`'s pointer API.
- `npm run typecheck` was once `tsc --noEmit`, which is a **no-op** with this
  project-references config (it checks zero files). It is now `tsc -b --force`.
  If type errors slip through, check this script first.
- All application state lives in `frontend/src/hooks/useWorkspace.ts` (current
  user, view, folder, notes, selection, search, filters, sort, stars,
  permissions). Components are presentational; do not add a second state store.
- The editor is TipTap (`@tiptap/react` + `starter-kit`, `underline`, `link`,
  `placeholder`), producing sanitised HTML. Save is **explicit** and uses the
  backend's `version`; a `409` must preserve the user's draft and show a conflict
  banner — never silently overwrite. READ collaborators get a read-only editor.
- **Dirty is measured against the document as loaded, not the stored bytes.** The
  editor re-serialises what it parses (`&middot;` → `·`, bare text → `<p>`), so
  comparing the draft with `selectedNote.content` reports that normalisation as a
  user edit and enables a Save that rewrites the note and bumps its version.
  `draftBaseline` (set in `loadNote`/`saveNote`, advanced by `onCanonicalise`) is
  the comparison target; `onCanonicalise` is deliberately not `onChange`. See
  D-103 in `docs/NEXUS/DECISIONS.md` before touching `isDirty`.
- JSX **decodes HTML entities in string attribute literals**, so
  `value="<p>a &middot; b</p>"` reaches a component already canonical and makes an
  entity fixture test nothing. Pass entity-bearing fixtures as JS constants.
- Search/filter/sort are server-side (the hook passes `q`/`view`/`folder_id`/
  `starred`/`sort` to `listNotes` and renders what returns). The search box is
  debounced; do not fetch unauthorized notes and filter in the browser.
- **The note list is paged, so `notes` is a prefix, not the whole set.** The
  workspace sends `limit=NOTES_PAGE_SIZE` and appends with `loadMoreNotes`; never
  treat `notes` as complete (no client-side totals, no "there are none left"
  claims from its length — `notesTotal` and `hasMoreNotes` are the source of
  truth). The cursor advances by the rows the **server** returned, not by what
  survived id de-duplication, because offset paging is not a snapshot. Every
  replacing load bumps a generation and the hook drops pages issued under an old
  one; `loadMoreNotes` also refuses while `loadingNotes`, because a page issued
  during a reload would carry the old cursor into the new filters. Two known
  limits, both deliberate: offset paging can skip a note deleted between pages
  until a reload, and `hasMoreNotes` is a cursor comparison, not a promise.
- Component tests run against `src/test/fakeApiClient.ts`, which mirrors the
  backend's authorization rules. Keep the fake honest: it is what proves the UI
  works against a correct backend. It pages by default (20, like the server) and
  reports the whole authorized set as `meta.total`; a double that returned every
  note would let a caller depend on a list shape the real route never returns.
- `styles.css` holds the base design tokens/layout; `styles.workspace.css`
  (imported after it in `main.tsx`) holds the Drive-style workspace styles.

## Docker

- `docker compose up --build` starts the whole stack: `db` (postgres:16-alpine),
  `api` (root `Dockerfile`), `web` (frontend/Dockerfile → nginx). Web is on
  `:8080`, API on `:8000`.
- The API entrypoint (`docker/api-entrypoint.sh`) waits for the DB, runs
  `alembic upgrade head`, seeds the demo dataset (`SEED_DEMO_USERS=true`), then
  execs uvicorn. Compose gates `web` on the API's healthcheck.
- The frontend image is built with `VITE_API_BASE_URL=""`, which the client
  treats as **same origin**; nginx (`frontend/docker/nginx.conf.template`) proxies
  `/api`, `/health`, `/readiness` to the `api` service. So there is no CORS and no
  baked hostname. Keep that contract if you change `resolveBaseUrl()`.
- Ports are configurable, never hard-coded. Host ports: `API_PORT` / `WEB_PORT`.
  Container-internal ports: `API_INTERNAL_PORT` (uvicorn) / `WEB_INTERNAL_PORT`
  (nginx). The nginx config is a `.template` rendered by the nginx image's
  envsubst step; it substitutes only `${WEB_INTERNAL_PORT}` and `${API_UPSTREAM}`
  (both from compose) and leaves nginx runtime vars (`$host`, `$remote_addr`, …)
  untouched. The backend healthcheck reads `$PORT`.
- Copy `.env.docker.example` → `.env` to override ports/credentials. `.env` is
  git-ignored; `.env.docker.example` is intentionally tracked (it has no secrets).
- `python3 docker/smoke-test.py` runs 26 end-to-end checks through the proxy
  (needs only stdlib + a running stack). Use it to verify the stack after changes.
- Gotcha: the container runs as non-root, so scripts copied in must be
  world-readable/executable — the Dockerfile uses explicit `chmod 0755` (a bare
  `chmod +x` on a `0600` context file yields `0700` and the non-root user cannot
  read it).
