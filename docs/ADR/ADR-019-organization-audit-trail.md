# ADR-019: The Organization Audit Trail Is Written in the Mutation's Own Transaction

## Status

Accepted

## Context

`OrgCapability.VIEW_AUDIT` was defined for the Auditor and Security-admin roles
but no endpoint consumed it, and no store held the events it would read. The
only audit trail in the system was the *agent-scoped* tool-invocation chain
(`tool_invocations`), which is owner-only and answers a different question —
"what did my agent do?" — not "who reshaped this tenant?". NEX-124 closed that
gap: every administrative mutation of an organization now appends a row to
`organization_audit_events`, and `GET /api/v1/organizations/{id}/audit-events`
reads them back.

The design has to answer four questions that are easy to get subtly wrong.

### Where does the event live?

There are two existing precedents and they disagree, because they record
different kinds of act:

- `operator_access_log` records a **read that already happened**. It must survive
  the caller's rollback, so it is written on its own session and commits
  independently.
- `tool_invocations` records an **agent's governed action**, owner-scoped.

An administrative mutation is a **write**. It is already inside a unit of work.
So the event is appended to *the same session* as the change it describes, and
commits or rolls back with it. This is what makes "no mutation without its
event" true rather than merely intended: there is no code path that commits the
mutation and then separately, best-effort, records it. `event_for` is called
*before* `commit` for exactly this reason.

### What must the record outlive?

`organization_id` is a foreign key with `ON DELETE CASCADE`: deleting a tenant
removes its trail, because a trail with no tenant is unreadable and has no
meaning.

`actor_user_id` is **not** a foreign key and does not cascade. The record must
outlive the deletion of the account that made it. Cascading here would let
deleting a user erase the evidence of what that user changed — the one thing an
audit trail must never permit. The id is stored as a value, not a reference.

### Newest first, and *stably* so

A trail is read newest-first and filtered by a date range. The ordering key is
therefore the event's own `occurred_at`, with `id` as a tiebreak. Ordering by
`occurred_at` alone would make the order of two events in the same millisecond
implementation-defined, so a page boundary could skip or repeat a row. The `id`
tiebreak makes the order total.

### Paged and counted, never derived

An organization's trail is unbounded — every admin action adds a row — so the
read is paged. The response's `total` is a `COUNT` of the *filtered* set, run
separately, not `len(items)`. A page-derived total cannot distinguish a complete
trail from the first 50 of 5,000, which is precisely the question an auditor
asks. `since` is inclusive and `until` exclusive so adjacent windows meet without
double-counting the boundary event.

## Decision

Organization audit events are a **durable, append-only, org-scoped** record,
written in the same transaction as the mutation they describe, read back through
a `VIEW_AUDIT`-gated, filtered, counted, paged endpoint. They are kept separate
from `tool_invocations` on purpose: merging them would expose owner-private agent
activity to every auditor in the tenant.

The actor id is retained as a value across account deletion. The trail cascades
only with its tenant.

## Alternatives considered

- **One shared audit table with `tool_invocations`.** Rejected: different
  readers (owner vs. every auditor) and different questions. Sharing a store
  forces one visibility rule onto two audiences; the safe rule (owner-only) makes
  the trail useless to auditors, and the permissive rule leaks agent activity.
- **Record the event on its own session (like `operator_access_log`).** Rejected:
  a write can be retried or rolled back; an event that survives its mutation's
  rollback records something that did not happen.
- **A monotonic surrogate key for ordering.** Rejected: an audit read is filtered
  by `occurred_at`, so "newest first" must agree with that filter. A surrogate
  orders by insertion and disagrees with `occurred_at` the moment a caller
  supplies an explicit time.
- **`actor_user_id` as a cascading FK.** Rejected: it lets deleting a user erase
  the evidence of what that user did.
- **`total = len(items)`.** Rejected: it cannot tell a complete trail from a
  capped page.

## Consequences

- Every admin mutation carries one extra insert. Acceptable: the mutations are
  administrative, not high-frequency, and the insert shares the mutation's
  transaction (no extra commit, no extra round trip beyond the row).
- The trail is append-only by construction — the adapter exposes no update or
  delete. This is a property of the *code*, not a database grant; a future
  erasure feature (retention, GDPR) would need its own authority, as ADR-017
  established for the operator log.
- `AuditResult.DENIED` exists and the column admits it, but nothing writes it
  yet: a *refused* mutation raises and rolls back, so there is no committed row
  to attach a denial to. Recording denials needs its own transaction and is a
  deliberate follow-up, not an oversight.
- The read endpoint exposes `correlation_id`, so a client may supply
  `X-Correlation-ID` on writes and then read back the events of one logical
  action. The header is a tracing hint, bounded and stripped, never an
  authorization input.

## Related

- ADR-005 (repository/UoW), ADR-008 (404-vs-403 semantics), ADR-017 (operator
  log retention — the read-audit precedent this ADR departs from).
- `src/notes_service/domain/organization/audit.py`,
  `infrastructure/db/organization_audit.py`,
  `application/use_cases/organization.py` (`_record`,
  `ListOrganizationAuditEvents`).

## Amendment: bulk export is a separate capability (NEX-127)

`GET /api/v1/organizations/{id}/audit-events/export` returns the same filtered
trail as CSV. Three decisions are worth recording because each is easy to
"simplify" into a defect.

**`export_audit` is not implied by `view_audit`.** Reading a trail on screen and
extracting the whole thing are different acts: the first is oversight, the second
is exfiltration. An auditor holds `view_audit` so they can review; only an owner
or admin holds `export_audit`. This keeps separation of duties intact — the
read-only-auditor invariant (`test_security_admin_is_read_only_over_structure`)
is preserved, and an auditor cannot become a data-export path by asking nicely.
The gate lives on the capability, not on the route's filter, so no filter
combination widens it.

**Truncation is reported, never silent.** The export reads at most
`MAX_AUDIT_EXPORT_ROWS + 1` rows to detect overflow, then returns the newest
`MAX_AUDIT_EXPORT_ROWS` with `X-Audit-Export-Truncated: true`. The `+1` read is
what makes "there was more" provable without materialising an unbounded trail;
a naive `len(rows) == cap` check cannot distinguish exactly-cap from over-cap and
would claim a truncated file was complete.

**Cells are neutralised against CSV formula injection.** A spreadsheet opening
the export treats a leading `=`, `+`, `-`, `@`, tab, or CR as a formula. Audit
metadata can contain operator-supplied strings (a correlation id, a resource
label), so `domain/organization/audit_export.py` prefixes such cells with a single
quote. The serialiser is a pure domain function — no FastAPI, no IO — so it is
unit-testable in isolation and runs before the bytes ever reach HTTP. Exporting is
itself recorded (`audit.exported`) with the filter and row count, and that event
is excluded from its own body: the extract shows what happened *before* the
extract.
