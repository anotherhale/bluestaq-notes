# ADR-020: Note context is explicit associations, and a judgment may use a bounded, re-authorized multi-note envelope

## Status

Accepted for the P0 demo.

## Context

Jev could review one note at a time (NEX-150/NEX-151). The demo needs to show
that a judgment improves when the provider sees the notes around an anchor — the
decision it supersedes, the project update that references it, the team meeting
where the risk was raised — without turning associations into a permission
system or letting a retrieval step bypass note authorization.

The tempting shortcuts are all unsafe:

- Treating a project, team, label, or relationship as proof that a note is
  readable. It is not; those are discovery signals.
- Letting the provider query repositories to find its own context. The provider
  is a decision port, not a data-access layer.
- Sending every discovered note because the caller can read it. Read permission
  is not external-disclosure approval.
- Free-text tags on the note. Cross-tenant label identity becomes ambiguous, and
  a per-note string list cannot be normalized or reused.

## Decision

**Associations are explicit, normalized, tenant-scoped tables; they never grant
access. Context assembly is a separate application use case that authorizes every
candidate through the same note-read policy and then applies the disclosure
policy before anything reaches the provider.**

### Model

| Concept | Table | Scope |
| --- | --- | --- |
| Project | `projects` | organization-scoped, unique `(organization_id, slug)` |
| Project link | `note_projects` | many-to-many; a note may belong to several projects |
| Team link | `note_teams` | reuses the existing organization `teams`; no parallel taxonomy |
| Label | `labels` | organization-scoped, normalized slug |
| Label link | `note_labels` | many-to-many |
| Typed relationship | `note_relationships` | directed edge, unique `(from, to, type)`, self-links rejected |

Folders remain personal, owner-scoped organization. `folder_id` is never used as
a project, team, or label. Relationships are directed: `supersedes` and `updates`
mark the target as historical for the reader; the reverse direction is not
inferred as a new edge.

### Assembly

`MultiNoteContextAssembler` is an application use case. It discovers candidates
from the anchor, typed relationships, shared projects, teams, labels, bounded
text search, history, and notes explicitly shared with the caller (only when
their title already overlaps the anchor or question), then:

1. Loads each candidate through the tenant-scoped note-read policy.
2. Drops unreadable candidates silently — no title, id, owner, or count leaks.
3. Applies external-disclosure policy separately (`ASK_JUDGMENT_SCOPE`:
   `none` = metadata only, `excerpts` = bounded text via `bounded_text`).
4. Deduplicates by note id, keeping every inclusion reason.
5. Ranks deterministically (anchor, explicit relationships, shared associations,
   recency, id) and enforces candidate, per-excerpt, and aggregate budgets.
6. Records safe provenance for each included source: id, title, modified time,
   historical flag, reasons, and whether its excerpt was included or cut.

The provider receives only the resulting envelope. It never sees repositories or
database sessions. The existing `DecisionProvider` port and advisory-only
boundary are unchanged.

### Switch

`MULTI_NOTE_CONTEXT_ENABLED` defaults to **false**. Disabled preserves the
single-note contract exactly (`multi_note: false`, no sources). Enabling it does
not change `ASK_JUDGMENT_SCOPE`; the two decisions stay independent.

## Consequences

- A project, team, label, or relationship can make a note *findable* but never
  *readable* or *disclosable*. Tests pin each of those non-grants, plus
  cross-tenant link/project rejection and revocation at assembly time.
- A readable note can still be withheld from the provider (for example, a
  security review the caller can read but not disclose). The response explains
  that the anchor was not sent; it never names an omitted candidate.
- Every included source is explainable in the UI, which is what makes the demo
  honest: the reader sees *why* a note was included and whether its text or only
  its metadata left the process.
- The showcase seed is the only writer of associations for P0. A future editor
  route must call `OrganizeNoteContext`, which already enforces owner-only
  mutation and tenant agreement.
- Cost: one more use case and four tables to maintain, and a seed that must stay
  coherent. That is the price of proving multi-note judgment without weakening
  the authorization story.

## References

- `docs/ADR/ADR-012-context-assembly-before-judgment.md`
- `src/notes_service/application/use_cases/multi_note_context.py`
- `src/notes_service/application/use_cases/note_context.py`
- `src/notes_service/domain/notes/{project,label,relationship,tenant}.py`
- `tests/api/test_note_context_api.py`
- `tests/application/test_note_context_authorization.py`
