# Demo data

Two datasets can populate a development database. Only one of them is designed
to be *shown* to somebody.

| | Generated demo set | **Showcase set** |
| --- | --- | --- |
| Source | `infrastructure/db/demo_content.py` | `infrastructure/db/showcase_content.py`, `showcase_organization.py` |
| People | 13 (4 teams) | 8 named personas |
| Notes | ~400, procedurally generated | 57, hand-written |
| Organization | none | one tenant: 9 units, 8 teams, 7 members, 40 audit events |
| Agents | 2 (Alice, Bob) | 2 (Alex, Sarah) |
| Purpose | volume for load and paging tests | an environment you can demo |
| Seed | `notes-service seed` | `notes-service showcase` |

The generated set is still the default (`SEED_DEMO_USERS=true`) and is what the
tests use. The showcase set is opt-in and is what a visitor should see.

## Why hand-written

A demo is judged on whether it reads like a real workspace. Procedural content
does not: it produces titles like *"Meeting notes 47"* and bodies that repeat a
template with a noun swapped. Fifty-seven notes written by hand cost less than a
generator that produces convincing text, and they exercise every surface the UI
has — headings, bold, lists, quotes, links, code blocks and horizontal rules —
so the editor's toolbar has something to show for every control it offers.

## The roster

Stable ids, documented so a `curl` example or a screenshot caption can name a
person without hardcoding a lookup.

| Persona | Id | Email | Notes | Folders | Reads shared in | Writes shared in |
| --- | --- | --- | --- | --- | --- | --- |
| Alex Morgan — VP Engineering | `a1111111-1111-4111-8111-111111111111` | `alex.morgan@example.com` | 11 | 8 | 25 | 1 |
| Sarah Chen — Principal Engineer | `a2222222-2222-4222-8222-222222222222` | `sarah.chen@example.com` | 11 | 3 | 18 | 6 |
| Marcus Johnson — Product Manager | `a3333333-3333-4333-8333-333333333333` | `marcus.johnson@example.com` | 6 | 3 | 11 | 0 |
| Emily Rodriguez — Security Engineer | `a4444444-4444-4444-8444-444444444444` | `emily.rodriguez@example.com` | 9 | 3 | 7 | 1 |
| David Kim — Senior Engineer | `a5555555-5555-4555-8555-555555555555` | `david.kim@example.com` | 8 | 3 | 14 | 7 |
| Olivia Parker — Engineering Manager | `a6666666-6666-4666-8666-666666666666` | `olivia.parker@example.com` | 6 | 4 | 8 | 2 |
| James Wilson — External collaborator | `a7777777-7777-4777-8777-777777777777` | `james.wilson@partner.example.com` | 2 | 2 | 3 | 0 |
| Priya Nair — Operations Lead | `a8888888-8888-4888-8888-888888888888` | `priya.nair@example.com` | 4 | 2 | 7 | 1 |

28 folders, 57 notes, 111 shares, 83 stars. Nine notes are shared with nobody,
so the privacy rule is visible in the demo rather than only documented.

## What each persona demonstrates

**Alex** owns the full folder structure (Executive & Strategy, Engineering,
Architecture, Product Planning, Security & Compliance, Meeting Notes, Research,
Personal Notes) and reads 25 notes shared *with* him, so `All notes` is not the
same list as `My Drive`. He owns two of the nine private notes.

**Sarah** holds **WRITE** on six notes and owns eleven. She is the persona to use
for "a collaborator can edit but cannot manage sharing": open *Sprint 24
Planning* (Marcus owns it, WRITE) and the editor saves, while Share… is absent
from her view of Marcus's note.

**Marcus** owns the product-planning notes and shares *Product Roadmap — 2027*
with Olivia as **WRITE**, which is the cleanest two-account edit demo.

