"""A hand-authored showcase dataset for demonstrations.

Where :mod:`demo_content` generates volume (thirteen users, hundreds of
procedurally assembled notes), this module authors a small, deliberate dataset:
seven personas, a fixed folder structure, and thirty-six notes written to be
*read*. The point is a demo that looks like a real company's drive on the first
screen, not a stress test.

Design rules, and why each one exists:

* **Domain objects only.** Every note, folder, permission and star is built
  through the aggregate constructors, so the content is sanitised by
  ``NoteContent`` and the sharing invariants hold by construction. Nothing here
  writes rows directly.
* **Deterministic ids.** ``uuid5`` over a stable key, so re-running the seed is
  a no-op rather than a duplicate. The seven user ids are literals because a
  demo operator reads them from the docs and pastes them into ``curl``.
* **Deterministic content, relative timestamps.** Bodies are literals. Times are
  offsets from a caller-supplied reference, so a freshly seeded demo always has
  recent activity -- the alternative (absolute dates baked into the source)
  makes every screenshot say "edited 8 months ago" six months from now.
* **Private by default, deliberately.** Seven of the thirty-six notes are
  shared with nobody, so the privacy rule is visible in the demo rather than
  merely documented, and the ``Shared with me`` view is never the same size as
  ``All notes``.
* **One note per interesting shape.** There is at least one note with three
  collaborators, one READ-only share, one WRITE share, one note whose owner is
  not the person demoing, and one note starred by somebody who cannot edit it --
  because a star is personal and any reader may set one.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from notes_service.domain.identity.entities import User
from notes_service.domain.identity.value_objects import Email, UserId, UserStatus
from notes_service.domain.notes.folder import Folder
from notes_service.domain.notes.note import Note
from notes_service.domain.notes.permission import NotePermission, NotePermissionId
from notes_service.domain.notes.star import NoteStar
from notes_service.domain.notes.value_objects import (
    FolderId,
    NoteId,
    PermissionLevel,
)

NAMESPACE = uuid.UUID("6f6c1f1e-1a1a-4b6a-9c2a-0f0d5b7a9e01")


def _uid(*parts: object) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, ":".join(str(part) for part in parts))


def showcase_note_id(key: str) -> NoteId:
    """The stable id of one authored note, so the seed can link it by key."""
    return NoteId(str(_uid("showcase:note", key)))


def showcase_project_id(slug: str) -> uuid.UUID:
    return _uid("showcase:project", slug)


def showcase_label_id(slug: str) -> uuid.UUID:
    return _uid("showcase:label", slug)


@dataclass(frozen=True, slots=True)
class ShowcaseUser:
    key: str
    id: str
    email: str
    display_name: str
    title: str


@dataclass(frozen=True, slots=True)
class ShowcaseNote:
    key: str
    title: str
    owner: str
    folder: str | None
    body: str
    created_days_ago: int
    created_hours_ago: int
    updated_after_hours: int
    starred_by: tuple[str, ...] = ()
    shares: tuple[tuple[str, PermissionLevel], ...] = ()


@dataclass(frozen=True, slots=True)
class ShowcaseDataset:
    users: tuple[User, ...]
    folders: tuple[Folder, ...]
    notes: tuple[Note, ...]
    permissions: tuple[NotePermission, ...]
    stars: tuple[NoteStar, ...]


SHOWCASE_USERS: tuple[ShowcaseUser, ...] = (
    ShowcaseUser(
        key="alex",
        id="a1111111-1111-4111-8111-111111111111",
        email="alex.morgan@example.com",
        display_name="Alex Morgan",
        title="Workspace Lead",
    ),
    ShowcaseUser(
        key="sarah",
        id="a2222222-2222-4222-8222-222222222222",
        email="sarah.chen@example.com",
        display_name="Sarah Chen",
        title="Engineering Lead",
    ),
    ShowcaseUser(
        key="marcus",
        id="a3333333-3333-4333-8333-333333333333",
        email="marcus.johnson@example.com",
        display_name="Marcus Johnson",
        title="Product Manager",
    ),
    ShowcaseUser(
        key="emily",
        id="a4444444-4444-4444-8444-444444444444",
        email="emily.rodriguez@example.com",
        display_name="Emily Rodriguez",
        title="Security Engineer",
    ),
    ShowcaseUser(
        key="david",
        id="a5555555-5555-4555-8555-555555555555",
        email="david.kim@example.com",
        display_name="David Kim",
        title="Software Developer",
    ),
    ShowcaseUser(
        key="olivia",
        id="a6666666-6666-4666-8666-666666666666",
        email="olivia.parker@example.com",
        display_name="Olivia Parker",
        title="Business Analyst",
    ),
    ShowcaseUser(
        key="priya",
        id="a8888888-8888-4888-8888-888888888888",
        email="priya.nair@example.com",
        display_name="Priya Nair",
        title="Operations Lead",
    ),
    ShowcaseUser(
        key="james",
        id="a7777777-7777-4777-8777-777777777777",
        email="james.wilson@partner.example.com",
        display_name="James Wilson",
        title="External Collaborator",
    ),
)

#: ``(owner_key, folder_name)``. Alex is the primary demo workspace and owns the
#: full structure; everybody else owns a smaller, plausible subset.
SHOWCASE_FOLDERS: tuple[tuple[str, str], ...] = (
    ("alex", "Executive & Strategy"),
    ("alex", "Engineering"),
    ("alex", "Architecture"),
    ("alex", "Product Planning"),
    ("alex", "Security & Compliance"),
    ("alex", "Meeting Notes"),
    ("alex", "Research"),
    ("alex", "Personal Notes"),
    ("sarah", "Engineering"),
    ("sarah", "Architecture"),
    ("sarah", "Meeting Notes"),
    ("marcus", "Product Planning"),
    ("marcus", "Meeting Notes"),
    ("marcus", "Research"),
    ("emily", "Security & Compliance"),
    ("emily", "Research"),
    ("emily", "Meeting Notes"),
    ("david", "Engineering"),
    ("david", "Research"),
    ("david", "Personal Notes"),
    ("olivia", "Product Planning"),
    ("olivia", "Research"),
    ("olivia", "Meeting Notes"),
    ("olivia", "Personal Notes"),
    ("priya", "Operations"),
    ("priya", "Meeting Notes"),
    ("james", "Meeting Notes"),
    ("james", "Personal Notes"),
)


# ---------------------------------------------------------------------------
# Note bodies
# ---------------------------------------------------------------------------
# Written as literals rather than generated: a demo is judged on whether the
# content reads like a real document, and a template with a noun swapped out
# does not. Every body uses only tags the editor toolbar can produce, so
# ``NoteContent`` sanitisation is a no-op on them (asserted by test).

_BODIES: dict[str, str] = {}

_BODIES["q4-engineering-strategy"] = (
    "<h1>Q4 Engineering Strategy</h1>"
    "<p><strong>Owner:</strong> Alex Morgan &middot; <strong>Status:</strong> agreed</p>"
    "<p>Q4 is about finishing the platform consolidation we started in Q2 without "
    "taking on new surface area. Three commitments, in priority order.</p>"
    "<h2>1. Retire the legacy note store</h2>"
    "<p>The dual-write bridge has been running for five months. Every read path now "
    "serves from the new store, so the remaining work is backfill verification and a "
    "rollback plan we can rehearse. Target: end of week 6.</p>"
    "<h2>2. Make sharing auditable</h2>"
    "<ul>"
    "<li>Every permission grant and revocation recorded with actor, target and time.</li>"
    "<li>Exportable for the SOC 2 evidence request without engineering involvement.</li>"
    "<li>No new sharing capability until this lands &mdash; the audit trail is the "
    "prerequisite, not a follow-up.</li>"
    "</ul>"
    "<h2>3. Cut p95 write latency to 150&nbsp;ms</h2>"
    "<p>Current p95 on the notes write path is 380&nbsp;ms in production and 210&nbsp;ms "
    "in staging. Sarah's PostgreSQL findings suggest most of the gap is the permission "
    "join; the plan is to denormalise the caller's effective level into the read model "
    "rather than to add caching in front of it.</p>"
    "<blockquote><p>We are not starting the collaboration editor this quarter. If that "
    "changes, it displaces the audit work, and I would rather say so now than in "
    "week 10.</p></blockquote>"
    "<h2>What we are explicitly not doing</h2>"
    "<ul>"
    "<li>No mobile client. The responsive web app is the answer until usage says "
    "otherwise.</li>"
    "<li>No third-party analytics in the product.</li>"
    "<li>No new database engine. Postgres is not the bottleneck we pretend it is.</li>"
    "</ul>"
)

_BODIES["platform-architecture-overview"] = (
    "<h1>Platform Architecture Overview</h1>"
    "<p>This is the map I would give a new engineer on day one. It describes what the "
    "system does today, not what we wish it did.</p>"
    "<h2>Shape</h2>"
    "<p>The API is a single FastAPI service with a hexagonal split: a domain layer that "
    "knows nothing about HTTP or SQL, an application layer of use cases over ports, and "
    "infrastructure adapters. The split is enforced by an import-boundary test rather "
    "than by convention, because conventions erode.</p>"
    "<h2>Request path</h2>"
    "<ol>"
    "<li><strong>Edge</strong> &mdash; nginx terminates TLS and proxies <code>/api</code>.</li>"
    "<li><strong>Authentication</strong> &mdash; token or demo identity resolves to a user "
    "id; no route trusts a body field for identity.</li>"
    "<li><strong>Authorization</strong> &mdash; the use case asks the repository for the "
    "caller's effective permission; inaccessible resources are reported as absent "
    "(404), not forbidden.</li>"
    "<li><strong>Persistence</strong> &mdash; one unit of work per request, one "
    "transaction, explicit commit.</li>"
    "</ol>"
    "<h2>Data ownership</h2>"
    "<p>A note has exactly one owner. Sharing is a grant on the note, never a property "
    "of the folder. Folders are personal organisation only: sharing a note never shares "
    "its folder, and a folder never grants access to anything.</p>"
    "<h2>Known weak points</h2>"
    "<ul>"
    "<li>The read model is computed per request. Fine at current volume, wrong at ten "
    "times it.</li>"
    "<li>Search is a SQL <code>LIKE</code> over the caller's authorised set. It does not "
    "rank, and it will not survive multi-million-note tenants.</li>"
    "<li>There is no background job runner, so anything deferred is deferred in-process.</li>"
    "</ul>"
    '<p>See also: <a href="https://example.com/adr/event-driven">ADR &mdash; '
    "Event-Driven Architecture</a> for the direction of travel on the write path.</p>"
)

_BODIES["weekly-leadership-sync"] = (
    "<h1>Weekly Leadership Sync &mdash; 24 November</h1>"
    "<p><strong>Present:</strong> Alex, Sarah, Marcus, Emily<br/>"
    "<strong>Absent:</strong> Olivia (customer workshop)</p>"
    "<h2>Decisions</h2>"
    "<ul>"
    "<li>Release 4.8 ships Thursday with the audit export behind a flag. If the SOC 2 "
    "evidence run is clean, we enable it for all admins on Monday.</li>"
    "<li>The latency incident gets a written postmortem, not a verbal one. Emily owns it.</li>"
    "<li>We are pausing the Q1 roadmap grooming until the retention policy is signed off "
    "&mdash; two of the four candidate features touch customer data.</li>"
    "</ul>"
    "<h2>Discussion</h2>"
    "<p>Sarah raised that the migration backfill is running 30% slower than the rehearsal. "
    "The cause is a missing index on the legacy side; adding it is a 20-minute change but "
    "needs a maintenance window because of the lock.</p>"
    "<p>Marcus asked whether the external collaborator role can be extended to partner "
    "organisations. Answer: not this quarter &mdash; it is a tenancy change, not a UI "
    "change, and we have not scoped the isolation work.</p>"
    "<h2>Actions</h2>"
    "<ul>"
    "<li><strong>Emily</strong> &mdash; postmortem draft by Friday.</li>"
    "<li><strong>Sarah</strong> &mdash; index change scheduled for the Tuesday window.</li>"
    "<li><strong>Alex</strong> &mdash; circulate the Q4 strategy doc for sign-off.</li>"
    "</ul>"
)

_BODIES["production-release-checklist"] = (
    "<h1>Production Release Checklist</h1>"
    "<p>Run this top to bottom. If a step fails, stop and fix it rather than skipping "
    "ahead: every step below exists because it once went wrong.</p>"
    "<h2>Before the window</h2>"
    "<ul>"
    "<li>[ ] CI green on the release commit, read per job rather than from the summary.</li>"
    "<li>[ ] Migration reviewed by someone who did not write it.</li>"
    "<li>[ ] Rollback plan written down, including the exact command.</li>"
    "<li>[ ] On-call engineer confirmed and awake.</li>"
    "</ul>"
    "<h2>During</h2>"
    "<ol>"
    "<li>Take a database snapshot and record its id in the release ticket.</li>"
    "<li>Run <code>alembic upgrade head</code> against staging first, then production.</li>"
    "<li>Deploy the API, then the web tier. The API is backwards compatible for one "
    "release, so the order is not load-bearing &mdash; but keep it consistent.</li>"
    "<li>Smoke test: create, share, revoke, delete. Four requests, two identities.</li>"
    "</ol>"
    "<h2>After</h2>"
    "<ul>"
    "<li>[ ] Error rate back to baseline within 15 minutes.</li>"
    "<li>[ ] p95 latency within 20% of the pre-release number.</li>"
    "<li>[ ] Release notes published and linked from the ticket.</li>"
    "<li>[ ] Any step that had to be improvised written into this document.</li>"
    "</ul>"
    "<blockquote><p>The last item is the one people skip. It is also the only one that "
    "makes the next release cheaper.</p></blockquote>"
)

_BODIES["system-reliability-goals"] = (
    "<h1>System Reliability Goals</h1>"
    "<p>We are adopting error budgets rather than aspirational percentages, because a "
    "target nobody measures is a slogan.</p>"
    "<h2>Objectives for the next two quarters</h2>"
    "<ul>"
    "<li><strong>Availability:</strong> 99.9% monthly on the notes API, measured at the "
    "edge, excluding planned maintenance announced 72 hours ahead.</li>"
    "<li><strong>Latency:</strong> p95 read under 120&nbsp;ms, p95 write under "
    "150&nbsp;ms, both measured server-side.</li>"
    "<li><strong>Durability:</strong> zero data loss events. A loss event is any case "
    "where a committed write is not readable, whatever the cause.</li>"
    "</ul>"
    "<h2>Error budget policy</h2>"
    "<p>If we exhaust the monthly budget before the 20th, feature work stops and "
    "reliability work takes the next sprint. That is the whole policy; it is deliberately "
    "short so that invoking it is not a negotiation.</p>"
    "<h2>What we measure now</h2>"
    "<ul>"
    "<li>Request rate, error rate and latency by route (server-side).</li>"
    "<li>Database connection pool saturation and slow-query count.</li>"
    "<li>Release frequency and change failure rate.</li>"
    "</ul>"
    "<h2>Gaps</h2>"
    "<p>We do not yet measure client-side failures, so a broken frontend deploy looks "
    "healthy from the API's point of view. The browser beacon is scoped for Q1 and is "
    "the single largest blind spot in this document.</p>"
)

_BODIES["quarterly-goals"] = (
    "<h1>Quarterly Goals &mdash; personal</h1>"
    "<p>Not for circulation. These are the goals I will hold myself to, distinct from the "
    "team's committed objectives.</p>"
    "<h2>Delivery</h2>"
    "<ul>"
    "<li>Land the note-store retirement without a customer-visible incident.</li>"
    "<li>Get the audit trail to the point where a SOC 2 evidence request is a "
    "self-service export.</li>"
    "<li>Stop being the reviewer on every architecture change &mdash; that is a "
    "bottleneck, not a control.</li>"
    "</ul>"
    "<h2>People</h2>"
    "<ul>"
    "<li>Two engineers able to own a production incident end to end without me on the "
    "call.</li>"
    "<li>One design doc per month written by somebody other than Sarah or me.</li>"
    "<li>Ship the onboarding guide David drafted; it is better than the one I wrote.</li>"
    "</ul>"
    "<h2>Personal</h2>"
    "<ul>"
    "<li>Read two books on distributed systems properly rather than skimming them.</li>"
    "<li>Take the leave I keep deferring.</li>"
    "</ul>"
)

_BODIES["observability-strategy"] = (
    "<h1>Observability Strategy</h1>"
    "<p>Three questions we must be able to answer during an incident, and the work "
    "needed to answer each.</p>"
    "<h2>1. Is it us?</h2>"
    "<p>Edge-level request rate, error rate and latency per route, with a deploy marker "
    "on the same chart. Today this exists; the deploy marker is manual and should be "
    "emitted by the pipeline.</p>"
    "<h2>2. Where is it?</h2>"
    "<p>Traces across API and database. We have spans at the HTTP layer and at the unit "
    "of work, but not inside the repository, so a slow query shows as a slow request. "
    "Instrumenting the query layer is a day's work and would have shortened the November "
    "incident by roughly forty minutes.</p>"
    "<h2>3. Who is affected?</h2>"
    "<p>This is the gap. We log a user id on every request, but we cannot answer "
    '"which tenants are seeing errors right now" without a query over raw logs. The '
    "fix is a per-tenant error counter, not a new platform.</p>"
    "<h2>Principles</h2>"
    "<ul>"
    "<li>Structured logs only. A log line that needs a regex to parse is a bug.</li>"
    "<li>No high-cardinality values as metric labels &mdash; user id belongs in a log, "
    "not in a label.</li>"
    "<li>Every alert must have a runbook, and every runbook must be executable by "
    "someone who did not write the service.</li>"
    "</ul>"
)

_BODIES["data-retention-policy"] = (
    "<h1>Data Retention Policy</h1>"
    "<p>Draft for review by Legal. This document states what we keep, for how long, and "
    "what happens when the clock runs out.</p>"
    "<h2>What we store</h2>"
    "<ul>"
    "<li><strong>Notes and folders</strong> &mdash; customer content. Retained until the "
    "owner deletes it or the account is closed.</li>"
    "<li><strong>Permission grants</strong> &mdash; retained with the note; a revoked "
    "grant is deleted, and the revocation is recorded in the audit trail.</li>"
    "<li><strong>Audit events</strong> &mdash; 400 days, then aggregated and the detail "
    "dropped.</li>"
    "<li><strong>Authentication records</strong> &mdash; session lifetime plus 30 days.</li>"
    "</ul>"
    "<h2>Account closure</h2>"
    "<p>Closing an account soft-deletes it for 30 days, during which the owner can "
    "restore. After that the content is hard-deleted, audit events are retained under "
    "their own schedule, and the user row is removed.</p>"
    "<h2>Backups</h2>"
    "<p>Encrypted, 35-day rotation, restored quarterly as a drill. A backup that has "
    "never been restored is a hypothesis.</p>"
    "<h2>Open questions for Legal</h2>"
    "<ol>"
    "<li>Does the 400-day audit window satisfy the evidence requirement for our "
    "customers' own audits, or do we need configurable retention per tenant?</li>"
    "<li>For an external collaborator, whose policy governs their content &mdash; ours "
    "or their sponsoring organisation's?</li>"
    "<li>Is a hashed user id in a retained metric series personal data under GDPR? "
    "Engineering's position is that it is, and we should treat it as such.</li>"
    "</ol>"
)

_BODIES["api-versioning-strategy"] = (
    "<h1>API Versioning Strategy</h1>"
    "<p>We version the public API in the path (<code>/api/v1</code>) and we change it "
    "additively. This document says what counts as additive and what needs a new "
    "version.</p>"
    "<h2>Additive (no version bump)</h2>"
    "<ul>"
    "<li>Adding an optional request field.</li>"
    "<li>Adding a response field, as long as clients ignore unknown fields &mdash; which "
    "ours do.</li>"
    "<li>Adding a new endpoint or a new enum value where the client already handles "
    "unknown values by displaying them.</li>"
    "</ul>"
    "<h2>Breaking (needs a new version)</h2>"
    "<ul>"
    "<li>Removing or renaming a field.</li>"
    "<li>Changing a field's type or its meaning.</li>"
    "<li>Making an optional field required.</li>"
    "<li>Changing an error code for an existing condition. Clients branch on codes.</li>"
    "</ul>"
    "<h2>Deprecation</h2>"
    "<p>Announce, document, and keep the old behaviour for at least two minor releases. "
    "A deprecated endpoint returns a <code>Deprecation</code> header with a date, and we "
    "log its use so we know who is still calling it before we turn it off.</p>"
    "<blockquote><p>We do not run two versions at once today. If we ever have to, the "
    "cost is not the code &mdash; it is the doubled test matrix and the split attention "
    "during incidents.</p></blockquote>"
    "<h2>Open questions</h2>"
    "<ul>"
    "<li>Should the demo identity header be considered part of the public contract? "
    "Current answer: no, it is development-only.</li>"
    "<li>Do we need per-tenant feature flags before the next breaking change? Probably.</li>"
    "</ul>"
)

_BODIES["kubernetes-deployment-runbook"] = (
    "<h1>Kubernetes Deployment Runbook</h1>"
    "<p>Everything below assumes you have cluster access and a green build. If either is "
    "false, stop.</p>"
    "<h2>Pre-flight</h2>"
    "<pre><code>kubectl config current-context\n"
    "kubectl -n notes get deploy api web\n"
    "kubectl -n notes rollout history deploy/api</code></pre>"
    "<p>Confirm the context is the intended cluster. The most expensive mistake in this "
    "runbook is deploying to production while believing you are in staging.</p>"
    "<h2>Deploy</h2>"
    "<ol>"
    "<li>Update the image tag in the manifest; never use <code>latest</code>.</li>"
    "<li>Apply, then watch the rollout: <code>kubectl rollout status deploy/api -n "
    "notes</code>.</li>"
    "<li>If the rollout stalls for more than five minutes, roll back before investigating. "
    "A stalled rollout is a failed rollout.</li>"
    "</ol>"
    "<h2>Rollback</h2>"
    "<pre><code>kubectl -n notes rollout undo deploy/api\n"
    "kubectl -n notes rollout status deploy/api</code></pre>"
    "<p>Database migrations are not rolled back automatically. If the release included a "
    "destructive migration, rollback is not an option and the forward fix is the only "
    "path &mdash; which is why destructive migrations ship separately.</p>"
    "<h2>Post-deploy checks</h2>"
    "<ul>"
    "<li>Health and readiness endpoints return 200 for every replica.</li>"
    "<li>Error rate and p95 latency within the normal band for ten minutes.</li>"
    "<li>One authenticated request per role succeeds.</li>"
    "</ul>"
)

_BODIES["postgres-optimization-findings"] = (
    "<h1>PostgreSQL Optimization Findings</h1>"
    "<p>Measured on a staging copy with production-shaped data: 400k notes, 1.2M permission "
    "rows, 3k users.</p>"
    "<h2>What is slow</h2>"
    "<ul>"
    "<li><strong>Notes list with permission join</strong> &mdash; 380&nbsp;ms p95. The "
    "planner is choosing a nested loop over the permission table because the "
    "<code>(user_id, note_id)</code> index is missing.</li>"
    "<li><strong>Star filter</strong> &mdash; 90&nbsp;ms p95. Same cause, different "
    "table.</li>"
    "<li><strong>Search</strong> &mdash; 140&nbsp;ms p95 on a <code>LIKE '%term%'</code> "
    "scan. Expected; a trigram index would help but the real answer is a search service.</li>"
    "</ul>"
    "<h2>Fixes, in order of value</h2>"
    "<ol>"
    "<li>Add <code>(user_id, note_id)</code> to <code>note_permissions</code> and "
    "<code>note_stars</code>. Estimated 60% of the write-path latency.</li>"
    "<li>Denormalise the caller's effective level into the read model at write time. "
    "Trades a little write cost for a large read win.</li>"
    "<li>Only then consider caching. Caching a slow query hides the problem and adds an "
    "invalidation bug.</li>"
    "</ol>"
    "<h2>Numbers after fix 1</h2>"
    "<p>Notes list p95 fell from 380&nbsp;ms to 145&nbsp;ms. Star filter from 90&nbsp;ms "
    "to 22&nbsp;ms. No change to write throughput, which was the point.</p>"
    "<h2>Not recommended</h2>"
    "<p>Increasing the connection pool. We are not pool-starved; we are index-starved. "
    "Adding connections would move the queue, not shorten it.</p>"
)

_BODIES["engineering-retrospective"] = (
    "<h1>Engineering Retrospective &mdash; Sprint 23</h1>"
    "<p><strong>Facilitator:</strong> Sarah Chen &middot; <strong>Attendees:</strong> "
    "David, Olivia, Emily</p>"
    "<h2>What went well</h2>"
    "<ul>"
    "<li>The audit export shipped on the day we said it would, because the flag let us "
    "land it before the UI was finished.</li>"
    "<li>Pairing on the migration backfill caught two ordering bugs that would have been "
    "invisible in review.</li>"
    "<li>Test failures were actionable: every red build named the behaviour, not the "
    "line number.</li>"
    "</ul>"
    "<h2>What did not</h2>"
    "<ul>"
    "<li>The latency incident took 90 minutes to diagnose because we had no query-level "
    "spans. That is an observability gap, not an on-call failure.</li>"
    '<li>Two tickets were estimated at a day and took four. Both were "add a field" '
    "tickets that turned out to touch authorization.</li>"
    "<li>Review latency crept up to a day and a half on average.</li>"
    "</ul>"
    "<h2>Actions</h2>"
    "<ol>"
    "<li>Instrument the repository layer (Sarah, next sprint).</li>"
    '<li>Add an explicit "does this touch authorization?" line to the ticket template '
    "(Olivia).</li>"
    "<li>Trial a two-hour review SLA for changes under 200 lines (whole team).</li>"
    "</ol>"
    "<h2>One thing we will stop doing</h2>"
    "<p>Estimating in half-days. We are consistently wrong by a factor of two, and the "
    "precision is false. Estimate in days and say when it is a guess.</p>"
)

_BODIES["cicd-improvements"] = (
    "<h1>CI/CD Improvements</h1>"
    "<p>Notes toward a faster, more trustworthy pipeline. Not yet agreed.</p>"
    "<h2>Current state</h2>"
    "<ul>"
    "<li>Backend job: 12 steps, ~4 minutes, mostly test execution.</li>"
    "<li>Frontend job: 11 steps, ~3 minutes, dominated by the production build.</li>"
    "<li>No caching between runs, so dependencies are installed from scratch every time.</li>"
    "</ul>"
    "<h2>Proposals</h2>"
    "<ol>"
    "<li><strong>Cache dependencies</strong> keyed on the lockfile hash. Expected saving: "
    "60&ndash;90 seconds per job.</li>"
    "<li><strong>Split the test suite</strong> into unit and integration, running them in "
    "parallel. The integration suite needs the database; the unit suite does not.</li>"
    "<li><strong>Fail fast on formatting and lint</strong> before installing test "
    "dependencies.</li>"
    "<li><strong>Publish the coverage report</strong> as an artifact rather than printing "
    "it into the log, where nobody reads it.</li>"
    "</ol>"
    "<h2>Non-goals</h2>"
    "<p>We are not adding a merge queue, and we are not making the pipeline "
    "self-modifying. The pipeline is a safety net; a safety net that changes itself is a "
    "liability.</p>"
    "<h2>Risk</h2>"
    "<p>Every caching change is a chance to run tests against stale dependencies. Any "
    "cache must be invalidated by the lockfile and by the toolchain version, or it will "
    "produce a green build that proves nothing.</p>"
)

_BODIES["technical-debt-register"] = (
    "<h1>Technical Debt Register</h1>"
    "<p>Debt we know about, with an owner and a consequence. Items without a consequence "
    "are not debt, they are preferences.</p>"
    "<h2>High &mdash; fix this quarter</h2>"
    "<ul>"
    "<li><strong>Permission checks are re-derived in six use cases.</strong> Consequence: "
    "a seventh use case can get the 404/403 split wrong and leak existence. Owner: Sarah.</li>"
    "<li><strong>No query-level tracing.</strong> Consequence: incidents take twice as "
    "long to diagnose. Owner: Sarah.</li>"
    "<li><strong>Frontend fake API is hand-maintained.</strong> Consequence: the fake can "
    "drift from the server and make a broken UI look tested. Owner: David.</li>"
    "</ul>"
    "<h2>Medium</h2>"
    "<ul>"
    "<li><strong>Search is <code>LIKE</code>-based.</strong> Consequence: no ranking, and "
    "it degrades with volume. Owner: unassigned.</li>"
    "<li><strong>Audit events are not partitioned.</strong> Consequence: the export will "
    "slow down as the table grows. Owner: Emily.</li>"
    "<li><strong>No client-side error reporting.</strong> Consequence: a broken frontend "
    "looks healthy. Owner: David.</li>"
    "</ul>"
    "<h2>Accepted</h2>"
    "<ul>"
    "<li><strong>Single API process.</strong> We scale vertically until the database is "
    "the limit. Revisit when p95 write latency is database-bound, not CPU-bound.</li>"
    "<li><strong>No background job runner.</strong> Anything deferred is deferred "
    "in-process, and we accept that a restart loses it.</li>"
    "</ul>"
    "<p>Review cadence: monthly. An item that has been Medium for two quarters is either "
    "promoted or deleted &mdash; a register nobody prunes is a list, not a plan.</p>"
)

_BODIES["sprint-24-planning"] = (
    "<h1>Sprint 24 Planning</h1>"
    "<p><strong>Sprint:</strong> 24 &middot; <strong>Capacity:</strong> 4 engineers, "
    "2 weeks &middot; <strong>Committed:</strong> 21 points</p>"
    "<h2>Sprint goal</h2>"
    "<p>Make the audit trail usable end to end: a viewer an auditor can operate without "
    "engineering help, and an export that satisfies the SOC 2 evidence request.</p>"
    "<h2>Committed work</h2>"
    "<ul>"
    "<li><strong>Audit viewer filters</strong> &mdash; action, actor and result, with "
    "server-side paging (5).</li>"
    "<li><strong>CSV export</strong> &mdash; formula-injection neutralisation is part of "
    "the definition of done, not a follow-up (5).</li>"
    "<li><strong>Export button with capability gating</strong> &mdash; hidden without "
    "<code>export_audit</code> (3).</li>"
    "<li><strong>Migration index fixes</strong> &mdash; from Sarah's findings (3).</li>"
    "<li><strong>Retention policy review with Legal</strong> (2).</li>"
    "<li><strong>Buffer</strong> (3).</li>"
    "</ul>"
    "<h2>Explicitly not in this sprint</h2>"
    "<ul>"
    "<li>Collaboration editor. Not started before the audit work lands.</li>"
    "<li>External collaborator role expansion. Needs a tenancy design first.</li>"
    "</ul>"
    "<h2>Risks</h2>"
    "<p>The export touches the same permission code as the viewer. If we find the 404/403 "
    "split wrong in one, it is probably wrong in the other, and both need fixing "
    "together.</p>"
)

_BODIES["product-roadmap-2027"] = (
    "<h1>Product Roadmap &mdash; 2027</h1>"
    "<p>Themes, not a feature list. Anything in here is a direction; nothing in here is a "
    "commitment until it has a design doc and an owner.</p>"
    "<h2>H1 &mdash; Trust and control</h2>"
    "<ul>"
    "<li><strong>Audit and compliance.</strong> Retention controls per tenant, evidence "
    "exports, and an access review workflow that a security team can run quarterly.</li>"
    "<li><strong>Administration at scale.</strong> Bulk membership operations, "
    "organisational structure that mirrors a real company, and delegated administration "
    "without shared credentials.</li>"
    "</ul>"
    "<h2>H2 &mdash; Collaboration</h2>"
    "<ul>"
    "<li><strong>Real-time co-editing</strong> for notes, with presence and conflict-free "
    "merges. This is the largest single engineering bet in the plan.</li>"
    "<li><strong>Comments and mentions</strong> as a lighter-weight alternative to "
    "co-editing for review-style workflows.</li>"
    "</ul>"
    "<h2>H2/H2 &mdash; Findability</h2>"
    "<ul>"
    "<li><strong>Ranked search</strong> across titles and bodies, with permission-aware "
    "results.</li>"
    "<li><strong>Saved views</strong> &mdash; a filter and sort that a user can name and "
    "return to.</li>"
    "</ul>"
    "<h2>What we are saying no to</h2>"
    "<ul>"
    "<li>A marketplace of integrations. Support cost exceeds revenue at our size.</li>"
    "<li>Offline-first sync. The conflict model is a multi-quarter project on its own.</li>"
    "</ul>"
    "<blockquote><p>If H1 slips, H2 slips with it. Trust work is not parallelisable with "
    "the features that depend on it being true.</p></blockquote>"
)

_BODIES["customer-feedback-summary"] = (
    "<h1>Customer Feedback Summary</h1>"
    "<p>Twenty-three interviews across eleven accounts in the last six weeks. Weighted by "
    "account size, not by how loudly somebody said it.</p>"
    "<h2>Top requests</h2>"
    "<ol>"
    "<li><strong>Better search (14/23).</strong> The complaint is not speed, it is that "
    "results are unranked and include notes the user forgot they could see.</li>"
    "<li><strong>Audit evidence exports (11/23).</strong> Driven by customer-side SOC 2 "
    "and ISO audits. Today they ask their account manager, who asks us.</li>"
    "<li><strong>Bulk permission changes (9/23).</strong> Teams with high turnover "
    "re-grant access note by note.</li>"
    '<li><strong>Saved filters (7/23).</strong> "I open the same three views every '
    'morning."</li>'
    "</ol>"
    "<h2>Complaints we cannot fix by shipping features</h2>"
    "<ul>"
    '<li>"The mobile experience is a website." True. A native client is not on the '
    "roadmap; the responsive app is the answer.</li>"
    '<li>"We want our own SSO." Available on the enterprise tier; two accounts did not '
    "know it existed. This is a documentation and sales-enablement problem.</li>"
    "</ul>"
    "<h2>Quotes worth keeping</h2>"
    '<blockquote><p>"I trust the permissions. I do not trust that I can prove to an '
    'auditor what the permissions were on a given day."</p></blockquote>'
    "<p>That single sentence is the business case for the audit work, better than anything "
    "in our own strategy documents.</p>"
)

_BODIES["feature-prioritization"] = (
    "<h1>Feature Prioritization</h1>"
    "<p>Working notes. Scores are judgement, not measurement; the value is in the "
    "argument, not the number.</p>"
    "<h2>Candidates</h2>"
    "<ul>"
    "<li><strong>Ranked search</strong> &mdash; reach 8, impact 4, confidence 3, effort 5. "
    "Highest reach, real effort.</li>"
    "<li><strong>Bulk permission changes</strong> &mdash; reach 5, impact 3, confidence 4, "
    "effort 2. Best ratio; blocked on the audit work landing first.</li>"
    "<li><strong>Saved views</strong> &mdash; reach 4, impact 2, confidence 5, effort 2. "
    "Cheap, modest.</li>"
    "<li><strong>Real-time co-editing</strong> &mdash; reach 6, impact 5, confidence 2, "
    "effort 9. The bet, not the next sprint.</li>"
    "</ul>"
    "<h2>Order I would argue for</h2>"
    "<ol>"
    "<li>Bulk permission changes (small, unblocks admin pain).</li>"
    "<li>Saved views (small, visible, low risk).</li>"
    "<li>Ranked search (large, highest reach).</li>"
    "<li>Co-editing (largest, needs its own quarter).</li>"
    "</ol>"
    "<h2>Open</h2>"
    "<p>Does bulk permission change need per-tenant audit granularity, or is one event "
    "per operation enough? That answer changes the effort from 2 to 5.</p>"
)

_BODIES["project-kickoff-notes"] = (
    "<h1>Project Kickoff Notes</h1>"
    "<p><strong>Project:</strong> Atlas notes platform &middot; <strong>Date:</strong> "
    "September &middot; <strong>Attendees:</strong> Alex, Sarah, Marcus, Emily, David, "
    "Olivia</p>"
    "<h2>Why we are doing this</h2>"
    "<p>The current internal tool has no sharing model, no audit trail, and no way to "
    "find anything. Three teams keep their own copies of the same documents. We are "
    "building one system that can be trusted with the content and audited when asked.</p>"
    "<h2>Scope for the first release</h2>"
    "<ul>"
    "<li>Notes with rich text, folders, and per-user stars.</li>"
    "<li>Sharing with READ or WRITE, revocable by the owner only.</li>"
    "<li>Server-side search and filtering.</li>"
    "<li>An admin console for people and structure.</li>"
    "</ul>"
    "<h2>Out of scope</h2>"
    "<ul>"
    "<li>Real-time collaboration.</li>"
    "<li>Mobile clients.</li>"
    "<li>Third-party integrations.</li>"
    "</ul>"
    "<h2>Ways of working</h2>"
    "<ul>"
    "<li>Small pull requests, reviewed within a day.</li>"
    "<li>Design decisions recorded as ADRs, including the ones we reject.</li>"
    "<li>No feature is done without a test that fails when the behaviour is removed.</li>"
    "</ul>"
    "<h2>Risks named on day one</h2>"
    "<p>Permission logic duplicated across endpoints; audit requirements arriving late; "
    "scope creep toward collaboration. Two of the three happened.</p>"
)


_BODIES["security-review-authentication"] = (
    "<h1>Security Review &mdash; Authentication</h1>"
    "<p><strong>Reviewer:</strong> Emily Rodriguez &middot; <strong>Scope:</strong> the "
    "authentication and session path as shipped in 4.7</p>"
    "<h2>Summary</h2>"
    "<p>No critical findings. Two medium findings and three low ones. The overall shape is "
    "sound: identity is resolved once at the edge, every route declares its authentication "
    "in the dependency graph, and no route accepts an identity from a request body.</p>"
    "<h2>What is good</h2>"
    "<ul>"
    "<li>An architecture test enumerates every route and fails if one omits its auth "
    "dependency. The exemption list is itself tested for staleness.</li>"
    "<li>Cookies are <code>HttpOnly</code>, <code>Secure</code> and <code>SameSite=Lax</code>, "
    "and cookie-authenticated writes check the request origin server-side.</li>"
    "<li>Session revocation on deprovisioning is immediate and verified by test.</li>"
    "</ul>"
    "<h2>Findings</h2>"
    "<ol>"
    "<li><strong>Medium &mdash; no absolute session lifetime.</strong> Sessions refresh "
    "indefinitely. A stolen token stays valid as long as it is used. Recommend a 30-day "
    "absolute cap with re-authentication.</li>"
    "<li><strong>Medium &mdash; demo identity is one environment flag from production.</strong> "
    "The flag is refused when <code>ENVIRONMENT=production</code>, but the refusal is "
    "tested only at the settings layer. Recommend a startup assertion that logs loudly when "
    "demo auth is active.</li>"
    "<li><strong>Low &mdash; login errors are distinguishable by timing.</strong> A missing "
    "user returns marginally faster than a wrong password. Constant-time comparison covers "
    "the hash, not the lookup.</li>"
    "<li><strong>Low &mdash; no alert on repeated 401s per account.</strong> Credential "
    "stuffing would be invisible.</li>"
    "<li><strong>Low &mdash; password policy is minimum-length only.</strong> Acceptable for "
    "now given SSO adoption; document the decision rather than leaving it implicit.</li>"
    "</ol>"
    "<h2>Recommendation</h2>"
    "<p>Ship 4.8. Fix the absolute session lifetime before the SOC 2 window, and add the "
    "startup assertion this sprint because it is an hour of work.</p>"
)

_BODIES["security-threat-model"] = (
    "<h1>Security Threat Model</h1>"
    "<p>STRIDE over the four trust boundaries we actually have: the browser, the API, the "
    "database, and the identity provider.</p>"
    "<h2>Assets</h2>"
    "<ul>"
    "<li>Note content, including anything a customer considers confidential.</li>"
    "<li>The permission graph &mdash; who can see what.</li>"
    "<li>Identity and session material.</li>"
    "<li>The audit trail, whose integrity is itself an asset.</li>"
    "</ul>"
    "<h2>Highest-risk threats</h2>"
    "<ol>"
    "<li><strong>Elevation of privilege via a missing ownership check</strong> &mdash; the "
    "single most likely serious bug in this product. Mitigation: every use case asks the "
    "repository for the caller's effective level; a boundary test enumerates note routes.</li>"
    "<li><strong>Information disclosure through error codes</strong> &mdash; returning 403 "
    "for an inaccessible note confirms it exists. Mitigation: 404 for unreadable resources, "
    "403 only when the caller demonstrably has read access.</li>"
    "<li><strong>Stored XSS through note content</strong> &mdash; rich text is HTML. "
    "Mitigation: sanitisation is a domain invariant on construction, and the frontend never "
    "uses raw HTML injection.</li>"
    "<li><strong>Tampering with the audit trail</strong> &mdash; a privileged user editing "
    "history. Mitigation today: append-only by convention. Gap: no hash chain or external "
    "anchor.</li>"
    '<li><strong>Repudiation of a sharing change</strong> &mdash; "I never granted that '
    'access." Mitigation: every grant and revocation is audited with actor and target.</li>'
    "</ol>"
    "<h2>Accepted risks</h2>"
    "<ul>"
    "<li>A database administrator can read all content. Documented; mitigated by access "
    "control and audit of administrative access, not by encryption at rest alone.</li>"
    "<li>No CSRF token; origin checking plus <code>SameSite</code> is the control. Reviewed "
    "and accepted for cookie-authenticated writes.</li>"
    "</ul>"
    "<h2>Review cadence</h2>"
    "<p>Quarterly, and on any change to the permission model. The last full review was "
    "three weeks ago.</p>"
)

_BODIES["incident-response-api-latency"] = (
    "<h1>Incident Response &mdash; API Latency</h1>"
    "<p><strong>Severity:</strong> SEV-2 &middot; <strong>Duration:</strong> 47 minutes "
    "&middot; <strong>Customer impact:</strong> elevated latency, no errors, no data loss</p>"
    "<h2>Timeline (UTC)</h2>"
    "<ul>"
    "<li><strong>14:02</strong> &mdash; p95 write latency alert fires at 1.9&nbsp;s "
    "(baseline 380&nbsp;ms).</li>"
    "<li><strong>14:06</strong> &mdash; on-call acknowledges. Error rate normal; CPU on the "
    "API at 30%. Database CPU at 95%.</li>"
    "<li><strong>14:18</strong> &mdash; slow-query log shows a permission join scanning "
    "without an index on one tenant's data.</li>"
    "<li><strong>14:31</strong> &mdash; hypothesis: a migration dropped and recreated the "
    "index concurrently, leaving it invalid.</li>"
    "<li><strong>14:40</strong> &mdash; index rebuilt; latency recovers to 400&nbsp;ms.</li>"
    "<li><strong>14:49</strong> &mdash; alert clears; incident closed.</li>"
    "</ul>"
    "<h2>Root cause</h2>"
    "<p>A <code>CREATE INDEX CONCURRENTLY</code> failed partway during the previous "
    "release, leaving an invalid index behind. Postgres does not use an invalid index, and "
    "the migration reported success because the failure was in a concurrent transaction "
    "that we did not check.</p>"
    "<h2>What made it worse</h2>"
    "<ul>"
    "<li>No query-level tracing, so the first 20 minutes were spent ruling out the API "
    "rather than the database.</li>"
    "<li>The release notes did not mention the index change.</li>"
    "</ul>"
    "<h2>Actions</h2>"
    "<ol>"
    "<li>Migration verification step: assert every index is valid after upgrade (Sarah).</li>"
    "<li>Repository-layer spans (Sarah).</li>"
    "<li>Release notes must name index and migration changes explicitly (Alex).</li>"
    "</ol>"
)

_BODIES["oauth-integration-notes"] = (
    "<h1>OAuth Integration Notes</h1>"
    "<p>Notes from implementing the authorization-code flow with PKCE for the partner "
    "integration. Kept because the next provider will hit the same edges.</p>"
    "<h2>Flow we implemented</h2>"
    "<ol>"
    "<li>Generate <code>state</code> and a PKCE <code>code_verifier</code>; store both in "
    "the session, never in a URL.</li>"
    "<li>Redirect with <code>code_challenge</code> (S256).</li>"
    "<li>On callback, verify <code>state</code> before exchanging the code. Order matters: "
    "exchanging first and validating later is a CSRF hole.</li>"
    "<li>Exchange the code with the verifier; never send the client secret from a browser.</li>"
    "</ol>"
    "<h2>Mistakes worth not repeating</h2>"
    "<ul>"
    "<li>We initially compared <code>state</code> with <code>==</code>. Use a constant-time "
    "compare even for this; it costs nothing.</li>"
    "<li>We logged the raw callback URL, which included the code. Codes are single-use but "
    "still credentials &mdash; redact them.</li>"
    "<li>We assumed <code>email_verified</code> was always present. It is optional, and "
    "treating absent as true is an account-takeover path.</li>"
    "</ul>"
    "<h2>Token handling</h2>"
    "<p>Access tokens live in memory only, never in <code>localStorage</code>. Refresh "
    "tokens are server-side and bound to the session. The provider's refresh token is "
    "encrypted at rest and never returned to the client.</p>"
    "<h2>Open</h2>"
    "<p>Do we support provider-initiated logout? The spec allows it, our implementation "
    "ignores it, and a partner has asked. Low priority, but it is a real gap in the "
    "contract.</p>"
)

_BODIES["api-error-handling-standards"] = (
    "<h1>API Error Handling Standards</h1>"
    "<p>The rules every endpoint follows, and the reasoning behind the ones people "
    "question.</p>"
    "<h2>Codes</h2>"
    "<ul>"
    "<li><strong>400</strong> &mdash; malformed request: bad JSON, wrong type, missing "
    "required field.</li>"
    "<li><strong>401</strong> &mdash; no identity, or an identity we cannot verify.</li>"
    "<li><strong>403</strong> &mdash; identity known, permission insufficient <em>and the "
    "caller can already see the resource exists</em>.</li>"
    "<li><strong>404</strong> &mdash; the resource does not exist, or the caller cannot "
    "read it. These are deliberately indistinguishable.</li>"
    "<li><strong>409</strong> &mdash; version conflict on an update. Never silently "
    "last-write-wins.</li>"
    "<li><strong>422</strong> &mdash; well-formed but invalid: a blank title, a name over "
    "the length limit.</li>"
    "<li><strong>429</strong> &mdash; rate limited, with <code>Retry-After</code>.</li>"
    "</ul>"
    "<h2>Why 404 and not 403</h2>"
    "<p>A 403 on a note you cannot read confirms that the note exists and that you are not "
    "its owner. Enumerating ids then becomes a way to discover content. The split is "
    "tested at the boundary, not left to reviewers to remember.</p>"
    "<h2>Body shape</h2>"
    '<pre><code>{\n  "detail": "human readable, safe to show",\n  "code": '
    '"machine_readable",\n  "fields": {"title": "must not be blank"}\n}</code></pre>'
    "<p><code>detail</code> is safe to show a user. It never contains a stack trace, a SQL "
    "fragment, or an internal identifier that is not already in the URL.</p>"
    "<h2>Anti-patterns we have removed</h2>"
    "<ul>"
    '<li>200 with <code>{"ok": false}</code>. Clients cannot branch on that reliably.</li>'
    "<li>Different codes for the same condition on different routes.</li>"
    "<li>Leaking which field failed validation for an unauthenticated caller.</li>"
    "</ul>"
)

_BODIES["database-migration-plan"] = (
    "<h1>Database Migration Plan</h1>"
    "<p>Plan for retiring the legacy note store. Written to be executable by somebody who "
    "was not in the design discussion.</p>"
    "<h2>Phases</h2>"
    "<ol>"
    "<li><strong>Backfill (done).</strong> Every legacy note copied to the new schema, "
    "with a checksum per note.</li>"
    "<li><strong>Dual write (done).</strong> Writes go to both stores; reads serve from "
    "the new one. Drift is measured nightly.</li>"
    "<li><strong>Verification (in progress).</strong> Re-checksum 100% of notes weekly. "
    "Two consecutive clean weeks is the exit criterion.</li>"
    "<li><strong>Read cutover (done).</strong> Legacy reads disabled behind a flag.</li>"
    "<li><strong>Write cutover.</strong> Disable the dual write, keep the legacy store "
    "read-only for 30 days.</li>"
    "<li><strong>Decommission.</strong> Drop the legacy tables after the retention window.</li>"
    "</ol>"
    "<h2>Rollback at each phase</h2>"
    "<ul>"
    "<li>Backfill: drop the new tables; nothing depends on them.</li>"
    "<li>Dual write: re-enable legacy reads; both stores are consistent.</li>"
    "<li>Write cutover: re-enable dual write. This is the last cheap rollback; after "
    "decommission there is none.</li>"
    "</ul>"
    "<h2>Risks</h2>"
    "<ul>"
    "<li><strong>Notes edited during verification.</strong> Checksums must be computed on "
    "the same snapshot, or the comparison is noise.</li>"
    "<li><strong>Attachments.</strong> The legacy store has attachments we never migrated. "
    "Confirm with product whether they are in scope before decommission.</li>"
    "<li><strong>Time.</strong> The 30-day read-only window is a product decision, not an "
    "engineering one.</li>"
    "</ul>"
)

_BODIES["performance-testing-results"] = (
    "<h1>Performance Testing Results</h1>"
    "<p>Load test against staging, 200 concurrent users, 30 minutes, read-heavy mix "
    "(80/20 read/write) matching production telemetry.</p>"
    "<h2>Headline numbers</h2>"
    "<ul>"
    "<li><strong>Throughput:</strong> 940 requests/second sustained, no errors.</li>"
    "<li><strong>Read p95:</strong> 118&nbsp;ms (target 120).</li>"
    "<li><strong>Write p95:</strong> 205&nbsp;ms (target 150 &mdash; missed).</li>"
    "<li><strong>Database CPU:</strong> 78% at peak.</li>"
    "</ul>"
    "<h2>Where the write time goes</h2>"
    "<ol>"
    "<li>Permission check join &mdash; 95&nbsp;ms.</li>"
    "<li>Row update plus version check &mdash; 40&nbsp;ms.</li>"
    "<li>Sanitisation of the note body &mdash; 25&nbsp;ms for a 4&nbsp;KB note, linear "
    "with size.</li>"
    "<li>Serialisation and response &mdash; 20&nbsp;ms.</li>"
    "</ol>"
    "<h2>Interpretation</h2>"
    "<p>The write target is missed for one reason: the permission join. The index fix "
    "should remove most of it. Sanitisation cost is real but acceptable; a 64&nbsp;KB note "
    "would spend 400&nbsp;ms in it, which is worth knowing before someone pastes a "
    "spreadsheet into a note.</p>"
    "<h2>What this test does not cover</h2>"
    "<ul>"
    "<li>Tenant isolation at scale &mdash; one tenant's data was 40% of the set.</li>"
    "<li>Concurrent edits to the same note, which exercise the version-conflict path.</li>"
    "<li>Cold cache. Every run started warm.</li>"
    "</ul>"
)

_BODIES["frontend-component-strategy"] = (
    "<h1>Frontend Component Strategy</h1>"
    "<p>Personal notes on how the UI is put together and where I would take it. Not a "
    "proposal yet.</p>"
    "<h2>Current shape</h2>"
    "<p>All application state lives in one hook, <code>useWorkspace</code>. Components are "
    "presentational and receive what they need. This has been the right call: there is one "
    "place to look when the UI is wrong, and no component can invent a second source of "
    "truth.</p>"
    "<h2>What I would change</h2>"
    "<ol>"
    "<li><strong>Split <code>useWorkspace</code> by concern.</strong> It is approaching "
    "400 lines and mixing selection, search, permissions and stars. Three hooks behind one "
    "facade would keep the single source of truth without one giant file.</li>"
    "<li><strong>Extract the table.</strong> The note list has three modes and the row "
    "component has grown a menu, a star and a badge. A generic table with a column "
    "definition would cut duplication.</li>"
    "<li><strong>Storybook, or something like it.</strong> Visual review currently means "
    "running the app and clicking. That is why two spacing bugs shipped.</li>"
    "</ol>"
    "<h2>What I would not change</h2>"
    "<ul>"
    "<li>No global state library. The problem is not global state; it is one hook doing "
    "five things.</li>"
    "<li>No CSS framework migration. The design tokens are fine and a rewrite would "
    "consume a quarter for no user-visible change.</li>"
    "<li>No component library. The custom components are small and the accessibility "
    "behaviour is ours.</li>"
    "</ul>"
)

_BODIES["developer-onboarding"] = (
    "<h1>Developer Onboarding</h1>"
    "<p>Read this before your first pull request. It is the guide I wish I had.</p>"
    "<h2>Day one</h2>"
    "<ol>"
    "<li>Clone, create the virtualenv, install dependencies, run the test suite. It should "
    "be green before you change anything.</li>"
    "<li>Start the API and the web app against the seeded demo database. Log in as one of "
    "the demo identities and create a note. You now know the product works on your "
    "machine.</li>"
    "<li>Read <code>AGENTS.md</code>. It records the things that are easy to get wrong "
    "here, which is most of what you need on day one.</li>"
    "</ol>"
    "<h2>How we work</h2>"
    "<ul>"
    "<li>Small pull requests. If a review needs more than 20 minutes, the change is too "
    "big.</li>"
    "<li>Every behaviour change comes with a test that fails when the behaviour is "
    "removed. Mutation-test the guard you just added; if the mutant survives, the test is "
    "decoration.</li>"
    "<li>Architecture decisions go in an ADR, including the options rejected and why.</li>"
    "<li>Run the gates exactly as CI does, not a scoped version of them.</li>"
    "</ul>"
    "<h2>The five things that will bite you</h2>"
    "<ol>"
    "<li>CORS ships with an empty allowlist. A browser error that looks like a network "
    "failure is usually this.</li>"
    '<li>Inaccessible resources return 404, not 403. That is deliberate; do not "fix" '
    "it.</li>"
    "<li>Note content is sanitised in the domain. Never bypass it, and never inject raw "
    "HTML in the frontend.</li>"
    "<li>Optimistic concurrency: an update needs the current version, and a stale one is "
    "409. Preserve the user's draft.</li>"
    "<li>The frontend fake API mirrors server authorization by hand. If you change server "
    "rules, change the fake in the same commit.</li>"
    "</ol>"
    "<h2>Who to ask</h2>"
    "<p>Sarah for backend and data, David for the frontend, Emily for anything security "
    "adjacent, Marcus for why a feature exists at all. Asking is faster than guessing.</p>"
)

_BODIES["research-distributed-systems"] = (
    "<h1>Research &mdash; Distributed Systems</h1>"
    "<p>Reading notes, kept for my own reference. Mostly things I expect to need when we "
    "add a background job runner.</p>"
    "<h2>Consensus</h2>"
    "<p>Raft is understandable in an afternoon and implementable correctly in about a "
    "month, which is a month we should not spend. The practical lesson is not the "
    "algorithm; it is that a leader lease plus idempotent operations covers most of what "
    "we actually need.</p>"
    "<h2>Idempotency</h2>"
    "<p>The single most useful pattern for us: every mutating operation carries a "
    "client-generated key, and the server records it. A retry then returns the original "
    "result instead of applying the change twice. This matters the moment we have "
    "webhooks.</p>"
    "<h2>Exactly-once</h2>"
    "<p>Exactly-once delivery does not exist; exactly-once <em>effects</em> do, via "
    "idempotency plus a durable log. Anyone claiming otherwise is selling something.</p>"
    "<h2>Clock skew</h2>"
    "<p>Do not order events by wall-clock timestamps across machines. Use a sequence "
    "number from the log, or a hybrid logical clock if you must have timestamps. We "
    "already store UTC everywhere, which is necessary but not sufficient.</p>"
    "<h2>Backpressure</h2>"
    "<p>A queue without a bound is a memory leak with extra steps. Every queue in a design "
    "should state its bound and what happens when it is reached.</p>"
    "<h2>To read next</h2>"
    "<ul>"
    "<li>The original Dynamo paper &mdash; for the failure modes, not the design.</li>"
    "<li>Anything on write-ahead logging that predates the cloud.</li>"
    "<li>Kleppmann's book, properly, rather than the chapters I skimmed.</li>"
    "</ul>"
)

_BODIES["adr-event-driven-architecture"] = (
    "<h1>ADR &mdash; Event-Driven Architecture</h1>"
    "<p><strong>Status:</strong> proposed &middot; <strong>Date:</strong> this quarter "
    "&middot; <strong>Deciders:</strong> Alex, Sarah, Emily</p>"
    "<h2>Context</h2>"
    "<p>Several features want to react to a change without being in the request path: "
    "audit export notifications, webhook delivery, search index updates, and the retention "
    "sweeper. Today each is either synchronous inside the request or does not exist.</p>"
    "<h2>Decision</h2>"
    "<p>Adopt an outbox table in the same transaction as the mutation, with a single "
    "poller process draining it to handlers. Not a message broker, not Kafka.</p>"
    "<h2>Why not a broker</h2>"
    "<ul>"
    "<li>Operational cost: another system to run, monitor and secure, for a volume of a "
    "few hundred events per minute.</li>"
    "<li>We already have the hard part &mdash; transactional writes. The outbox preserves "
    "that guarantee; a broker requires us to publish after commit and handle the gap.</li>"
    "<li>Reversibility: an outbox is a table. If it stops being enough, the events are "
    "already durable and can be forwarded to a broker later.</li>"
    "</ul>"
    "<h2>Consequences</h2>"
    "<ul>"
    "<li>Handlers must be idempotent; the poller can deliver at least once.</li>"
    "<li>Event ordering is per-aggregate, not global.</li>"
    "<li>Dead-letter handling is required from day one, not later.</li>"
    "<li>The audit trail becomes a consumer rather than an inline write &mdash; which "
    "changes its atomicity story and must not weaken it.</li>"
    "</ul>"
    "<h2>Alternatives considered</h2>"
    "<p>Synchronous side effects (rejected: couples availability), a managed broker "
    "(rejected: cost and operational surface), and doing nothing (rejected: the retention "
    "sweeper is a compliance requirement).</p>"
)

_BODIES["deployment-validation-checklist"] = (
    "<h1>Deployment Validation Checklist</h1>"
    "<p>Post-deploy validation for the platform. Separate from the release checklist: that "
    "one is about <em>how</em> to deploy, this one is about <em>whether it worked</em>.</p>"
    "<h2>Infrastructure</h2>"
    "<ul>"
    "<li>[ ] Every container reports healthy, not merely running.</li>"
    "<li>[ ] Health and readiness endpoints answer within 200&nbsp;ms.</li>"
    "<li>[ ] Database migrations at head; no invalid indexes.</li>"
    "</ul>"
    "<h2>Functional</h2>"
    "<ul>"
    "<li>[ ] Create, read, update and delete a note as the owner.</li>"
    "<li>[ ] Share a note READ; the recipient sees it and cannot edit.</li>"
    "<li>[ ] Share the same note WRITE; the recipient can edit.</li>"
    "<li>[ ] Revoke; the recipient loses access immediately.</li>"
    "<li>[ ] A private note is invisible to a second identity (404, not 403).</li>"
    "<li>[ ] Star a shared note as the recipient; it appears in their Starred view and "
    "not in the owner's.</li>"
    "</ul>"
    "<h2>Admin</h2>"
    "<ul>"
    "<li>[ ] An admin can list members and change a role.</li>"
    "<li>[ ] A non-admin sees no admin controls and receives 403 on the API.</li>"
    "<li>[ ] The audit trail records the role change with the actor.</li>"
    "</ul>"
    "<h2>Performance</h2>"
    "<ul>"
    "<li>[ ] p95 latency within 20% of the pre-deploy baseline for 10 minutes.</li>"
    "<li>[ ] Error rate at baseline; no new 5xx classes.</li>"
    "</ul>"
)

_BODIES["action-items-platform-migration"] = (
    "<h1>Action Items &mdash; Platform Migration</h1>"
    "<p>Living list from the migration working group. Updated after each session; anything "
    "older than two weeks without movement gets escalated.</p>"
    "<h2>Open</h2>"
    "<ul>"
    "<li><strong>Verify attachments scope</strong> &mdash; product decision needed before "
    "decommission. Owner: Marcus. Due: this week.</li>"
    "<li><strong>Checksum job on a consistent snapshot</strong> &mdash; current job reads "
    "live, so the comparison is noisy. Owner: Sarah.</li>"
    "<li><strong>30-day read-only window sign-off</strong> &mdash; legal plus product. "
    "Owner: Alex.</li>"
    "<li><strong>Decommission runbook</strong> &mdash; written, not reviewed. Owner: David.</li>"
    "</ul>"
    "<h2>Closed this week</h2>"
    "<ul>"
    "<li>Read cutover behind a flag &mdash; done, flag at 100% for internal tenants.</li>"
    "<li>Drift alert threshold tuned &mdash; was too noisy at one note per night.</li>"
    "</ul>"
    "<h2>Risks to the date</h2>"
    "<p>The attachments question is the one that can move the decommission date. "
    "Everything else is execution.</p>"
)

_BODIES["research-customer-usage-trends"] = (
    "<h1>Research &mdash; Customer Usage Trends</h1>"
    "<p>Analysis of six months of (aggregated, non-identifying) usage data, to inform the "
    "roadmap discussion.</p>"
    "<h2>Findings</h2>"
    "<ul>"
    "<li><strong>Sharing is bimodal.</strong> 60% of accounts never share a note; the top "
    "10% share heavily and would pay for better controls. There is very little middle.</li>"
    "<li><strong>Folders are used by 45% of accounts</strong>, and those accounts have 3x "
    "the note count. Folders correlate with retention, not with plan size.</li>"
    "<li><strong>Stars are a search substitute.</strong> Accounts that star heavily search "
    "less. Starring is how people re-find things they know exist.</li>"
    "<li><strong>Session length peaks at 09:00 local</strong> and the median session is 7 "
    "minutes &mdash; this is a tool people dip into, not one they live in.</li>"
    "</ul>"
    "<h2>Implications</h2>"
    "<ol>"
    "<li>Saved views may matter more than ranked search for the dipping-in use case.</li>"
    "<li>Folder improvements have outsized retention value relative to their cost.</li>"
    "<li>Sharing controls are an enterprise feature, not a general one &mdash; price and "
    "prioritise accordingly.</li>"
    "</ol>"
    "<h2>Caveats</h2>"
    "<p>Six months is not a trend, and the sample skews toward accounts created after the "
    "onboarding change. Treat these as hypotheses with supporting data, not conclusions.</p>"
)

_BODIES["reading-list-career-plan"] = (
    "<h1>Reading List &amp; Career Plan</h1>"
    "<p>Personal. Half reading list, half where I want to be in two years.</p>"
    "<h2>Reading</h2>"
    "<ul>"
    "<li>Finish the analytics engineering book &mdash; the chapter on modelling slowly "
    "changing dimensions is directly relevant to the retention work.</li>"
    "<li>Two papers on experiment design. We keep shipping features without a way to tell "
    "whether they helped.</li>"
    "<li>Something non-technical. The last three books were all work.</li>"
    "</ul>"
    "<h2>Skills</h2>"
    "<ul>"
    "<li>SQL beyond <code>GROUP BY</code> &mdash; window functions properly, not "
    "copy-pasted.</li>"
    "<li>One dashboard tool well enough to stop asking engineering for charts.</li>"
    "<li>Writing: shorter documents, earlier drafts, fewer hedges.</li>"
    "</ul>"
    "<h2>Two-year plan</h2>"
    "<ol>"
    "<li>Own the analytics for one product area end to end, including the questions we ask "
    "rather than only the answers.</li>"
    "<li>Present at least twice to the leadership group; the first one is the hard one.</li>"
    "<li>Mentor somebody on the analyst side, the way Sarah mentored me.</li>"
    "</ol>"
)

_BODIES["integration-notes-partner-api"] = (
    "<h1>Integration Notes &mdash; Partner API</h1>"
    "<p>My working notes for the partner integration. Kept private because it contains "
    "their contact details and my own to-do list.</p>"
    "<h2>Environment</h2>"
    "<ul>"
    "<li>Sandbox base URL issued per partner; tokens expire in 24 hours.</li>"
    "<li>Rate limit: 60 requests per minute per token. They do not publish this; I "
    "measured it after the third 429.</li>"
    "<li>No webhook support yet &mdash; we poll every five minutes.</li>"
    "</ul>"
    "<h2>Quirks</h2>"
    "<ul>"
    "<li><code>updated_since</code> is inclusive, so paginating by it re-delivers the "
    "boundary record. De-duplicate on id.</li>"
    "<li>Timestamps are in local time with no offset. Assume UTC and verify against a known "
    "record.</li>"
    "<li>A 200 can still contain a per-record error array. Check the body, not only the "
    "status.</li>"
    "</ul>"
    "<h2>To do</h2>"
    "<ol>"
    "<li>Ask them about webhooks again &mdash; polling is not going to scale past the pilot.</li>"
    "<li>Write the retry logic with jitter; currently it retries in lockstep.</li>"
    "<li>Confirm whether deleted records appear in the feed at all.</li>"
    "</ol>"
)

_BODIES["weekly-status-external-delivery"] = (
    "<h1>Weekly Status &mdash; External Delivery</h1>"
    "<p><strong>Week:</strong> this week &middot; <strong>Partner:</strong> Northwind "
    "Logistics &middot; <strong>Status:</strong> on track</p>"
    "<h2>Done</h2>"
    "<ul>"
    "<li>Sandbox integration passing end to end for create, update and delete.</li>"
    "<li>Rate-limit handling added after the 429 findings.</li>"
    "<li>Handover document drafted for their team.</li>"
    "</ul>"
    "<h2>Next</h2>"
    "<ul>"
    "<li>Pilot with three of their sites next week.</li>"
    "<li>Webhook question raised again; they are evaluating.</li>"
    "<li>Confirm the deletion semantics with their data team.</li>"
    "</ul>"
    "<h2>Blocked</h2>"
    "<p>Nothing blocking. The one risk is that their sandbox resets nightly, so long-running "
    "test scenarios need to be short.</p>"
    "<h2>Notes for the internal team</h2>"
    "<p>Their data model has no concept of folders, so everything maps to a flat list. If "
    "the pilot succeeds, we should discuss whether the integration needs a folder mapping "
    "or whether flat is acceptable to them.</p>"
)


_BODIES["incident-response-runbook-v1"] = (
    "<h1>Incident Response Runbook &mdash; v1</h1>"
    "<p><strong>Status:</strong> superseded by v2 &middot; <strong>Owner:</strong> Sarah Chen</p>"
    "<h2>First response</h2>"
    "<ol>"
    "<li>Page the on-call engineer and open an incident channel.</li>"
    "<li>Confirm the customer impact from the status page and the API error rate.</li>"
    "<li>If latency is above two seconds, roll back the last deploy before investigating.</li>"
    "<li>Post an update every fifteen minutes until the incident is closed.</li>"
    "</ol>"
    "<h2>Known gaps</h2>"
    "<p>This version assumes a single region and a manual rollback. It does not cover the "
    "partner-facing Beacon endpoints, and the escalation path stops at the platform team.</p>"
    "<h2>Communication</h2>"
    "<p>Use the incident channel for the running timeline. The incident commander posts a "
    "status update every fifteen minutes, and the platform lead owns the internal summary. "
    "Do not speculate about the cause in customer-facing channels until the timeline is "
    "confirmed.</p>"
    "<h2>Rollback</h2>"
    "<p>Redeploy the previous image and verify the health endpoint before closing the "
    "rollback. If the previous image is also unhealthy, escalate to the engineering "
    "director and treat the incident as a platform-wide outage.</p>"
)

_BODIES["incident-response-runbook-v2"] = (
    "<h1>Incident Response Runbook &mdash; v2</h1>"
    "<p><strong>Status:</strong> current &middot; <strong>Owner:</strong> Sarah Chen &middot; "
    "<strong>Supersedes:</strong> v1</p>"
    "<h2>First response</h2>"
    "<ol>"
    "<li>Page the on-call engineer and open an incident channel. Name an incident commander.</li>"
    "<li>Check the Beacon partner endpoints and the internal API separately; they fail "
    "independently.</li>"
    "<li>Roll back the last deploy if the error budget burn rate is above 10x. Otherwise "
    "stabilise forward.</li>"
    "<li>Notify the squadron operations lead and the partner liaison within ten minutes.</li>"
    "</ol>"
    "<h2>Escalation</h2>"
    "<p>Platform on-call &rarr; squadron operations lead &rarr; engineering director. The "
    "partner liaison owns external communication and must approve any public status update.</p>"
    "<h2>After the incident</h2>"
    "<p>Write a retrospective within two business days. Capture the timeline, the customer "
    "impact, the contributing factors and the follow-up actions with owners.</p>"
)

_BODIES["incident-response-retrospective"] = (
    "<h1>Incident Response Retrospective</h1>"
    "<p><strong>Derived from:</strong> Incident Response Runbook &mdash; v2 &middot; "
    "<strong>Owner:</strong> Sarah Chen</p>"
    "<h2>What happened</h2>"
    "<p>A partner endpoint slowed down after a schema change. The v1 runbook sent the "
    "responder down a single-region rollback path that did not address the partner route.</p>"
    "<h2>What worked</h2>"
    "<ul>"
    "<li>The incident commander role kept updates regular.</li>"
    "<li>Separating partner and internal error rates found the failing route quickly.</li>"
    "</ul>"
    "<h2>Timeline</h2>"
    "<ul>"
    "<li>09:12 &mdash; partner latency alert fires; on-call acknowledges.</li>"
    "<li>09:18 &mdash; incident channel opened; incident commander named.</li>"
    "<li>09:26 &mdash; partner and internal error rates separated; failing route identified.</li>"
    "<li>09:41 &mdash; rollback of the schema change begins.</li>"
    "<li>10:05 &mdash; partner latency back within the error budget; incident closed.</li>"
    "</ul>"
    "<h2>Actions</h2>"
    "<ol>"
    "<li>Update the runbook to cover partner routes (done in v2).</li>"
    "<li>Add a dashboard panel for per-partner latency and error rate.</li>"
    "<li>Rehearse the escalation path with the squadron operations team next quarter.</li>"
    "</ol>"
)


# ---------------------------------------------------------------------------
# Atlas Platform Modernization: the curated release-readiness corpus
# ---------------------------------------------------------------------------
# These notes are the evidence behind the primary Ask Bluestaq question. They
# are deliberately interconnected: the Q4 review cites the technical,
# operational, security and product evidence, and the older release review is
# kept only as a superseded comparison. Every fact here is fictional demo data,
# not a production claim.

_ATLAS_BODIES: dict[str, str] = {}

_ATLAS_BODIES["atlas-project-charter"] = (
    "<h1>Atlas Platform &mdash; Project Charter</h1>"
    "<p><strong>Sponsor:</strong> Alex Morgan &middot; <strong>Owner:</strong> "
    "Sarah Chen &middot; <strong>Status:</strong> active</p>"
    "<p>Atlas Platform Modernization replaces the legacy note store and the "
    "release pipeline around it. The release is gated on four outcomes: write "
    "performance inside the 150 ms p95 target, a verified legacy migration, "
    "observability that can attribute failures to a tenant, and security and "
    "retention sign-offs Legal will accept.</p>"
    "<h2>Scope</h2>"
    "<ul>"
    "<li>Move notes, folders, attachments and permissions without a "
    "customer-visible incident.</li>"
    "<li>Retire the legacy read path after a 30-day read-only window.</li>"
    "<li>Publish customer commitments only after the readiness review "
    "closes.</li>"
    "</ul>"
    "<h2>Out of scope</h2>"
    "<p>Board sharing, cross-tenant collaboration and a public API version "
    "bump are deferred.</p>"
)

_ATLAS_BODIES["q4-release-readiness-review"] = (
    "<h1>Q4 Release Readiness Review</h1>"
    "<p><strong>Chair:</strong> Alex Morgan &middot; <strong>Date:</strong> "
    "2026-11-29 &middot; <strong>Decision:</strong> no-go pending evidence</p>"
    "<p>We reviewed the Atlas Platform release against the charter. The release "
    "is <strong>not ready</strong>: write p95 is 205 ms against a 150 ms "
    "target, legacy migration verification is in progress, and observability "
    "still has a per-tenant blind spot. Security has not signed the retention "
    "decision, and Product cannot confirm customer commitments until those "
    "items close.</p>"
    "<h2>Open items</h2>"
    "<ul>"
    "<li><strong>Performance:</strong> write path p95 is 205 ms; the "
    "permission join is the leading hypothesis. Owner: Sarah.</li>"
    "<li><strong>Migration:</strong> attachment scope and checksum "
    "verification remain incomplete; the 30-day read-only sign-off is pending "
    "Legal. Owner: Priya.</li>"
    "<li><strong>Observability:</strong> no deployment markers and no "
    "client-side error reporting; per-tenant error visibility is an "
    "observability gap. Owner: David.</li>"
    "<li><strong>Security and retention:</strong> the retention decision is "
    "not yet approved; identity-control evidence needs review. Owner: "
    "Emily.</li>"
    "<li><strong>Product:</strong> the customer brief marks two commitments "
    "at risk; do not promise a date until the technical items close. Owner: "
    "Marcus.</li>"
    "</ul>"
    "<p>This review supersedes the Historical Release Review. Evidence is "
    "linked from the related notes; each finding must keep its source.</p>"
)

_ATLAS_BODIES["write-performance-test-results"] = (
    "<h1>Write Performance Test Results</h1>"
    "<p><strong>Owner:</strong> Sarah Chen &middot; <strong>Environment:</strong> "
    "production-shaped load test &middot; <strong>Result:</strong> missed the "
    "target</p>"
    "<p>The write path p95 is <strong>205 ms</strong> against a "
    "<strong>150 ms</strong> target. The notes-list and read paths are inside "
    "their budgets, so this is a write-path problem, not a general query "
    "problem. The regression appears when a write fans out to the permission "
    "join, which is index-starved on note_permissions(note_id, user_id).</p>"
    "<h2>Evidence</h2>"
    "<ul>"
    "<li>Write p95: 205 ms (target 150 ms); p99: 410 ms.</li>"
    "<li>List p95: 84 ms (target 120 ms). Read p95: 96 ms.</li>"
    "<li>Throughput: 240 writes/s at 8 workers; error rate 0.0%.</li>"
    "<li>The staging run was 198 ms, so the gap is not one bad production "
    "node.</li>"
    "</ul>"
    "<h2>Remediation</h2>"
    "<p>Add the composite permission index, batch the permission lookup, and "
    "re-run the load test. Owner: Sarah. This is in progress and is a release "
    "blocker.</p>"
)

_ATLAS_BODIES["notes-list-performance-baseline"] = (
    "<h1>Notes List Performance Baseline</h1>"
    "<p><strong>Owner:</strong> David Kim &middot; <strong>Date:</strong> "
    "2026-11-10</p>"
    "<p>The notes list is not the bottleneck. With 400 notes and the default "
    "page size, list p95 is 84 ms against a 120 ms target; search p95 is "
    "110 ms. The query plan uses the owner and permission indexes. The write "
    "path is a separate result: do not read this baseline as evidence that "
    "write latency is healthy.</p>"
    "<ul>"
    "<li>List p95: 84 ms; p99: 140 ms.</li>"
    "<li>Search p95: 110 ms for a two-term query.</li>"
    "<li>Folder-filtered list p95: 61 ms.</li>"
    "</ul>"
    "<p>The baseline was captured with the same fixture the write test uses, so "
    "the two results are comparable: the list query is not hiding a write-path "
    "regression, and the write test is not measuring a cold cache. Re-run both "
    "after the permission-index change before quoting either number.</p>"
)

_ATLAS_BODIES["legacy-store-migration-plan"] = (
    "<h1>Legacy Store Migration Plan</h1>"
    "<p><strong>Owner:</strong> Priya Nair &middot; <strong>Status:</strong> "
    "in progress</p>"
    "<p>We will move notes, folders, attachments and permissions in three "
    "passes: dual-write, backfill, then cutover. The legacy store stays "
    "read-only for 30 days after cutover. The plan is not complete until "
    "attachment scope is verified, checksums match on a consistent snapshot, "
    "and the decommission runbook is rehearsed.</p>"
    "<h2>Remaining work</h2>"
    "<ul>"
    "<li>Attachment scope verification: in progress; shared attachments may "
    "be out of scope.</li>"
    "<li>Checksum job: first full run matched 98.6% of notes; failures are "
    "under investigation.</li>"
    "<li>30-day read-only sign-off: pending Legal and Product.</li>"
    "<li>Rollback: the dual-write path is the rollback; it has not been "
    "rehearsed at production volume.</li>"
    "</ul>"
    "<p>Owner: Priya. The migration is a release prerequisite, not a "
    "post-release cleanup.</p>"
)

_ATLAS_BODIES["attachment-scope-verification"] = (
    "<h1>Attachment Scope Verification</h1>"
    "<p><strong>Owner:</strong> Priya Nair &middot; <strong>Status:</strong> "
    "open question</p>"
    "<p>We verified that note bodies migrate, but attachment scope is not "
    "closed. Shared attachments are referenced by more than one note, and the "
    "legacy store does not record an owner for every blob. Migrating them as "
    "note-owned copies would duplicate storage; migrating them as shared blobs "
    "requires a reference count the new store does not have.</p>"
    "<ul>"
    "<li>Verified: 100% of note bodies and folder rows have a migration "
    "mapping.</li>"
    "<li>Not verified: 1,240 shared attachment blobs and 86 orphan blobs.</li>"
    "<li>Decision needed: copy-on-write per note, or a shared blob table with "
    "reference counts.</li>"
    "</ul>"
    "<p>Owner: Priya. Do not decommission the legacy attachment store until "
    "this is resolved.</p>"
)

_ATLAS_BODIES["checksum-job-results"] = (
    "<h1>Checksum Job Results</h1>"
    "<p><strong>Owner:</strong> David Kim &middot; <strong>Run:</strong> "
    "2026-11-30 &middot; <strong>Result:</strong> 98.6% match</p>"
    "<p>The checksum job compares a SHA-256 of each note's canonical body "
    "before and after migration. The first full run matched 98.6% of notes. "
    "The 14 mismatches are all notes edited during the run, which is expected "
    "on a live store but means the job must read a consistent snapshot before "
    "it can be a sign-off.</p>"
    "<ul>"
    "<li>Notes checked: 400. Matches: 394. Mismatches: 6, all edited during "
    "the run.</li>"
    "<li>Attachments: not checksummed; scope is unresolved.</li>"
    "<li>Next run: consistent snapshot, then a second pass for "
    "attachments.</li>"
    "</ul>"
    "<p>Owner: David. A 98.6% result is evidence of progress, not a completed "
    "verification. The second run is scheduled after the attachment scope "
    "decision.</p>"
)

_ATLAS_BODIES["thirty-day-read-only-signoff"] = (
    "<h1>30-Day Read-Only Sign-off</h1>"
    "<p><strong>Owner:</strong> Emily Rodriguez &middot; <strong>Status:</strong> "
    "pending Legal</p>"
    "<p>The legacy store will stay read-only for 30 days after cutover so we "
    "can compare reads and roll back without data loss. Security supports the "
    "window; Legal has not signed the retention exception that keeps the "
    "legacy copies readable for that period.</p>"
    "<ul>"
    "<li>Product: approved the customer-facing window.</li>"
    "<li>Security: approved, subject to audit logging.</li>"
    "<li>Legal: pending; the retention exception is with counsel.</li>"
    "<li>Operations: the runbook assumes the window starts at cutover, not at "
    "the first customer notice.</li>"
    "</ul>"
    "<p>Owner: Emily. The release cannot claim the migration is closed until "
    "this sign-off lands. The window is a read-only comparison, not a second "
    "write path.</p>"
)

_ATLAS_BODIES["legacy-store-decommission-runbook"] = (
    "<h1>Legacy Store Decommission Runbook</h1>"
    "<p><strong>Owner:</strong> Priya Nair &middot; <strong>Status:</strong> "
    "draft for review</p>"
    "<p>The runbook covers: freeze legacy writes, verify dual-write lag is "
    "zero, run the final checksum, switch reads, keep the legacy store "
    "read-only for 30 days, then drop the tables. Rollback is the dual-write "
    "path; it is documented but has not been rehearsed at production "
    "volume.</p>"
    "<h2>Prerequisites</h2>"
    "<ul>"
    "<li>Checksum sign-off on a consistent snapshot.</li>"
    "<li>Attachment scope decision and migration.</li>"
    "<li>30-day read-only sign-off from Legal.</li>"
    "<li>Rollback rehearsal with the on-call team.</li>"
    "</ul>"
    "<p>Owner: Priya. The runbook is not approved for execution. Success means "
    "the legacy store is gone and the dual-write adapter is removed in the same "
    "change window; leaving either behind keeps a second source of truth "
    "alive.</p>"
)

_ATLAS_BODIES["observability-gap-assessment"] = (
    "<h1>Observability Gap Assessment</h1>"
    "<p><strong>Owner:</strong> David Kim &middot; <strong>Status:</strong> "
    "open</p>"
    "<p>We have repository and query spans, but they are not enough to "
    "release with confidence. There are no deployment markers, so a latency "
    "change cannot be tied to a deploy. Per-tenant error visibility is "
    "missing: a failing tenant looks like a global error rate. Client-side "
    "errors are not reported at all, which is an observability blind spot.</p>"
    "<ul>"
    "<li>Repository and query spans: present, sampled at 10%.</li>"
    "<li>Deployment markers: missing.</li>"
    "<li>Per-tenant error visibility: missing; errors are aggregated "
    "globally.</li>"
    "<li>Client-side error reporting: missing.</li>"
    "</ul>"
    "<p>Owner: David. These gaps affect release confidence even when the "
    "service is healthy. Each gap has a named owner in the Q4 review.</p>"
)

_ATLAS_BODIES["security-control-assessment"] = (
    "<h1>Security Control Assessment</h1>"
    "<p><strong>Owner:</strong> Emily Rodriguez &middot; "
    "<strong>Classification:</strong> internal security</p>"
    "<p>The Atlas release adds tenant-scoped team grants and an external AI "
    "disclosure path. This assessment covers session lifetime, demo-identity "
    "protection, audit coverage and the retention decision. Two controls are "
    "implemented; two need evidence before release.</p>"
    "<h2>Implemented</h2>"
    "<ul>"
    "<li>Absolute session lifetime is enforced at 12 hours; refresh does not "
    "extend it.</li>"
    "<li>Demo identity is refused when the environment is production.</li>"
    "</ul>"
    "<h2>Needs evidence</h2>"
    "<ul>"
    "<li>Team-grant authorization: the audit trail must show grant, revoke "
    "and denial events.</li>"
    "<li>Retention: Legal approval is not yet recorded; the retention "
    "decision is still open.</li>"
    "</ul>"
    "<p>Owner: Emily. This note is private to Security; it is not a release "
    "sign-off.</p>"
)

_ATLAS_BODIES["data-retention-decision"] = (
    "<h1>Data Retention Decision</h1>"
    "<p><strong>Owner:</strong> Emily Rodriguez &middot; <strong>Status:</strong> "
    "pending Legal</p>"
    "<p>We recommend a 24-month retention window for note content, a 90-day "
    "window for audit events, and a 30-day window for deleted-note recovery. "
    "The decision is not approved: Legal has not accepted the "
    "customer-communication language, and Sales has not confirmed the "
    "contractual exception process.</p>"
    "<ul>"
    "<li>Note content: 24 months after last edit.</li>"
    "<li>Audit events: 90 days.</li>"
    "<li>Deleted-note recovery: 30 days.</li>"
    "<li>Legal approval: pending.</li>"
    "</ul>"
    "<p>Owner: Emily. Do not describe retention as final in customer "
    "materials. The recommendation is intentionally conservative: a shorter "
    "window would reduce storage cost but would make a customer restore "
    "request impossible after 30 days. The decision is blocked on Legal, not "
    "on engineering.</p>"
)

_ATLAS_BODIES["customer-impact-brief"] = (
    "<h1>Customer Impact Brief</h1>"
    "<p><strong>Owner:</strong> Marcus Johnson &middot; <strong>Audience:</strong> "
    "Customer Success and Sales</p>"
    "<p>Two customer commitments are affected by the Atlas release: the Q1 "
    "bulk-export date and the migration of shared attachments. We can confirm "
    "the export will ship; we cannot confirm a date until write performance "
    "and the migration sign-off close. We should not promise zero-downtime "
    "cutover, because rollback has not been rehearsed.</p>"
    "<ul>"
    "<li>Commitment: bulk export in Q1. Status: at risk, dependent on write "
    "performance.</li>"
    "<li>Commitment: shared attachments migrate with notes. Status: blocked "
    "on attachment scope.</li>"
    "<li>Do not promise: zero-downtime cutover, a fixed release date, or "
    "retention terms.</li>"
    "</ul>"
    "<p>Owner: Marcus. Customer-facing wording must be approved by Product "
    "and Legal.</p>"
)

_ATLAS_BODIES["atlas-architecture-decision-record"] = (
    "<h1>Atlas Architecture Decision Record</h1>"
    "<p><strong>Owner:</strong> Sarah Chen &middot; <strong>Status:</strong> "
    "accepted</p>"
    "<p><strong>Decision:</strong> Atlas keeps a single write path and moves "
    "permission checks into a batched join rather than a per-note query. The "
    "legacy dual-write adapter is temporary and will be removed after the "
    "30-day read-only window.</p>"
    "<h2>Consequences</h2>"
    "<ul>"
    "<li>The write path depends on one composite index; a missing index is a "
    "release blocker.</li>"
    "<li>Permission changes take effect on the next read, not on a cached "
    "token.</li>"
    "<li>The legacy adapter must be removed, or it becomes a second source of "
    "truth.</li>"
    "</ul>"
    "<p>Owner: Sarah. This ADR updates the earlier event-driven architecture "
    "decision. The index change is tracked in the write-performance note, not "
    "in this ADR; the ADR records the decision, and the measurement records "
    "whether it worked.</p>"
)

_ATLAS_BODIES["migration-rehearsal-retrospective"] = (
    "<h1>Migration Rehearsal Retrospective</h1>"
    "<p><strong>Owner:</strong> Priya Nair &middot; <strong>Date:</strong> "
    "2026-11-24</p>"
    "<p>We rehearsed the migration on a staging copy. Dual-write lag stayed "
    "under two seconds, but the rehearsal stopped before the read-only window "
    "because the checksum job could not read a consistent snapshot. The "
    "rollback step was walked through, not executed.</p>"
    "<h2>What worked</h2>"
    "<ul>"
    "<li>Dual-write lag: p95 under 2 s.</li>"
    "<li>Folder and permission mapping: 100% on the staging copy.</li>"
    "</ul>"
    "<h2>Remaining actions</h2>"
    "<ul>"
    "<li>Run the checksum on a consistent snapshot. Owner: David.</li>"
    "<li>Execute, not just walk through, the rollback. Owner: Priya.</li>"
    "<li>Resolve attachment scope before the next rehearsal. Owner: Priya.</li>"
    "</ul>"
    "<p>Owner: Priya. The rehearsal is not a production sign-off.</p>"
)

_ATLAS_BODIES["historical-release-review"] = (
    "<h1>Historical Release Review</h1>"
    "<p><strong>Chair:</strong> Alex Morgan &middot; <strong>Date:</strong> "
    "2026-06-14 &middot; <strong>Decision:</strong> go</p>"
    "<p>This review approved the previous Atlas release. At the time, write "
    "p95 was 140 ms, the legacy store was read-only for 14 days, and retention "
    "was handled by the old policy. The assumptions no longer hold: the write "
    "path has regressed, the read-only window is now 30 days, and the "
    "retention decision is being replaced.</p>"
    "<p>Kept for historical comparison. The current review is the Q4 Release "
    "Readiness Review, which supersedes this note. The comparison is useful "
    "because the old assumptions are explicit: a 140 ms write p95 and a 14-day "
    "read-only window would both fail today's review. Do not cite this note as "
    "current evidence. It is retained for audit and comparison only.</p>"
)

_ATLAS_BODIES["release-open-questions"] = (
    "<h1>Release Open Questions</h1>"
    "<p><strong>Owner:</strong> Olivia Parker &middot; <strong>Status:</strong> "
    "open</p>"
    "<p>These questions still have no documented answer. They are listed so "
    "the readiness review does not mistake silence for agreement.</p>"
    "<ul>"
    "<li>Which customer contracts require a specific retention period?</li>"
    "<li>Who signs the 30-day read-only window if Legal is unavailable?</li>"
    "<li>What is the rollback time objective at production volume?</li>"
    "<li>Which shared attachments are in scope, and who owns an orphan "
    "blob?</li>"
    "<li>What is the acceptable per-tenant error budget during cutover?</li>"
    "</ul>"
    "<p>Owner: Olivia. An answer needs a source note; a verbal answer is not "
    "evidence. Each question needs an owner and a source note before it can "
    "close; a verbal answer in a review is not enough to change the release "
    "decision.</p>"
)

_ATLAS_BODIES["identity-control-evidence"] = (
    "<h1>Identity Control Evidence</h1>"
    "<p><strong>Owner:</strong> Emily Rodriguez &middot; <strong>Status:</strong> "
    "needs evidence</p>"
    "<p>We need evidence that the following controls work in the release "
    "build, not just in the design: absolute session lifetime, demo-identity "
    "refusal in production, tenant-scoped team grants, and audit coverage for "
    "grant and revoke. The session-lifetime test exists; the team-grant audit "
    "test is not yet written.</p>"
    "<ul>"
    "<li>Session lifetime: implemented, test passing.</li>"
    "<li>Demo identity in production: implemented, test passing.</li>"
    "<li>Team-grant audit: needs evidence.</li>"
    "<li>Revocation propagation: needs evidence.</li>"
    "</ul>"
    "<p>Owner: Emily. Private to Security; not a release sign-off. The "
    "evidence must come from the release build and the seeded showcase graph, "
    "not from a unit test that bypasses the authorization provider.</p>"
)


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------
# ``(key, title, owner, folder, days_ago, hours_ago, updated_after_hours,
#   starred_by, shares)``. Times are offsets from the seeding reference: the
# newest note is a day old, the oldest is eighty days old, and the gaps are
# irregular so "sort by updated" produces a believable list rather than a
# staircase.

_READ = PermissionLevel.READ
_WRITE = PermissionLevel.WRITE

SHOWCASE_NOTES: tuple[ShowcaseNote, ...] = (
    ShowcaseNote(
        key="q4-engineering-strategy",
        title="Q4 Engineering Strategy",
        owner="alex",
        folder="Executive & Strategy",
        body=_BODIES["q4-engineering-strategy"],
        created_days_ago=62,
        created_hours_ago=3,
        updated_after_hours=1392,
        starred_by=("alex", "sarah"),
        shares=(("sarah", _READ), ("marcus", _READ)),
    ),
    ShowcaseNote(
        key="platform-architecture-overview",
        title="Platform Architecture Overview",
        owner="alex",
        folder="Architecture",
        body=_BODIES["platform-architecture-overview"],
        created_days_ago=78,
        created_hours_ago=7,
        updated_after_hours=1728,
        starred_by=("alex", "david"),
        shares=(("sarah", _WRITE), ("david", _READ), ("emily", _READ)),
    ),
    ShowcaseNote(
        key="weekly-leadership-sync",
        title="Weekly Leadership Sync",
        owner="alex",
        folder="Meeting Notes",
        body=_BODIES["weekly-leadership-sync"],
        created_days_ago=9,
        created_hours_ago=2,
        updated_after_hours=168,
        starred_by=("alex",),
        shares=(("sarah", _READ), ("marcus", _READ), ("emily", _READ)),
    ),
    ShowcaseNote(
        key="production-release-checklist",
        title="Production Release Checklist",
        owner="alex",
        folder="Engineering",
        body=_BODIES["production-release-checklist"],
        created_days_ago=41,
        created_hours_ago=5,
        updated_after_hours=960,
        starred_by=("alex", "james"),
        shares=(("david", _WRITE), ("james", _READ)),
    ),
    ShowcaseNote(
        key="system-reliability-goals",
        title="System Reliability Goals",
        owner="alex",
        folder="Executive & Strategy",
        body=_BODIES["system-reliability-goals"],
        created_days_ago=55,
        created_hours_ago=8,
        updated_after_hours=1056,
        starred_by=("sarah",),
        shares=(("sarah", _WRITE),),
    ),
    ShowcaseNote(
        key="quarterly-goals",
        title="Quarterly Goals",
        owner="alex",
        folder="Executive & Strategy",
        body=_BODIES["quarterly-goals"],
        created_days_ago=30,
        created_hours_ago=4,
        updated_after_hours=0,
        starred_by=("alex",),
    ),
    ShowcaseNote(
        key="observability-strategy",
        title="Observability Strategy",
        owner="alex",
        folder="Architecture",
        body=_BODIES["observability-strategy"],
        created_days_ago=24,
        created_hours_ago=6,
        updated_after_hours=504,
        starred_by=("alex", "david"),
        shares=(("sarah", _WRITE), ("david", _READ)),
    ),
    ShowcaseNote(
        key="data-retention-policy",
        title="Data Retention Policy",
        owner="alex",
        folder="Security & Compliance",
        body=_BODIES["data-retention-policy"],
        created_days_ago=47,
        created_hours_ago=9,
        updated_after_hours=912,
        starred_by=("emily",),
        shares=(("emily", _WRITE), ("olivia", _READ)),
    ),
    ShowcaseNote(
        key="api-versioning-strategy",
        title="API Versioning Strategy",
        owner="sarah",
        folder="Architecture",
        body=_BODIES["api-versioning-strategy"],
        created_days_ago=68,
        created_hours_ago=2,
        updated_after_hours=1512,
        starred_by=("sarah", "olivia", "david"),
        shares=(("olivia", _READ), ("david", _WRITE)),
    ),
    ShowcaseNote(
        key="kubernetes-deployment-runbook",
        title="Kubernetes Deployment Runbook",
        owner="sarah",
        folder="Engineering",
        body=_BODIES["kubernetes-deployment-runbook"],
        created_days_ago=35,
        created_hours_ago=7,
        updated_after_hours=672,
        starred_by=("sarah", "david"),
        shares=(("david", _READ),),
    ),
    ShowcaseNote(
        key="postgres-optimization-findings",
        title="PostgreSQL Optimization Findings",
        owner="sarah",
        folder="Engineering",
        body=_BODIES["postgres-optimization-findings"],
        created_days_ago=21,
        created_hours_ago=3,
        updated_after_hours=456,
        starred_by=("sarah",),
        shares=(("david", _READ), ("alex", _READ)),
    ),
    ShowcaseNote(
        key="engineering-retrospective",
        title="Engineering Retrospective",
        owner="sarah",
        folder="Meeting Notes",
        body=_BODIES["engineering-retrospective"],
        created_days_ago=14,
        created_hours_ago=5,
        updated_after_hours=0,
        starred_by=("sarah",),
        shares=(("david", _WRITE), ("olivia", _READ)),
    ),
    ShowcaseNote(
        key="cicd-improvements",
        title="CI/CD Improvements",
        owner="sarah",
        folder="Engineering",
        body=_BODIES["cicd-improvements"],
        created_days_ago=12,
        created_hours_ago=8,
        updated_after_hours=96,
        starred_by=(),
    ),
    ShowcaseNote(
        key="technical-debt-register",
        title="Technical Debt Register",
        owner="sarah",
        folder="Engineering",
        body=_BODIES["technical-debt-register"],
        created_days_ago=52,
        created_hours_ago=4,
        updated_after_hours=1104,
        starred_by=("david",),
        shares=(("marcus", _READ), ("david", _WRITE)),
    ),
    ShowcaseNote(
        key="sprint-24-planning",
        title="Sprint 24 Planning",
        owner="marcus",
        folder="Product Planning",
        body=_BODIES["sprint-24-planning"],
        created_days_ago=8,
        created_hours_ago=6,
        updated_after_hours=144,
        starred_by=("marcus", "david"),
        shares=(("david", _WRITE), ("sarah", _READ)),
    ),
    ShowcaseNote(
        key="product-roadmap-2027",
        title="Product Roadmap — 2027",
        owner="marcus",
        folder="Product Planning",
        body=_BODIES["product-roadmap-2027"],
        created_days_ago=33,
        created_hours_ago=9,
        updated_after_hours=672,
        starred_by=("marcus", "olivia"),
        shares=(("alex", _READ), ("olivia", _WRITE)),
    ),
    ShowcaseNote(
        key="customer-feedback-summary",
        title="Customer Feedback Summary",
        owner="marcus",
        folder="Research",
        body=_BODIES["customer-feedback-summary"],
        created_days_ago=17,
        created_hours_ago=2,
        updated_after_hours=312,
        starred_by=("marcus", "olivia"),
        shares=(("olivia", _READ), ("alex", _READ)),
    ),
    ShowcaseNote(
        key="feature-prioritization",
        title="Feature Prioritization",
        owner="marcus",
        folder="Product Planning",
        body=_BODIES["feature-prioritization"],
        created_days_ago=6,
        created_hours_ago=5,
        updated_after_hours=0,
        starred_by=("marcus",),
    ),
    ShowcaseNote(
        key="project-kickoff-notes",
        title="Project Kickoff Notes",
        owner="marcus",
        folder="Meeting Notes",
        body=_BODIES["project-kickoff-notes"],
        created_days_ago=80,
        created_hours_ago=1,
        updated_after_hours=0,
        starred_by=("marcus",),
        shares=(
            ("sarah", _READ),
            ("david", _READ),
            ("emily", _READ),
            ("olivia", _READ),
        ),
    ),
    ShowcaseNote(
        key="security-review-authentication",
        title="Security Review — Authentication",
        owner="emily",
        folder="Security & Compliance",
        body=_BODIES["security-review-authentication"],
        created_days_ago=26,
        created_hours_ago=4,
        updated_after_hours=552,
        starred_by=("emily", "alex"),
        shares=(("alex", _READ), ("sarah", _READ)),
    ),
    ShowcaseNote(
        key="security-threat-model",
        title="Security Threat Model",
        owner="emily",
        folder="Security & Compliance",
        body=_BODIES["security-threat-model"],
        created_days_ago=44,
        created_hours_ago=7,
        updated_after_hours=816,
        starred_by=("emily",),
        shares=(("alex", _READ), ("david", _READ)),
    ),
    ShowcaseNote(
        key="incident-response-api-latency",
        title="Incident Response — API Latency",
        owner="emily",
        folder="Meeting Notes",
        body=_BODIES["incident-response-api-latency"],
        created_days_ago=5,
        created_hours_ago=3,
        updated_after_hours=96,
        starred_by=("emily", "sarah", "alex"),
        shares=(("sarah", _WRITE), ("alex", _READ), ("david", _READ)),
    ),
    ShowcaseNote(
        key="oauth-integration-notes",
        title="OAuth Integration Notes",
        owner="emily",
        folder="Research",
        body=_BODIES["oauth-integration-notes"],
        created_days_ago=19,
        created_hours_ago=8,
        updated_after_hours=408,
        starred_by=("emily",),
        shares=(("david", _WRITE),),
    ),
    ShowcaseNote(
        key="api-error-handling-standards",
        title="API Error Handling Standards",
        owner="emily",
        folder="Research",
        body=_BODIES["api-error-handling-standards"],
        created_days_ago=38,
        created_hours_ago=2,
        updated_after_hours=624,
        starred_by=("david",),
        shares=(("david", _READ), ("sarah", _READ)),
    ),
    ShowcaseNote(
        key="database-migration-plan",
        title="Database Migration Plan",
        owner="david",
        folder="Engineering",
        body=_BODIES["database-migration-plan"],
        created_days_ago=29,
        created_hours_ago=6,
        updated_after_hours=600,
        starred_by=("david",),
        shares=(("sarah", _READ),),
    ),
    ShowcaseNote(
        key="performance-testing-results",
        title="Performance Testing Results",
        owner="david",
        folder="Engineering",
        body=_BODIES["performance-testing-results"],
        created_days_ago=11,
        created_hours_ago=4,
        updated_after_hours=216,
        starred_by=("david", "sarah"),
        shares=(("sarah", _WRITE), ("alex", _READ)),
    ),
    ShowcaseNote(
        key="frontend-component-strategy",
        title="Frontend Component Strategy",
        owner="david",
        folder="Engineering",
        body=_BODIES["frontend-component-strategy"],
        created_days_ago=23,
        created_hours_ago=9,
        updated_after_hours=0,
        starred_by=("david",),
    ),
    ShowcaseNote(
        key="developer-onboarding",
        title="Developer Onboarding",
        owner="david",
        folder="Engineering",
        body=_BODIES["developer-onboarding"],
        created_days_ago=60,
        created_hours_ago=3,
        updated_after_hours=1128,
        starred_by=("james",),
        shares=(("james", _READ), ("olivia", _READ)),
    ),
    ShowcaseNote(
        key="research-distributed-systems",
        title="Research — Distributed Systems",
        owner="david",
        folder="Research",
        body=_BODIES["research-distributed-systems"],
        created_days_ago=27,
        created_hours_ago=5,
        updated_after_hours=0,
        starred_by=("david",),
    ),
    ShowcaseNote(
        key="adr-event-driven-architecture",
        title="ADR — Event-Driven Architecture",
        owner="olivia",
        folder="Research",
        body=_BODIES["adr-event-driven-architecture"],
        created_days_ago=31,
        created_hours_ago=7,
        updated_after_hours=552,
        starred_by=("olivia",),
        shares=(("alex", _READ), ("sarah", _READ)),
    ),
    ShowcaseNote(
        key="deployment-validation-checklist",
        title="Deployment Validation Checklist",
        owner="olivia",
        folder="Meeting Notes",
        body=_BODIES["deployment-validation-checklist"],
        created_days_ago=16,
        created_hours_ago=2,
        updated_after_hours=312,
        starred_by=("olivia", "james"),
        shares=(("james", _READ), ("alex", _READ)),
    ),
    ShowcaseNote(
        key="action-items-platform-migration",
        title="Action Items",
        owner="olivia",
        folder="Meeting Notes",
        body=_BODIES["action-items-platform-migration"],
        created_days_ago=10,
        created_hours_ago=8,
        updated_after_hours=216,
        starred_by=("olivia",),
        shares=(("alex", _READ), ("sarah", _READ)),
    ),
    ShowcaseNote(
        key="research-customer-usage-trends",
        title="Research — Customer Usage Trends",
        owner="olivia",
        folder="Research",
        body=_BODIES["research-customer-usage-trends"],
        created_days_ago=20,
        created_hours_ago=4,
        updated_after_hours=336,
        starred_by=("olivia",),
        shares=(("marcus", _READ),),
    ),
    ShowcaseNote(
        key="reading-list-career-plan",
        title="Personal Notes",
        owner="olivia",
        folder="Personal Notes",
        body=_BODIES["reading-list-career-plan"],
        created_days_ago=65,
        created_hours_ago=6,
        updated_after_hours=1032,
        starred_by=("olivia",),
    ),
    ShowcaseNote(
        key="integration-notes-partner-api",
        title="OAuth Integration Notes — Partner",
        owner="james",
        folder="Personal Notes",
        body=_BODIES["integration-notes-partner-api"],
        created_days_ago=18,
        created_hours_ago=5,
        updated_after_hours=384,
        starred_by=("james",),
    ),
    ShowcaseNote(
        key="weekly-status-external-delivery",
        title="Weekly Status — External Delivery",
        owner="james",
        folder="Meeting Notes",
        body=_BODIES["weekly-status-external-delivery"],
        created_days_ago=7,
        created_hours_ago=3,
        updated_after_hours=144,
        starred_by=("james",),
        shares=(("olivia", _READ),),
    ),
    ShowcaseNote(
        key="incident-response-runbook-v1",
        title="Incident Response Runbook — v1",
        owner="sarah",
        folder="Engineering",
        body=_BODIES["incident-response-runbook-v1"],
        created_days_ago=45,
        created_hours_ago=6,
        updated_after_hours=120,
        shares=(("alex", _READ),),
    ),
    ShowcaseNote(
        key="incident-response-runbook-v2",
        title="Incident Response Runbook — v2",
        owner="sarah",
        folder="Engineering",
        body=_BODIES["incident-response-runbook-v2"],
        created_days_ago=20,
        created_hours_ago=4,
        updated_after_hours=384,
        starred_by=("sarah",),
        shares=(("alex", _WRITE), ("david", _READ)),
    ),
    ShowcaseNote(
        key="incident-response-retrospective",
        title="Incident Response Retrospective",
        owner="sarah",
        folder="Meeting Notes",
        body=_BODIES["incident-response-retrospective"],
        created_days_ago=3,
        created_hours_ago=2,
        updated_after_hours=48,
        starred_by=("alex", "sarah"),
        shares=(("alex", _READ), ("david", _READ)),
    ),
)


# ---------------------------------------------------------------------------
# Atlas Platform Modernization: the curated release-readiness layer
# ---------------------------------------------------------------------------
# These notes sit on top of the existing showcase rather than replacing it. The
# Q4 review is the anchor the demo asks about; the older Historical Release
# Review is deliberately superseded so "current" and "historical" can be
# compared. Shares are chosen to give Engineering, Security, Product and
# Operations different authorized evidence for the same question.
_ATLAS_NOTES: tuple[ShowcaseNote, ...] = (
    ShowcaseNote(
        key="atlas-project-charter",
        title="Atlas Platform — Project Charter",
        owner="alex",
        folder="Executive & Strategy",
        body=_ATLAS_BODIES["atlas-project-charter"],
        created_days_ago=120,
        created_hours_ago=2,
        updated_after_hours=2640,
        starred_by=("alex", "sarah"),
        shares=(("sarah", _READ), ("marcus", _READ), ("priya", _READ)),
    ),
    ShowcaseNote(
        key="q4-release-readiness-review",
        title="Q4 Release Readiness Review",
        owner="alex",
        folder="Executive & Strategy",
        body=_ATLAS_BODIES["q4-release-readiness-review"],
        created_days_ago=12,
        created_hours_ago=1,
        updated_after_hours=240,
        starred_by=("alex", "sarah", "emily", "marcus", "priya"),
        shares=(
            ("sarah", _READ),
            ("emily", _READ),
            ("marcus", _READ),
            ("priya", _READ),
            ("olivia", _READ),
        ),
    ),
    ShowcaseNote(
        key="write-performance-test-results",
        title="Write Performance Test Results",
        owner="sarah",
        folder="Engineering",
        body=_ATLAS_BODIES["write-performance-test-results"],
        created_days_ago=14,
        created_hours_ago=3,
        updated_after_hours=264,
        starred_by=("sarah", "david", "alex"),
        shares=(("david", _READ), ("alex", _READ), ("priya", _READ)),
    ),
    ShowcaseNote(
        key="notes-list-performance-baseline",
        title="Notes List Performance Baseline",
        owner="david",
        folder="Engineering",
        body=_ATLAS_BODIES["notes-list-performance-baseline"],
        created_days_ago=22,
        created_hours_ago=4,
        updated_after_hours=48,
        starred_by=("david",),
        shares=(("sarah", _WRITE), ("alex", _READ)),
    ),
    ShowcaseNote(
        key="legacy-store-migration-plan",
        title="Legacy Store Migration Plan",
        owner="priya",
        folder="Operations",
        body=_ATLAS_BODIES["legacy-store-migration-plan"],
        created_days_ago=50,
        created_hours_ago=2,
        updated_after_hours=1008,
        starred_by=("priya", "david"),
        shares=(
            ("david", _READ),
            ("sarah", _READ),
            ("alex", _READ),
            ("emily", _READ),
        ),
    ),
    ShowcaseNote(
        key="attachment-scope-verification",
        title="Attachment Scope Verification",
        owner="priya",
        folder="Operations",
        body=_ATLAS_BODIES["attachment-scope-verification"],
        created_days_ago=32,
        created_hours_ago=5,
        updated_after_hours=624,
        starred_by=("priya",),
        shares=(("sarah", _READ), ("emily", _READ), ("alex", _READ)),
    ),
    ShowcaseNote(
        key="checksum-job-results",
        title="Checksum Job Results",
        owner="david",
        folder="Engineering",
        body=_ATLAS_BODIES["checksum-job-results"],
        created_days_ago=16,
        created_hours_ago=2,
        updated_after_hours=360,
        starred_by=("david",),
        shares=(("priya", _WRITE), ("sarah", _READ), ("alex", _READ)),
    ),
    ShowcaseNote(
        key="thirty-day-read-only-signoff",
        title="30-Day Read-Only Sign-off",
        owner="emily",
        folder="Security & Compliance",
        body=_ATLAS_BODIES["thirty-day-read-only-signoff"],
        created_days_ago=28,
        created_hours_ago=3,
        updated_after_hours=576,
        starred_by=("emily", "alex"),
        shares=(("priya", _READ), ("alex", _READ), ("marcus", _READ)),
    ),
    ShowcaseNote(
        key="legacy-store-decommission-runbook",
        title="Legacy Store Decommission Runbook",
        owner="priya",
        folder="Operations",
        body=_ATLAS_BODIES["legacy-store-decommission-runbook"],
        created_days_ago=44,
        created_hours_ago=2,
        updated_after_hours=840,
        starred_by=("priya",),
        shares=(("david", _WRITE), ("sarah", _READ), ("alex", _READ)),
    ),
    ShowcaseNote(
        key="observability-gap-assessment",
        title="Observability Gap Assessment",
        owner="david",
        folder="Engineering",
        body=_ATLAS_BODIES["observability-gap-assessment"],
        created_days_ago=20,
        created_hours_ago=4,
        updated_after_hours=360,
        starred_by=("david", "sarah"),
        shares=(
            ("sarah", _READ),
            ("marcus", _READ),
            ("alex", _READ),
            ("priya", _READ),
        ),
    ),
    ShowcaseNote(
        key="security-control-assessment",
        title="Security Control Assessment",
        owner="emily",
        folder="Security & Compliance",
        body=_ATLAS_BODIES["security-control-assessment"],
        created_days_ago=64,
        created_hours_ago=2,
        updated_after_hours=1368,
        starred_by=("emily",),
        shares=(),
    ),
    ShowcaseNote(
        key="data-retention-decision",
        title="Data Retention Decision",
        owner="emily",
        folder="Security & Compliance",
        body=_ATLAS_BODIES["data-retention-decision"],
        created_days_ago=92,
        created_hours_ago=3,
        updated_after_hours=1368,
        starred_by=("emily", "alex"),
        shares=(("alex", _READ),),
    ),
    ShowcaseNote(
        key="customer-impact-brief",
        title="Customer Impact Brief",
        owner="marcus",
        folder="Product Planning",
        body=_ATLAS_BODIES["customer-impact-brief"],
        created_days_ago=18,
        created_hours_ago=2,
        updated_after_hours=360,
        starred_by=("marcus", "olivia"),
        shares=(("olivia", _WRITE), ("alex", _READ), ("priya", _READ)),
    ),
    ShowcaseNote(
        key="atlas-architecture-decision-record",
        title="Atlas Architecture Decision Record",
        owner="sarah",
        folder="Architecture",
        body=_ATLAS_BODIES["atlas-architecture-decision-record"],
        created_days_ago=72,
        created_hours_ago=2,
        updated_after_hours=1224,
        starred_by=("sarah",),
        shares=(("david", _READ), ("emily", _READ), ("alex", _READ)),
    ),
    ShowcaseNote(
        key="migration-rehearsal-retrospective",
        title="Migration Rehearsal Retrospective",
        owner="priya",
        folder="Meeting Notes",
        body=_ATLAS_BODIES["migration-rehearsal-retrospective"],
        created_days_ago=24,
        created_hours_ago=3,
        updated_after_hours=408,
        starred_by=("priya",),
        shares=(
            ("david", _READ),
            ("sarah", _READ),
            ("marcus", _READ),
            ("alex", _READ),
        ),
    ),
    ShowcaseNote(
        key="historical-release-review",
        title="Historical Release Review",
        owner="alex",
        folder="Executive & Strategy",
        body=_ATLAS_BODIES["historical-release-review"],
        created_days_ago=180,
        created_hours_ago=2,
        updated_after_hours=720,
        starred_by=("alex",),
        shares=(("sarah", _READ), ("marcus", _READ)),
    ),
    ShowcaseNote(
        key="release-open-questions",
        title="Release Open Questions",
        owner="olivia",
        folder="Product Planning",
        body=_ATLAS_BODIES["release-open-questions"],
        created_days_ago=8,
        created_hours_ago=2,
        updated_after_hours=168,
        starred_by=("olivia",),
        shares=(("alex", _READ), ("marcus", _READ), ("priya", _READ)),
    ),
    ShowcaseNote(
        key="identity-control-evidence",
        title="Identity Control Evidence",
        owner="emily",
        folder="Security & Compliance",
        body=_ATLAS_BODIES["identity-control-evidence"],
        created_days_ago=56,
        created_hours_ago=2,
        updated_after_hours=672,
        starred_by=("emily",),
        shares=(),
    ),
)

SHOWCASE_NOTES = (*SHOWCASE_NOTES, *_ATLAS_NOTES)


def build_showcase_dataset(*, now: datetime | None = None) -> ShowcaseDataset:
    """Build the showcase dataset. Deterministic for a given ``now``.

    A naive ``now`` is read as UTC rather than passed through: the entity and
    column types are timezone-aware, so a naive reference would silently drop
    the offset and let the database apply its own session timezone.
    """
    reference = now or datetime.now(UTC)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=UTC)
    by_key = {spec.key: spec for spec in SHOWCASE_USERS}

    users = tuple(
        User(
            id=UserId(spec.id),
            email=Email(spec.email),
            display_name=spec.display_name,
            status=UserStatus.ACTIVE,
        )
        for spec in SHOWCASE_USERS
    )

    folders: list[Folder] = []
    folder_by_key: dict[tuple[str, str], Folder] = {}
    for owner_key, name in SHOWCASE_FOLDERS:
        folder = Folder.create(
            owner_id=UserId(by_key[owner_key].id),
            name=name,
            folder_id=FolderId(str(_uid("showcase:folder", owner_key, name))),
        )
        folders.append(folder)
        folder_by_key[(owner_key, name)] = folder

    notes: list[Note] = []
    note_by_key: dict[str, Note] = {}
    for spec in SHOWCASE_NOTES:
        note_folder: Folder | None = None
        if spec.folder is not None:
            note_folder = folder_by_key[(spec.owner, spec.folder)]
        created = reference - timedelta(days=spec.created_days_ago, hours=spec.created_hours_ago)
        note = Note.create(
            owner_id=UserId(by_key[spec.owner].id),
            title=spec.title,
            content=spec.body,
            note_id=NoteId(str(_uid("showcase:note", spec.key))),
            folder_id=note_folder.id if note_folder is not None else None,
        )
        note.created_at = created
        note.updated_at = min(created + timedelta(hours=spec.updated_after_hours), reference)
        notes.append(note)
        note_by_key[spec.key] = note

    permissions: list[NotePermission] = []
    for spec in SHOWCASE_NOTES:
        note = note_by_key[spec.key]
        owner_id = note.owner_id
        for target_key, level in spec.shares:
            if target_key == spec.owner:
                raise AssertionError(f"{spec.key}: cannot share a note with its own owner")
            permissions.append(
                NotePermission(
                    id=NotePermissionId(str(_uid("showcase:perm", spec.key, target_key))),
                    note_id=note.id,
                    user_id=UserId(by_key[target_key].id),
                    level=level,
                    granted_by=owner_id,
                )
            )

    stars: list[NoteStar] = []
    for spec in SHOWCASE_NOTES:
        note = note_by_key[spec.key]
        for user_key in spec.starred_by:
            if user_key != spec.owner and all(user_key != target for target, _ in spec.shares):
                raise AssertionError(f"{spec.key}: {user_key} stars a note it cannot read")
            stars.append(
                NoteStar(
                    note_id=note.id,
                    user_id=UserId(by_key[user_key].id),
                    created_at=min(note.updated_at + timedelta(hours=6), reference),
                )
            )

    return ShowcaseDataset(
        users=users,
        folders=tuple(folders),
        notes=tuple(notes),
        permissions=tuple(permissions),
        stars=tuple(stars),
    )


__all__ = [
    "SHOWCASE_FOLDERS",
    "SHOWCASE_NOTES",
    "SHOWCASE_USERS",
    "ShowcaseDataset",
    "ShowcaseNote",
    "ShowcaseUser",
    "build_showcase_dataset",
]
