# Demo data

Two datasets can populate a development database. Only one of them is designed
to be *shown* to somebody.

| | Generated demo set | **Showcase set** |
| --- | --- | --- |
| Source | `infrastructure/db/demo_content.py` | `infrastructure/db/showcase_content.py` |
| People | 13 (4 teams) | 7 named personas |
| Notes | ~400, procedurally generated | 36, hand-written |
| Purpose | volume for load and paging tests | an environment you can demo |
| Seed | `notes-service seed` | `notes-service showcase` |

The generated set is still the default (`SEED_DEMO_USERS=true`) and is what the
tests use. The showcase set is opt-in and is what a visitor should see.

## Why hand-written

A demo is judged on whether it reads like a real workspace. Procedural content
does not: it produces titles like *"Meeting notes 47"* and bodies that repeat a
template with a noun swapped. Thirty-six notes written by hand cost less than a
generator that produces convincing text, and they exercise every surface the UI
has — headings, bold, lists, quotes, links, code blocks and horizontal rules —
so the editor's toolbar has something to show for every control it offers.

## The roster

Stable ids, documented so a `curl` example or a screenshot caption can name a
person without hardcoding a lookup.

| Persona | Id | Email | Notes | Folders | Reads shared in | Writes shared in |
| --- | --- | --- | --- | --- | --- | --- |
| Alex Morgan — VP Engineering | `a1111111-1111-4111-8111-111111111111` | `alex.morgan@example.com` | 8 | 8 | 10 | 0 |
| Sarah Chen — Principal Engineer | `a2222222-2222-4222-8222-222222222222` | `sarah.chen@example.com` | 6 | 3 | 9 | 5 |
| Marcus Johnson — Product Manager | `a3333333-3333-4333-8333-333333333333` | `marcus.johnson@example.com` | 5 | 3 | 4 | 0 |
| Emily Rodriguez — Security Engineer | `a4444444-4444-4444-8444-444444444444` | `emily.rodriguez@example.com` | 5 | 3 | 3 | 1 |
| David Kim — Senior Engineer | `a5555555-5555-4555-8555-555555555555` | `david.kim@example.com` | 5 | 3 | 8 | 6 |
| Olivia Parker — Engineering Manager | `a6666666-6666-4666-8666-666666666666` | `olivia.parker@example.com` | 5 | 4 | 7 | 1 |
| James Wilson — External collaborator | `a7777777-7777-4777-8777-777777777777` | `james.wilson@partner.example.com` | 2 | 2 | 3 | 0 |

26 folders, 36 notes, 57 shares, 50 stars. Seven notes are shared with nobody,
so the privacy rule is visible in the demo rather than only documented.

## What each persona demonstrates

**Alex** owns the full folder structure (Executive & Strategy, Engineering,
Architecture, Product Planning, Security & Compliance, Meeting Notes, Research,
Personal Notes) and reads ten notes shared *with* him, so `All notes` is not the
same list as `My Drive`. He owns three of the seven private notes.

**Sarah** holds **WRITE** on five notes and owns six. She is the persona to use
for "a collaborator can edit but cannot manage sharing": open *Sprint 24
Planning* (Marcus owns it, WRITE) and the editor saves, while Share… is absent
from her view of Marcus's note.

**Marcus** owns the product-planning notes and shares *Product Roadmap — 2027*
with Olivia as **WRITE**, which is the cleanest two-account edit demo.

**Emily** owns the security notes. *Platform Architecture Overview* (Alex's) is
shared with her **READ**, so it is read-only in her editor and a save attempt
returns 403 — a known-but-insufficient permission, per ADR-008.

**David** is the busiest collaborator: WRITE on six, READ on eight, and eleven
stars including notes he does not own. `Starred` for David mixes owned and
shared notes.

**Olivia** owns *ADR — Event-Driven Architecture* and *Research — Customer Usage
Trends*, both shared with Alex and Sarah, so the same note appears in three
people's `All notes` with different `caller_permission` values.

**James** is the external collaborator: two notes of his own and three shared
with him. His `My Drive` is small and his `Shared with me` is not, which is the
story that explains the product to a visitor in one click.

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
existing rows alone; resetting an empty database reports zero deletions.

To make a stack start with the showcase data instead of the generated set:

```bash
SEED_SHOWCASE_DATA=true docker compose up -d
```

The entrypoint seeds **one or the other**, not both: the identity selector is
built from `GET /api/v1/demo/identities`, and seeding both would offer twenty
identities in a seven-person demo.

That flag is additive, so it only produces a clean roster on an empty database.
On a stack that already holds the generated set it *adds* seven people to
fourteen. The order that works is reset first, then start with the flag:

```bash
docker compose exec api notes-service showcase --reset   # wipes, then seeds showcase
```

## What reset does and does not touch

`reset_demo_data` deletes rows from every table in `Base.metadata`, child-first,
and reports the per-table counts it removed. It does **not** touch the schema,
Alembic's `alembic_version` table, configuration, or any file on disk — so the
next start is a normal start, not a migration.

The CLI refuses to run outside `ENVIRONMENT=development`. That is a refusal, not
a confirmation prompt: a production database should not be one flag away from
being wiped, and no prompt makes that safe.

## Extending it

1. Add the note body to `_BODIES` in `showcase_content.py`.
2. Add a `ShowcaseNote(...)` entry to `SHOWCASE_NOTES` naming owner, folder,
   age, stars and shares.
3. Run `pytest tests/persistence/test_showcase_seed.py tests/api/test_showcase_permissions.py`.

The tests derive their expectations from the same module, so they need no edit
unless a new *property* is being asserted. They check the things that would make
the demo lie: a body the sanitiser rewrites, a note in somebody else's folder, a
share with a non-existent user, a star on an unreadable note, a duplicate id, a
timeline that collapses to one timestamp, and — over HTTP — that the seeded
graph is actually enforced by the routes.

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