**Emily** owns the security notes. *Platform Architecture Overview* (Alex's) is
shared with her **READ**, so it is read-only in her editor and a save attempt
returns 403 — a known-but-insufficient permission, per ADR-008.

**David** is the busiest collaborator: WRITE on seven, READ on fourteen, and
sixteen stars including notes he does not own. `Starred` for David mixes owned
and shared notes.

**Olivia** owns *ADR — Event-Driven Architecture* and *Research — Customer Usage
Trends*, both shared with Alex and Sarah, so the same note appears in three
people's `All notes` with different `caller_permission` values.

**James** is the external collaborator: two notes of his own and three shared
with him. His `My Drive` is small and his `Shared with me` is not, which is the
story that explains the product to a visitor in one click.

**Priya** is the Operations lead. She owns the migration and decommission
notes, has an explicit READ on the write result and the customer brief, and a
WRITE on *Checksum Job Results* — the persona who proves that Operations can
contribute without owning Engineering's evidence.

## The organization

The showcase dataset also builds **one tenant**, because the admin console is
part of the product and it otherwise opens on an empty state: no organization,
no members, and eight personas with no organizational standing at all.

| | |
| --- | --- |
| Organization | **Bluestaq Technologies** — `bluestaq-technologies` |
| Id | `b0000000-0000-4000-8000-000000000001` |
| Units | 9: `engineering` (a division) with `platform` and `architecture` under it, plus `product`, `security`, `executive`, the `squadron` branch (`71st Space Operations Squadron`), `design`, and `operations` |
| Teams | 8, each inside a unit, each with exactly one lead and at least one member |
| Members | 7 of the 8 personas |
| Team memberships | 16: Sarah and David sit on four teams, Olivia on three, and Marcus on two |
| Audit events | 40, written by the seeding itself |

Stable ids, like the persona ids, so a `curl` example can name the tenant
without a lookup. Units and teams have stable ids too (`c0000000-…` and
`d0000000-…`), and a reset followed by a reseed reproduces them.

### Roles, and why they are not job titles

| Persona | Job title | Organization role | Can |
| --- | --- | --- | --- |
| Alex Morgan | VP Engineering | `org_owner` | everything, including export |
| Sarah Chen | Principal Engineer | `org_admin` | manage the organization, units, teams, members, read + export the trail |
| Emily Rodriguez | Security Engineer | `org_security_admin` | read the organization and the audit trail |
| Olivia Parker | Engineering Manager | `org_auditor` | read the organization and the audit trail |
| Marcus Johnson | Product Manager | `org_member` | read the organization |
| David Kim | Senior Engineer | `org_member` | read the organization |
| Priya Nair | Operations Lead | `org_member` | read the organization |
| James Wilson | External collaborator | *none* | read the notes shared with him, and nothing organizational |

Two things here are deliberate and easy to mistake for a data bug:

- **`org_security_admin` is read-only in this build.** The role holds
  `view_organization` and `view_audit`; it does not hold `manage_teams` or
  `manage_units`. The demo shows the product's real separation of duties rather
  than implying a wider role, so *Create team* is absent for Emily and the API
  returns **403** if it is attempted anyway.
- **`org_auditor` may read the trail but not export it.** `export_audit` is a
  separate capability, so the *Export* button is absent for Olivia while Sarah
  has it. A bulk extract is a different act from reading a page.

Job titles are recorded as member *titles* — the roster shows them — but they
never decide a capability. Olivia is an "Engineering Manager" and an auditor:
the rank in the matrix is what the API enforces.

### James has no organizational standing

The domain has no external-collaborator or guest role, so the demo does not
invent one. James is a collaborator **through note sharing only**: he keeps his
two notes and the three shared with him, and every organization endpoint
answers **404** for him (not 403 — a stranger must not learn the tenant exists).
Adding him to a team without inviting him first is refused with **422**, so
team membership is never a side door into the organization.

### What the seeding does *not* do

- **It does not fabricate history.** The organization, its units, teams and
  memberships are created by the real use cases, so each one writes its own
  audit event — 31 of them, all attributed to Alex, the owner who performed the
  bootstrap. The events are dated at seed time (one second apart, so ordering is
  stable and there are no ties). Nothing is backdated to look like a
  multi-week-old tenant, because the membership rows carry their own creation
  timestamps and a fabricated trail would contradict them.
- **It does not invent a description.** `Organization` is `id`, `slug`, `name`,
  `status` and `version`; there is no description attribute. What the
  organization *is* is documented here, not stored in a field that does not
  exist.
- **It does not park a suspended member in the dataset.** Suspension, role
  change and deprovisioning are demonstrated live — see the walkthrough — so the
  demo shows the operation rather than a leftover state.

## NEX-81: the multi-note Jev demo

The showcase dataset is also the fixture for the multi-note context slice. Three
notes are deliberately set up as Jev anchors; open any of them, look at the
context panel, and choose **Get a second opinion**.

### Anchor 1 — Platform Architecture Overview (Alex)

| | |
| --- | --- |
| Project | Atlas Platform |
| Teams | Platform Engineering, Architecture & Infrastructure |
| Labels | Architecture, Decision |
| Related | Q4 Engineering Strategy (updates), System Reliability Goals (references), Data Retention Policy (references), Security Review — Authentication (references), Observability Strategy (relates_to), Production Release Checklist (relates_to), Weekly Leadership Sync (relates_to), Quarterly Goals (relates_to) |

The private `CI/CD Improvements` note is linked to the same project, team and
label, so discovery finds it; the note-read policy then omits it without leaking
its title. `Security Review — Authentication` is readable (Emily shared it) but
not disclosable, so the context panel lists it and Jev's excerpt context does
not. That is the read/disclose split made visible.

### Anchor 2 — Incident Response Runbook — v2 (Sarah)

| | |
| --- | --- |
| Project | Squadron Operations |
| Team | Squadron Operations |
| Labels | Runbook, Incident |
| Related | Incident Response Runbook — v1 (supersedes; historical), Incident Response Retrospective (derived_from) |

This scenario exercises the two relationship types the architecture anchor does
not: `supersedes` marks v1 historical, and `derived_from` links the
retrospective to v2. The unit `71st Space Operations Squadron` is a `branch`
under the organization and the team sits inside it; unit type is descriptive,
not a second authorization scope.

### Anchor 3 — Q4 Release Readiness Review (Alex) — the Atlas story

The curated *Atlas Platform Modernization* corpus is the multi-user Ask Bluestaq
story. It is 18 notes written around one release decision, with deliberate
ownership, direct grants, and team associations:

| | |
| --- | --- |
| Project | Atlas Platform Modernization |
| Teams | Platform Engineering, Architecture & Infrastructure, Product Management, Security & Compliance, Operations, Executive Leadership |
| Labels | Release, Risk, Security, Migration, Customer, Architecture, Decision |
| Related | Write Performance Test Results (references), Legacy Store Migration Plan (references), Attachment Scope Verification (references), Checksum Job Results (references), Observability Gap Assessment (references), Data Retention Decision (references), Customer Impact Brief (references), Atlas Architecture Decision Record (references), Release Open Questions (references), Historical Release Review (supersedes; historical) |

The same question — *"What are the biggest unresolved risks to the Atlas
Platform release, and what evidence supports each one?"* — produces a different,
authorized answer for each persona:

| Persona | What they uniquely see | What stays out |
| --- | --- | --- |
| Alex (chair) | the anchor, the charter, both sides of the write disagreement | Emily's security assessment; the retention decision is readable but not disclosable |
| Sarah (Engineering) | the write result, the checksum, the migration plan | the security assessment (team association only); the customer brief; retention |
| Emily (Security) | the security assessment, identity evidence, the retention decision | the write result; the customer brief; the migration plan |
| Marcus (Product) | the customer brief, the open questions, the historical comparison | the security assessment; the write result; retention |
| Priya (Operations) | the migration plan, the checksum result (WRITE), the write result (READ) | the security assessment; the customer brief is readable but not in the top evidence |

The private `Security Control Assessment` is linked to the Security & Compliance
team and to the Atlas project, yet Sarah — a member of that team — receives
**404** for it and never sees its title in Ask or in the context panel. The
`Attachment Scope Verification` is linked to Operations, yet David — an
Operations member — receives **404**. Association is discovery, not access.

**Team-level note grants are not implemented on this branch.** The corpus uses
direct user grants (`note_permissions`) and team associations (`note_teams`).
The explicit "grant READ/WRITE to a team" flow is tracked in **#88** and is not
available here; do not demo it as if it were. The team-sharing story this branch
can prove is the negative one: team membership and note/team association never
grant note content, and access still requires an owner-managed direct grant.
When #88 lands, the same corpus is the fixture for the positive flow.

### Provider mode

The judgment runs through the configured `DecisionProvider`. In the local demo
the provider is the deterministic `stub`, so the demo shows the *context* and
*authorization* behavior, not a live model's prose. Check the response's
`provider_mode` (or the UI's provider badge) before claiming live Jev; a stub
run is a stub run.

## Timestamps

`created_at` / `updated_at` are offsets from a reference time (default: now), so
the list is believable whenever it is rebuilt: the newest note is a day old, the
oldest is eighty days old, and `Last modified` ordering is stable and distinct.
Pass `--now` to pin the reference for a screenshot:

```bash
notes-service showcase --reset --now 2026-12-01T12:00:00+00:00
```

A value without an offset is read as **UTC** rather than as server-local time,
because the columns are timezone-aware and the alternative is a silent shift.

Star timestamps are stamped by the repository at seed time; they are not shown
anywhere in the UI.

## Running it

```bash
# Rebuild the demo database from scratch (wipes every application row).
docker compose exec api notes-service showcase --reset

# Or against a local database.
DATABASE_PROVIDER=sqlite DATABASE_URL="sqlite:///./notes.db" ENVIRONMENT=development \
  .venv/bin/notes-service showcase --reset
```

Both are idempotent. Seeding matches rows by their deterministic ids and leaves
existing rows alone; resetting an empty database reports zero deletions. The
command seeds the notes, then the organization, the note context and the
agents, and prints a count for each layer:

```text
wrote 8 users, 28 folders, 57 notes, 111 shares, 83 stars
showcase organization (created): Bluestaq Technologies, 9 units, 8 teams, 7 members, 16 team memberships, 40 audit events written
showcase agents: wrote 4 rows (2 agents, 2 delegations)
```

Those figures are **counted, not quoted from the dataset**: the command snapshots
every table before and after seeding and reports the difference. A second run
with nothing to do says so, and `already present` with `0 audit events written`
for the organization, which is the check that it is safe to run against a
database somebody has been clicking in: existing rows are left exactly as they
are.

```text
added nothing: the showcase dataset is already present
showcase organization (already present): Bluestaq Technologies, 9 units, 8 teams, 7 members, 16 team memberships, 0 audit events written
showcase agents: wrote 0 rows (0 agents, 0 delegations)
```

To make a stack start with the showcase data instead of the generated set:

```bash
SEED_SHOWCASE_DATA=true docker compose up -d
```

The entrypoint seeds **one or the other**, not both: the identity selector is
built from `GET /api/v1/demo/identities`, and seeding both would offer twenty
identities in an eight-person demo.

The flag is additive, and `notes-service showcase` now **refuses to mix the two
rosters**: if the database already holds users outside the showcase set it
prints `refusing to mix ...` and exits 0 without writing anything. A fresh
volume seeds the showcase; an existing generated volume is left untouched. To
replace it deliberately, reset first:

```bash
docker compose exec api notes-service showcase --reset   # wipes, then seeds showcase
```

## What reset does and does not touch

`reset_demo_data` deletes rows from every table in `Base.metadata`, child-first,
and reports the per-table counts it removed. It does **not** touch the schema,
Alembic's `alembic_version` table, configuration, or any file on disk — so the
next start is a normal start, not a migration.

Self-referential tables (`organization_units.parent_id`, `teams.parent_team_id`)
get one extra step: the self-reference is nulled before the table is cleared.
A single `DELETE` over such a table can remove a parent before its child, which
fails the foreign key mid-statement — the reset used to work only because no
organization tree existed to trip it. Nulling the column first makes the delete
order inside the table irrelevant, and keeps the constraint *on* rather than
disabling enforcement to get past it.

The CLI refuses to run outside `ENVIRONMENT=development`. That is a refusal, not
a confirmation prompt: a production database should not be one flag away from
being wiped, and no prompt makes that safe.

## Extending it

1. Add the note body to `_BODIES` in `showcase_content.py`.
2. Add a `ShowcaseNote(...)` entry to `SHOWCASE_NOTES` naming owner, folder,
   age, stars and shares.
3. Run `pytest tests/persistence/test_showcase_seed.py tests/api/test_showcase_permissions.py`.

For the organization, everything lives in `showcase_organization.py` as data:
`SHOWCASE_UNITS` (parent-first), `SHOWCASE_TEAMS`, `SHOWCASE_MEMBERSHIPS` and
`SHOWCASE_TEAM_MEMBERSHIPS`. Add a row and it is created by the same use case
the API calls; add a *property* and it needs a test in
`tests/persistence/test_showcase_organization.py` or
`tests/api/test_showcase_organization_api.py`.

A team membership names its team **and its unit** (`ShowcaseTeamMembership(team=…, unit=…)`)
because a team slug is unique per unit, not per organization: two units may each
have a team called `platform-engineering`. Keying the roster by slug alone would
put a member on whichever team happened to be found first, so the seeder keys by
`(unit, slug)` and a test seeds a duplicate slug to prove it.

The notes tests derive their expectations from the same module, so they need no
edit unless a new *property* is being asserted. They check the things that would
make the demo lie: a body the sanitiser rewrites, a note in somebody else's
folder, a share with a non-existent user, a star on an unreadable note, a
duplicate id, a timeline that collapses to one timestamp, and — over HTTP — that
the seeded graph is actually enforced by the routes. The organization tests do
the same for the tenant: roles that do not match the capability matrix, a member
who is not on the roster, a team outside its unit, an audit trail with an event
nobody wrote, a reseed that adds rows, and an administrative role that leaks
note content.

## Multi-note context (NEX-81)

The showcase seed also builds the organization around notes:
`showcase_note_context.py` creates four projects (`atlas-platform`,
`legacy-data-migration`, `beacon-rollout`, `squadron-operations`), thirteen
reusable labels (`architecture`, `decision`, `risk`, `meeting`, `action-item`,
`release`, `runbook`, `incident`, `security`, `migration`, `customer`,
`observability`, `performance`), 29 project links, 35 team links, 56 label
links, and 39 typed relationships. The Q4 review anchor carries nine outgoing
`references` and one `supersedes` edge to the historical review.

Associations are **discovery signals, not permissions**. In particular:

- `cicd-improvements` is attached to the anchor's project and team but is private
  to Sarah, so it must never appear in Alex's context or judgment.
- `security-review-authentication` is readable by Alex (Emily shared it READ) but
  not owned by Alex; the owner-only disclosure policy keeps it out of Jev even
  though Alex can read it.

The seed is idempotent and uses the same owner-only `OrganizeNoteContext` use
case a future editor will. Reseed with `notes-service showcase --reset`; the
walkthrough is in [`MULTI_NOTE_CONTEXT.md`](MULTI_NOTE_CONTEXT.md).

## Agents

Both datasets seed two agents and the delegation their owner has granted, so the
**Agents** view opens on real rows:

| Owner | Agent | Ceiling | Delegated |
| --- | --- | --- | --- |
| Alex Morgan | Atlas research assistant | search, read, list teams | search, read |
| Sarah Chen | Release notes bot | read, create, update | read, create |

The generated set uses Alice's read-only research assistant and Bob's drafting
assistant instead. The delegated set is deliberately narrower than the agent's
ceiling, so the view demonstrates attenuation rather than repeating the same
list twice. **No token is minted**: a token is a bearer secret, and a demo
database is copied, screenshotted and shared. Seeding is idempotent by
deterministic id, so a restart adds nothing.

## Known gaps

- Folders are shown for the current user only; a collaborator does not see the
  owner's folder tree. That is the product's design (folders are personal
  organisation), not a data gap.

## Fixed after this dataset landed

- The UI showed `Unsaved changes` on a freshly opened note. This entry used to
  call it "independent of the content"; that was wrong, and the correction
  matters. The symptom depends on whether the stored body is already TipTap's
  canonical serialisation: ProseMirror re-serialises what it parses
  (`&middot;` becomes `·`, bare text gains a `<p>`), and the dirty flag compared
  the draft against the stored bytes. Showcase bodies carry entities, so every
  showcase note opened dirty. Fixed in NEX-136 (PR #57, ADR-style decision
  D-103): dirty is measured against the document as loaded.
