# NEXUS Coordinator Decisions

Implementation decisions taken by the coordinator that do not rise to the level of an ADR.
Architectural decisions affecting domain boundaries, security, persistence, contracts, major
dependencies or platform direction belong in `docs/ADR/`, not here.

Each entry records the decision, the alternatives considered, and why the rejected ones were
rejected — so a later run does not have to rediscover the reasoning.

---

## D-001 — Keep `is_expired` and delegate it to `expired_at` (NEX-026, `b46e2e3`)

**Context.** `ApprovalRequest` had two ways to ask whether its bound had passed: `is_expired`
(no argument, reads the module wall clock) and, after NEX-026, `expired_at(*, now)`. The
decision path used the first while the bound had been stamped by the caller's `Clock` port,
which is the R29 defect.

**Decision.** `expired_at(*, now)` is the only place the comparison is written. `is_expired`
remains on the aggregate as a wall-clock convenience and is implemented as
`return self.expired_at(now=datetime.now(UTC))`.

**Alternatives rejected.**

- *Delete `is_expired` outright.* Tidier, and it would make the two-clock mistake impossible to
  repeat. Rejected because it silently changes the contract for callers that legitimately hold
  no clock (and for the repository adapter's NULL handling), and a broad signature change is a
  much larger blast radius than the defect requires. NEX-026 is one security slice; it should
  not also be an API break.
- *Leave `is_expired` as a separate implementation.* Rejected outright: two copies of the
  NULL-means-lapsed rule is exactly how the original divergence happened.

**Consequence to watch.** Because `is_expired` still exists, a future caller can still reach the
wall clock by accident. That is acceptable only while the production paths pass a clock; if a
new decision path appears that calls `is_expired`, R29 reopens. The mitigation is the invariant
recorded in R29, not the removal of the method.

---

## D-R39 — Lease holder identity is the session, not the pid

**Run** `NEX-2026-11-27-46`. **Commit** `64759f4`. **Supersedes** the `host-pid` default
introduced with the coordination substrate (ADR-013).

**Decision.** `default_holder()` in `tools/nexus_coord/lease.py` returns, in order:
`NEXUS_HOLDER` if set, else `host-s<sid>` from `os.getsid(0)`, else `host-<pid>` only where
`os.getsid` is unavailable or raises. `Holder.parse` accepts both shapes.

**Why the identity must be session-scoped.** Two properties are required and they pull in
opposite directions:

1. *Stability within a run.* Every `nexus_coord` invocation is a fresh process. The holder that
   `acquire` writes must equal the holder that `release` and `renew` compute, or the lease is
   single-use and every acquire blocks the next run for the full TTL. This is R39.
2. *Distinctness between runs.* Two concurrent runs on one host must not compute the same
   holder, or they would each believe they hold the other's lease.

A pid gives (2) and fails (1) — the defect. A per-invocation run id gives both, but it is a
briefing value passed by hand, so coordination would silently degrade to "works only if the
operator remembered the flag". The POSIX session id gives both for free: one terminal session
drives a run, every process it spawns inherits the session, and overlapping runs have different
sessions. This is the same reasoning that made the original `host-pid` choice look reasonable,
carried one step further — the author was thinking about *a process* when the unit of work is
*a run*.

**Alternatives considered**

- *Accept a run id and require callers to pass it.* Rejected: makes correctness depend on human
  recall at every call site, and fails silently when forgotten. Kept as the `NEXUS_HOLDER`
  override for harnesses whose session semantics differ.
- *Treat "holder pid is dead" as permission to take over.* Rejected, and this is the important
  one: it converts a visible lockout into a silent mutual-exclusion failure. With `host-pid`, the
  recorded pid is dead on the next call by construction, so the rule degenerates to "always
  reclaim". Liveness stays reporting-only; expiry alone frees a live lease.
- *Store a timestamp of acquisition and compare wall clocks.* Already the mechanism for TTL; it
  says nothing about *who* holds the lease.

**Consequences to watch.** The fix is only as good as session stability. A harness that spawns
each invocation under its own session (for example via `setsid`) reproduces R39 exactly — that
is the case `NEXUS_HOLDER` exists for, and it is documented rather than left to be discovered.
A recycled session-leader pid can make `holder_liveness` report `alive` for a dead run; that is
reporting inaccuracy only, because acquisition is gated on expiry, never on liveness, so it
cannot produce a false takeover. Legacy leases written with `host-pid` remain un-releasable by
the new code and must be allowed to expire; the ref must never be force-deleted.


## NEX-047 (run `NEX-2026-11-27-50`) — policy semantics chosen where silence would be a decision

These are coordinator-level decisions. They shape a security-relevant contract, so
they are recorded rather than left to be inferred from the code.

**1. A missing attribute never satisfies a condition, under every operator including
`!=`.** The natural reading of `!=` is "the value differs", and an absent value
arguably differs from `"secret"`. That reading is a privilege escalation: a policy
written as `classification != secret` — the obvious way to say "not classified" —
would *pass* a resource that has no classification at all. Absence is not evidence, so
absence denies. Pinned across all four operators by a parametrised test.

**2. A wrong-typed attribute value raises; a missing one denies.** These look like the
same case and are not. A missing attribute is normal: not every resource carries every
attribute, and deny is the right answer. A value of the wrong type is a *defect* —
something wrote a string where the schema promised a number. Denying quietly would
report that defect as "not permitted", which is the one place an auditor will believe
it. Raising sends the reader to the actual problem.

**3. Retire before publish.** Publishing a new version must leave exactly one version
in force. Doing the retire first means a crash between the two writes leaves *nothing*
published, which denies; doing it the other way round leaves two in force, which is a
policy question with no correct answer. Fail-closed is achieved by write ordering, not
by a transaction the in-memory adapter does not have.

**4. Rollback is a new release.** The tempting implementation restores the old rules
in place. That erases the evidence that a rollback happened and makes the history
unable to answer "was v3 ever in force". Drafting the old rules under a new number
costs one row and keeps the history honest.

**5. The store assigns version numbers, never the caller.** A caller-supplied number
lets two authors both write v4 and makes "what was in force" ambiguous. This mirrors
the repository-wide rule that no caller identity or owner id comes from a request body.

**6. `approve` is not implemented, deliberately.** The lifecycle's full form includes
approval, which needs separation of duties (M3.3). A gate that always passes would be a
policy surface that *looks* governed and is not, and the failure would be invisible
because the surface exists. An absent gate is visible; a fake one is not.

**7. `name` on the adapter reports `"in-memory"`.** This follows NEX-046's
`source_name` precedent: an adapter that cannot be mistaken for durable storage is
worth a string constant. It is not cosmetic — it is the difference between a reader
asking "where is this stored" and assuming an answer.

**Carried forward.** Durable `PolicyVersionRepository` (NEX-048) must keep decisions 3
and 5 true at the database level, not only in the use case: a unique constraint on
`(policy_id, version_number)` and a guard that two rows cannot both be PUBLISHED for
one policy id. Reimplementing the lifecycle in SQL is not the goal; enforcing its two
invariants is.

## D-054 — Obligations are a separate axis on `PolicyDecision` (ADR-014)

**Run:** NEX-2026-11-27-54 · **Status:** decided, implementation not started

`PolicyEffect` has two members and its docstring argues deliberately against a third. The
security architecture names three effects and requires obligations be satisfied before an
operation proceeds. Both are right, and they are not in conflict once you separate the
questions: effect answers *may this proceed at all*, obligations answer *what must happen
for it to proceed*.

So obligations become a tuple on `PolicyDecision`, not a third effect. An obligation on a
`DENY` is a contradiction and raises. An obligation the gateway has no handler for
**denies** — that is the fail-closed rule, and it is what allows the type to land before
every obligation kind is implemented, without a window where it fails open.

Satisfaction happens at the enforcement point, not in `evaluate()`. `evaluate()` is pure
and cannot observe approvals or the clock; asking it to would require trusting a
caller-supplied "satisfied" flag, which is the exact claim the gateway exists to refuse.

Recorded as ADR-014 rather than implemented directly because it changes the shape of the
decision type that every enforcement path consumes. That is an architecture decision, and
the repository's rule is that architecture documents are contracts — a shape change gets an
ADR before code.

## D-069 — AMR factor independence (NEX-067)

**D-069a — a closed factor-family vocabulary, not an open one.** Each AMR method maps to one of
six families (`knowledge`, `one-time-code`, `sms`, `hardware-key`, `biometric`, `generic-mfa`)
and assurance requires two distinct families. The table is closed on purpose: an open or
prefix-matched scheme would let a new spelling (`otp-sms`, `webauthn-2`) be invented that reads
as a second factor. An unrecognised method is **ignored**, which can only understate assurance.
Understating costs a step-up prompt; overstating spends an obligation that exists to stop an
action.

**D-069b — `otp` and `sms` are separate families, deliberately.** A one-time code and an SMS
message are different channels even though the code is often *delivered* by SMS, and the review
named `sms + tel` as same-family while treating `otp + sms` as valid. Splitting them keeps
`pwd+otp` and `otp+fpt` multi-factor without letting `sms+tel` (one channel, two names) through.

**D-069c — did not use ACR values.** The review offered "factor category (or issuer-specific
ACR semantics)". ACR is issuer-defined, so a relying party that trusts it for *strength* is
trusting the issuer's policy rather than its own; a misconfigured issuer could assert a strong
ACR for a weak login, and there is no local evidence to contradict it. `amr` names methods,
which the relying party can classify itself. This keeps the decision inside our trust boundary.

**D-069d — a failing test was fixed, not worked around.** A first draft asserted
`["otp","totp","sms"]` was single-factor; it returned multi and failed. The test was wrong —
one-time code and SMS are two families — so the case was replaced with three genuinely
same-family spellings. The assertion was not loosened to fit.

## D-076 — an operator-grant rationale is optional by provenance, not by convenience (NEX-076)

**D-076a — the column is nullable because `granted_by` is.** The `rationale` column mirrors the
provenance field exactly: a grant with a human issuer must carry a reason, and a configuration
grant must not. This is the pairing rule, enforced in the domain, not two independent optional
fields a caller could combine freely. Making `rationale` unconditionally required would force the
configuration seeder to invent a reason for a decision whose reason is the reviewed deployment
itself; making it unconditionally optional would let the one case that matters — a human handing
out privilege — omit the justification.

**D-076b — no backfill, and the gap is recorded rather than filled.** Every pre-existing row is a
configuration grant by construction: the write path that sets `granted_by` was introduced in
NEX-074, so no human-issued grant can predate the rationale requirement. There is nothing in the
database from which to reconstruct a reason. Fabricating one would put a plausible-sounding
sentence into an audit record that no human ever wrote, which is strictly worse than an honest
NULL. A check constraint forbids the empty string so that "no record" and "a record that says
nothing" stay distinguishable.

**D-076c — one bound, declared twice, tested at both.** The length bound lives in
`MAX_RATIONALE_LENGTH` and is applied by both the Pydantic request schema and the domain value
object. This is deliberate duplication of a *constant*, not of logic: the boundary needs a cheap
`422` with a field name, and the domain needs to be safe for callers that never pass through HTTP.
They share the constant, so they cannot drift.

**Deliberately not done.** No rationale on the *revocation* path (there is no revocation path
yet), and no free-text field on the configuration seeder — see D-076a.

**D-079a — revocation is a fact on the row, not a delete of it.** A grant is kept precisely so
an auditor can read what authority existed. `DELETE` would remove the grant and, with it, the
evidence that the authority was withdrawn — the one fact the audit record is for. Both revokers
therefore write `revoked_at`/`revoked_by` and leave the row in place. Consequence accepted: every
read path must exclude revoked rows, and `OperatorGrant.is_active` is the single place that does —
both adapters (`active_grants`) route through it rather than filtering in their own query, so
there is one definition of "active" and no path can quietly omit the check.

**D-079e — a revoked grant is inactive regardless of the caller's clock.** `is_active` checks
`revoked_at` before any time comparison and does not compare it to `now`. Revocation only ever
removes authority, so honouring it "from the moment the revoker's clock says" could resurrect the
grant for a caller whose clock runs behind. Same family as R29, resolved in the fail-safe
direction. A future-dated revocation record still confers nothing immediately.

**D-079b — the pairing is enforced twice, on purpose.** `revoked_at` without `revoked_by`, or the
reverse, is a half-written fact that reads as a complete one. The domain refuses the pair, and a
`CHECK` constraint refuses it for any writer that bypasses the use case (a seeder, a migration,
psql). Unlike D-076c this is not duplication of a constant but of an *invariant*, and it is
justified because the two enforcers protect different populations: the domain protects callers,
the constraint protects the table.

**D-079c — `revoked_by` is SET NULL, not CASCADE.** A revocation must not be erasable by an
unrelated action. If the revoking operator's account is deleted, `CASCADE` would delete the
revocation record with it, silently restoring a grant in the audit trail's reading. `SET NULL`
keeps the instant and loses only the attribution — a degradation, and a visible one: the pairing
constraint forces `revoked_at` to stay, so a NULL `revoked_by` on a revoked row is legible as
"revoked, revoker removed".

**D-079d — no rationale field on the revocation path.** D-076 argued the *rationale* field
existed to justify handing privilege *out*. Withdrawing privilege is the fail-safe direction:
making it require a written reason would add friction exactly where the system should be cheap to
make safer, and would tempt a hurried operator to type "x". `revoked_by` + `revoked_at` is the
audit minimum. If revocation review is ever needed, it belongs in an approval workflow, not a
free-text column.

**Deliberately not done.** No cascade from revocation to the holder's sessions or tokens: an
operator grant is re-read per request from the repository, so revocation takes effect on the next
call without a token to invalidate. If a token cache is ever introduced, that reasoning stops
holding and this needs revisiting.

---

## D-082 — The operator access trail pages by keyset cursor, not by offset

**Context.** `GET /ops/access-report` returned at most `limit` newest entries and offered no
way to read further back, while retention keeps the log for years. NEX-081 had just made a
*paging* mistake visible on a neighbouring endpoint and it would have been easy to repeat it
here: reach for `offset`.

**Decision.** A keyset cursor. `OperatorAccessEntry.position` is an opaque, monotonic
insertion ordinal; the client passes the previous page's `next_position` back as
`before_position`, and the read returns entries strictly older than it.

**Why offset is wrong *here* specifically.** This endpoint is not a plain read: an operator
reading the trail is itself a granted operator read, and the gate records that read before
the report reads its page. Every request therefore inserts a row at the head of the very log
it is paging. An `OFFSET`-based page shifts by one row per page — page *n+1* repeats an entry
page *n* already showed and skips one it has not. A trail with invisible holes is worse than
a capped read, because it looks complete. NEX-081's sweep had the same lesson with a different
mechanism (a stable `(created_at, id)` order made an offset *total* there); the difference is
that the sweep does not append to what it reads.

**Consequences.**

- The SQL adapter's surrogate `id` is the position: unique, so a page boundary can never land
  between two entries. A cursor is anchored to an entry, not to a count.
- The in-memory ring must use a monotonic counter, not `len(entries)` — the ring evicts its
  oldest entry on overflow, so a length-derived ordinal would reuse a position a surviving
  entry still holds, and a cursor would skip rows.
- `position` is *not* a count: retention deletes rows and the ring evicts them, so position 42
  does not mean "forty-two entries exist". Documented on the port so no caller reads it as one.
- A non-positive cursor is rejected rather than read as "everything from now on". The
  capability gate still runs first, so a non-operator gets `404` and cannot infer from a `400`
  that the route parses `before_position`.
- `truncated` is true for a middle page as well as a filled one: "under-full" is not "the whole
  trail", and a client that treats an under-full page as completion will stop early.

**Not adopted.** No `total` count. Counting the retained trail costs a scan proportional to its
(retained for years) size on every page, and the number would be wrong the moment a read
appends. A client that needs to know it reached the end follows `next_position` until it is
null.

---

## D-097 — The roster excludes the terminal membership state only, not "anything not active" (NEX-097)

`SqlAlchemyOrganizationMembershipRepository.list_for_organization` now filters
`status != DEPROVISIONED`. The obvious alternative is `status == ACTIVE`, and it is wrong.

**Alternatives considered.**

- *`status == ACTIVE`.* Simplest to state, and it passes the two offboarding tests this run added.
  It also hides `SUSPENDED`, `INVITED` and `PENDING` memberships. Those are all states an
  administrator can move back to active, and the roster is where the administrator finds the
  membership id to act on. Filtering them would make suspension a one-way door through the only
  list that names the person. Rejected.
- *Filter in the router rather than the repository.* The router already computes
  `PageMeta(total=len(items))` from the repository's return value, so a router-side filter would
  leave `total` counting the hidden rows — a roster that says it has 41 members and shows 38. The
  defect this task fixes was exactly that miscount, so fixing the rows while keeping the count
  wrong would have been half a fix. Rejected: the filter belongs where `total` is computed.
- *Hard-delete the membership on offboarding.* Destroys the audit record of who was a member and
  when they left, and `DEPROVISIONED` exists precisely to retain it. Rejected in NEX-001.

**Adopted.** Filter only the terminal `DEPROVISIONED` state, in the repository, so rows and
`total` agree. `test_a_suspended_member_stays_in_the_roster` is the guard against the rejected
alternative, and it is a **proven** guard, not an assumed one: this run replaced the predicate
with `== ACTIVE` and the test went red (`1 failed, 2 passed`), then restored it and re-ran green
(`3 passed`). Do not "strengthen" it onto the deprovision path — its job is to fail for the wrong
fix, and a test that also fails for the right fix cannot do that job. Equally, do not weaken it
into "suspended rows are absent", which would agree with the wrong fix instead of contradicting
it.

## D-098 — The roster's total is counted by a separate query, not carried on the list (NEX-098)

*Context.* `GET /organizations/{id}/members` returned the whole roster and built `PageMeta(total=len(items))`.
`PageMeta` already had `limit` and `offset` fields; nothing populated them. There is no
per-organization member cap.

*Decision.* Page the roster and make the total a **separate `count_for_organization` call**, not a
property of the listing result.

*Why not the cheaper shape.* The cheapest change is to return a page plus the count computed in the same
statement — which is what most ORMs push you toward. Two reasons rejected it:

- A total carried **on** the list can be reconstructed from the list by a careless caller, and once one
  caller writes `total=len(items)` the defect is indistinguishable from correct code at the call site.
  A separate method makes `len()` structurally unavailable where a count is required.
- The total must survive a page that is **empty because it is past the end**. `len(items)` is `0` there
  and a client's pager would conclude the roster is empty and stop. The API test
  `test_a_page_beyond_the_roster_is_empty_not_an_error` pins this: on a one-member roster,
  `limit=10&offset=5` returns `items: []` with `meta.total == 1`.

*Why the count and the listing share `_roster_predicate`.* A count selecting a different set from the
listing reports a total no page can reach. That is the *same* defect as `len(items)` one layer down, and
it is the defect NEX-097 was opened to fix — so it must not be reintroduced while closing the bound.

*Why the count is an aggregate.* It reads no rows, so it costs the same at any tenant size. A `len()`
over a second full read would double the very cost the page exists to bound.

*Why `limit=None` still means the whole roster.* Internal callers (authorization checks, team membership
validation) legitimately need the set and never serialize it to a client. Only the client-facing read
bounds itself. `test_no_limit_still_returns_the_whole_roster` stops a later "bound everything" sweep from
breaking them.

*Why the order is `(created_at, id)`, not just `created_at`.* `OFFSET` paging over a non-total order is
not merely unstable: it can show one row twice **and** never show another. Memberships invited in one
request burst share `created_at` down to the timestamp, so the tie is not hypothetical. The persistence
test seeds every row at a single `TIED_AT` and inserts them in **reverse id order**, then asserts the
whole listing equals its id-sorted sequence — the ordering claim is pinned directly, not inferred from a
walk that a lucky engine would pass either way. Verified by dropping the `id` key: the test goes red.
Rejected: keyset paging on `(created_at, id)`. It is the better long-term answer, but it changes the wire
contract to a cursor, and this response already shipped `limit`/`offset` inside `PageMeta`. The trade is
recorded deliberately: `OFFSET` degrades on a very large roster, and a cursor is the upgrade to make if a
tenant ever gets there.

*Scope line.* `FoldersRepository.list_for_owner` stays unpaged. It is user-authored, small, and on no
paged route, so its page size *is* its total and the number is honest. Bounding it now would add a `Query`
surface and migration risk for no consumer. The rule is that a read gets a window when a **client** can
grow it, not when a docstring says it is large.

## D-099

*The demo identity provider is an authentication path and must obey the tenant-access seam.* NEX-006
closed the offboarding gap on the three human identity paths; NEX-017 closed it for agent-token
resolution (a fourth). The demo provider is a **fifth** and was not counted, so it selected a user after
checking only `is_active` and never the membership rule. A suspended or deprovisioned membership kept
authenticating in development.

*Why "only in development" is not a mitigation.* The demo provider is a live authentication path in every
dev and test deployment, and the component tests run against it (`tests/conftest.py`'s `client` is the
demo-auth app). A rule enforced on four paths and skipped on the fifth teaches the test suite, and anyone
reading it, that losing a membership does not end authenticated access — the exact model NEX-006 exists to
reject. The `tenant_access.py` docstring already claimed the seam was "shared by every path that
establishes an identity"; the honest fix was either to make it true or stop saying it. We made it true.

*Reuse the seam, do not re-derive it.* `demo_provider` calls `ensure_tenant_access`, the same use case the
OIDC, session, bearer and agent paths call, rather than reading memberships itself. A second copy of the
rule is how the paths drifted apart in the first place.

*Reconciling two tests, and why it is not weakening them.* `test_suspend_removes_all_authority` and
`test_reactivate_does_not_revive_a_deprovisioned_member` asserted a 404 for a caller who had just lost
their *only* membership. They were green before only because the demo path let that caller stay
authenticated past the boundary. Under the corrected rule the caller gets 401 at authentication, which is
what the bearer and session paths already do and what the tests in `test_tenant_access_bearer.py` assert.
Changing the expected status to 401 would have quietly redefined those tests from "the org is invisible"
to "the caller is signed out" — a different, weaker property. Instead each test now gives Bob a *second,
active* membership, so he remains authenticated and the original 404/422 assertions test the property they
name. The assertions are unchanged; only the caller's other tenant was added.

*Load-bearing, measured.* Reverting only `demo_provider.py` on this tree turns exactly the four refusal
tests in `test_tenant_access_demo.py` red and leaves both positive controls green. The positive controls
(active member, unaffiliated user) are the reason the file cannot pass by refusing everyone: they pin
`UNAFFILIATED` → bootstrap-allowed and `ACTIVE` → authenticated, which is the same shape NEX-017 decided.

## NEX-101 — the operator gate is pinned structurally, and its scope is stated

*Decision.* Extend the structural-guard approach to `OperatorGate`, the one control in front of every
platform-wide operational view, rather than adding more behavioural tests around it.

*Why this control.* `OperatorGate.authorize` is the only thing standing between an authenticated user
and a platform-wide aggregate. `ops.py` and `policies.py` carry `PrincipalDep` and `RateLimitDep`,
both of which any authenticated user satisfies, so if the gate is absent or late the view is simply
open. Fourteen use cases across six modules call it; that convention was the whole control.

*Why structural rather than behavioural.* A behavioural test proves one view is gated. The defect
that matters is the *next* view — written by someone who copied a neighbour that had since drifted.
Only a test that enumerates the container and both routers catches a use case that never asks, or a
route wired to one that does not.

*The four invariants, and why each earns its place.* Gate-before-any-read, because a late gate has
already leaked the number it was meant to withhold — a "gate first" docstring is not a mechanism.
Container-field resolution, because a field pointing at an ungated use case is the actual bug and it
is invisible in a diff. Router reachability, because a correctly gated use case wired to nothing, or
a route bypassing it, both pass a use-case-level test. Two-way registry reconciliation, because the
registry's own promise is that a view and its token land in the same change — one direction catches
an enforced operation with no token, the other a token enforcing nothing.

*The exclusion, stated rather than silent.* `GATED_ROUTERS` lists only `ops` and `policies`. The
`agents` and `notes` routers are owner-scoped and gated by the authorization provider instead; they
are not platform-wide, so `OperatorGate` is not their control and pinning them here would assert the
wrong property. Widening the list would require a domain judgement about which routers are
platform-wide, which is not something a syntactic test may decide for itself. The test's docstring
records the reason, because an unexplained exclusion is exactly where a coverage gap hides.

*Load-bearing, measured.* Blanking the gate call in `withholding_report.py` turned 5 tests red;
injecting a read before the gate in `GetPolicyHistory` turned the ordering test red. Both restored
with an empty `git diff` confirmed before the real commit. The docstring's own figure (fourteen use
cases, six modules) was resolved from the code at runtime rather than copied into the assertion.

*This is a third control, not a re-open.* The prior checkpoint closed the paging family
(NEX-082…NEX-098) and the auth-guard family (NEX-099b, NEX-100) and warned against re-opening them.
NEX-101 guards scope enforcement — neither route authentication nor identity providers. The
distinction is recorded in `STATE.md`, `DECISIONS.md` and the checkpoint precisely because a later
run reading only the family names would otherwise treat it as a duplicate.

*Residual limit, stated plainly.* This is a static proof, not a runtime one. A use case could call
`authorize` and then read data belonging to a different operation; the ordering test catches the
realistic shape of that defect (a read before the gate), not every possible one. The use-case tests
remain the behavioural evidence.

## D-100 — An unread roster is "unknown", not "empty" (NEX-131, `5e45620`)

**Context.** The structure tab loads every team's roster after the structure itself arrives, so a slow
or failing roster read cannot hide the units and teams. The first cut kept a `Record<teamId,
membership[]>` and defaulted a missing entry to `[]`. When the roster read failed, every team therefore
rendered "No members on this team yet." while a banner named the whole organization view.

**Decision.** Roster knowledge is three-valued: *loaded*, *known-empty*, or *unknown*. The console
tracks a `rostersLoaded` flag and hands each row `TeamMembership[] | null`; a `null` roster renders
"Roster unavailable." and hides the add form, because the candidate list cannot exclude existing
members without the roster.

**Alternatives rejected.** (a) Leave the empty-state text and rely on the banner — the banner describes
the organization, not the row, and "no members" is a factual claim about people that can be wrong;
this is exactly how an operator concludes a team was emptied. (b) Hide the team entirely — the
structure is still useful and the user needs to see which team failed. (c) Keep the add form with a
partial candidate list — it would offer existing members and turn a read failure into a guaranteed 422.

**Why it generalises.** Every list-backed panel can fail its read; the defect is not specific to
rosters. Render an unknown collection as unknown. The regression test makes the roster read throw and
fails on the pre-fix code (observed), so the guard is load-bearing rather than decorative.

## D-101 — The console offers only controls the server can grant (NEX-131, `5e45620`)

**Context.** Team writes are gated on `manage_teams`, reads on `view_organization`. A team-role change
has no endpoint at all.

**Decision.** Every team control is derived from the server-computed capability
(`caller_capabilities`), never from the caller's role name, and no control is offered for a capability
the API does not expose. Reading a roster therefore shows up for a plain `org_member`, while the add
form and Remove buttons do not; changing a team member's role is remove-then-re-add, which is what the
API supports.

**Alternatives rejected.** (a) Infer capability from the role client-side — the backend's matrix is
the authority and a client-side copy drifts (NEX-128 already had to correct exactly such a copy).
(b) Add a disabled role selector with a tooltip — it advertises a capability that does not exist and
invites a call the server would 404. (c) Add the endpoint — that is a backend slice with its own
authorization and audit requirements, out of scope for a UI gap-closing change and not something to
smuggle in.

**Ordering matters too.** The fake mirrors the server's check *order*: a team in another organization
is 404 before the target's organization membership is examined (422). Inverting that order would teach
the UI to render the wrong error for a foreign team and would hide a real server change if one landed.

## D-102 — A read gate and a write gate are different gates, and the console must show the difference (NEX-132, `fec35d5`)

**Context.** The identity-link routes have two authorization levels that do not coincide. Reading a
member's links requires `manage_memberships`. Linking or unlinking requires `manage_memberships`
*and* refuses a target whose role outranks the actor (`target.role.rank > actor.role.rank` → 403),
because attaching an IdP subject to a more privileged account is a takeover route.

**Decision.** The console renders the panel on the *read* gate and withholds only the *write*
controls on the rank guard, saying why in place of the form. The rank comparison uses the same
ordering as the server (`org_member` 1 … `org_owner` 5, verified value-for-value against
`_ORG_ROLE_RANK`).

**Alternatives rejected.** (a) Hide the whole panel when the rank guard would fail — that hides a
read the server explicitly permits, and the one case where an investigator most needs it (who can
log in as the owner?). (b) Show the controls and let the 403 teach the operator — an offered control
that is always refused is a lie about capability, and it turns a permission decision into a
user-facing error. (c) Client-side "am I an admin?" role-name checks — the server's capability
matrix is the authority; NEX-128 already had to correct a client-side copy that had drifted.

**The same reasoning produced the three-valued read rule** (NEX-131): "I could not read this" is not
"there is nothing to read". `onListIdentities` throws rather than returning `[]` when no
organization is selected, so an unavailable read can never be rendered as "No external identities
are linked."

## D-103 — "Dirty" means the user changed the document, so it is measured against the loaded document, not the stored bytes (NEX-136, `62039da`)

**Context.** The editor reported "Unsaved changes" on a freshly opened note. ProseMirror
re-serialises what it parses — `&middot;` becomes `·`, bare text gains a `<p>` — and TipTap
emits that canonical HTML as an update when the editor is created. `isDirty` compared
`draft.content` against `selectedNote.content`, so the editor's own normalisation read as a
user edit for every note whose stored body was not already canonical.

**Decision.** Dirtiness is a comparison between the draft and a `draftBaseline` that holds the
document as it was loaded or last saved. The editor reports its canonical form through a
separate `onCanonicalise` callback — not through `onChange` — and the workspace adopts it into
both the draft and the baseline. The title is untouched: a plain input has no normalisation.

**Why not the alternatives.**

- *Compare against the stored bytes and normalise the stored HTML on the server.* A migration
  of every note's content to TipTap's serialisation couples the domain to one editor
  implementation and would have to be redone for any other editor. The server also sanitises
  (`nh3`) and must stay the authority on stored content, not on an editor's whitespace choices.
- *Treat the first `onChange` after a load as "not an edit" (a latch).* The update fires with
  content, not with intent, and a user who types into a note before the latch clears would have
  their edit silently discarded — a data-loss path in exchange for a UI fix.
- *Compare normalised forms at the point of comparison* (strip entities, re-parse both sides in
  `isDirty`). It puts a parser in the hook, still guesses at what the editor would produce, and
  keeps the comparison guessing instead of recording the truth the editor already knows.

**Cost, stated plainly.** The baseline is state that must be kept in step with the draft. It is
set wherever a note becomes readable (`loadNote`, `saveNote`) and advanced by the editor's own
report; it is deliberately *not* reset when the selection clears, because `isDirty` never reads
it then. The first version of this change did reset it in two such places, and a review proved
no test could observe either — so they were removed and the invariant documented at the
declaration instead. A future path that makes a note readable without setting the baseline would
make the dirty flag lie, which is why the invariant is written down rather than implied.

**Known limit.** `toggleStar` and `moveNote` replace `selectedNote` without touching the draft, so
an external change observed through them leaves a stale-but-clean view. The 409 conflict banner
remains the designed signal for a stale save, and the previous behaviour (a dirty flag that fired
on a star toggle for entity-bearing content) was an accident of the old comparison, not a
detector.

---

## D-104 — The client owns the note-list page cursor, and refuses to page a list being replaced (NEX-137, `8903ce9`)

**Context.** `GET /notes` has taken `limit`/`offset` and returned `meta.total` since it was paged,
and the frontend never sent either: the list said "Showing 20 of 33 notes." and the other thirteen
were unreachable. Adding a control raises questions the ticket does not answer — who decides the
page size, what the cursor advances by, and what happens to a page that is in flight when the list
underneath it changes.

**Decision.** The workspace owns a cursor and the page size, sends `limit=NOTES_PAGE_SIZE`
explicitly, and advances the cursor by the number of rows the **server** returned rather than by
the number that survived de-duplication. Every load that replaces the list bumps a generation, and
a page is merged only if it was issued under the current one; `loadMoreNotes` also refuses to run
while such a load is in flight.

**Why not the alternatives.**

- *Let the server default decide the page size.* The default is a deployment setting, so how many
  notes a user can reach would be decided by something the client neither chose nor displays.
- *Advance the cursor by `notes.length` after merging.* An overlapping page (a note edited between
  two requests can slide forward) would leave the cursor short and the same rows would be fetched
  again, so a user with a busy dataset could never reach the end.
- *Rely on the generation guard alone for an in-flight page during a reload.* It discards answers
  issued *before* the reload, not a page issued *during* it: that page goes out against the new
  filters with the old cursor and lands after the replacement, so the list shows page 1 and a
  window from the middle of the new set with the pages between them missing. Found in review, not
  before it — the guard is pinned by a test that fails without it.

**Cost, stated plainly.** Paging is offset-based, so a note deleted between two pages can be
skipped until the next reload; a snapshot cursor is the fix and it is not what the endpoint offers.
The fake client now pages by default (20, like the server) and reports the whole authorized set as
`meta.total`, so a test cannot silently depend on a list shape the real route never returns.


## D-105 — A model-backed composer writes prose, never facts, and the application keeps the status

**Context.** Issue #62 asks for "bounded natural-language answer composition", and the composition
port was written for it: `AnswerComposer` takes a brief of already-authorized, already-bounded
evidence and returns a headline, findings, and caveats. Only the deterministic implementation
existed, so the architecture anticipated a model and no model was wired. The tempting shape is to
hand the model the evidence and accept its findings.

**Decision.** `HttpAnswerComposer` accepts the model's headline, finding titles, summaries,
rationales, and caveats — and derives everything else in the application:

- a citation's quoted text is **copied from the evidence item** the model named, so a fabricated
  quote has no path to the answer rather than a check that must catch it;
- a finding's `status` and `confidence` come from `application/composition/assessment.py`, the same
  fixed rules the deterministic composer uses;
- a finding's `topic` is the majority topic of the sources it cites;
- `priority` is the model's list order, because ranking is the judgement being bought.

Any violation — unknown source id, empty finding, duplicate citation, wrong type, oversized body,
non-200, timeout — raises, and the caller falls back to the deterministic composer and reports it.

**Why not the alternatives.**

- *Let the model choose `status`.* The status is the product's honesty guarantee: "documented open"
  means the note said the work was unfinished. A model reading "we met the target and closed the
  risk" and answering "still open" would reintroduce exactly the overstatement the marker list was
  pruned to prevent — and no test could see it, because the enum value is legal.
- *Let the model write the quote.* Then `composition_violations` becomes the only defence, and it
  only proves the quote appears *somewhere* in the excerpt. Copying the excerpt is stronger and
  cheaper: the failure mode is removed rather than detected.
- *Treat a partly-bad composition as usable.* "The model's answer, minus the parts we disliked" is
  an answer nobody wrote and nobody reviewed.
- *Turn judgment (Jev) into the composer.* Jev answers a closed question with a bounded number; a
  prose composer is a different port with a different disclosure story. Conflating them is how a
  probability API gets described as a language model.

**Cost, stated plainly.** The model cannot express "these two sources contradict each other" as a
status — that is derived — and its own confidence is ignored, so its sense of uncertainty does not
reach the reader. It also cannot add a source the brief lacked, which means a question whose
evidence was retrieved poorly is worded well over poor evidence; retrieval, not composition, is the
lever there. No vendor composer endpoint has been exercised: the adapter and its fallback are tested
against a fake transport, and `diagnostics.composer` exists so the first live answer is checkable
rather than assumed.

## D-106 — A test's defaults come from the model, not from the shell that started pytest (NEX-143, `e464348`)

**Context.** `Settings` is a `pydantic_settings` model with no env prefix, so every field resolves
from the process environment and from a `.env` in the working directory. Tests construct it and
assert defaults for the fields they did not override. Those were not defaults; they were whatever
the developer had exported. Issue #69 recorded 52 failures and 1062 errors from the variables
`AGENTS.md` tells a developer to export for a local run. On `ai-dev` that exact list no longer
fails, because the shared fixtures override most of those names and #68 had already made the
`ASK_COMPOSER*` settings tests hermetic — but the class of defect was intact: `ASK_MAX_SCAN=1`
failed an Ask test and `DEFAULT_PAGE_SIZE=3` failed a showcase test. Same commit, same machine,
different shell, different result.

**Decision.** An autouse fixture clears every `Settings` field's environment variable and disables
`.env` loading for every test. The names are derived from `Settings.model_fields` (matched
case-insensitively), so a setting added later is covered automatically rather than depending on
someone extending a list. Environment-parsing tests keep their coverage by setting what they need
with `monkeypatch.setenv`, after the fixture has run.

**Why not the alternatives.**

- *Hand-maintain a list of the variables in the README.* It is correct until the next setting is
  added, and the failure mode is silent: a new field leaks again and no test notices.
- *Pass `_env_file=None` at every test call site.* It closes the file channel only where a test
  constructs `Settings`; the CLI constructs it too, and tests drive the CLI in process. Disabling
  the class-level default is the only place that covers both.
- *Let each test clean up after itself.* The leak is in the setup, before the test body, so there
  is nothing for the test to clean.

**Cost, stated plainly.** A test that wants ambient configuration must now say so. That is the
point, but it means a future test that silently relied on the developer's shell will fail — which
is the defect being fixed, not a regression. The `.env` channel is closed in process; a subprocess
that re-reads `.env` from its own cwd is outside a class-level toggle, and no current test spawns
the service that way. The regression proof is a subprocess run of a real test under a polluted
environment, so the guarantee is exercised the way a developer would break it.

## D-107 — Revocation data is only meaningful for the authority that issued the certificate (NEX-144, `c86c48b`)

**Context.** The CAC adapter shipped with a CRL mode that read an operator-supplied file and
looked the leaf's serial number up in it. It never checked that the CRL's issuer matched the
certificate's issuer, and it never verified the CRL's signature. Two consequences: a bundle that
trusts several authorities would silently under-check every certificate whose issuer the one file
did not cover, and a replaced file carrying the right issuer name but the wrong key would be read
as "not revoked" — the most dangerous possible answer.

**Decision.** Revocation runs after chain verification, because the check needs the issuing
certificate. A CRL whose issuer does not match the certificate is treated as *unavailable* (so
`fail_closed` refuses the login) rather than as evidence of non-revocation. A CRL whose signature
does not verify against the issuing CA found in the forwarded chain or the trusted bundle is
refused outright. One file still covers one issuer; a multi-CA deployment needs one CRL per issuer,
and the failure mode is now explicit instead of silent.

**Why not the alternatives.**

- *Keep trusting the file because it is local configuration.* Then the CA bundle is
  cryptographically anchored and the revocation file is not; a file-copy mistake is invisible.
  Verifying the signature costs one call and makes the trust boundary uniform.
- *Treat an issuer mismatch as "not revoked".* That is a claim the data cannot support. "Cannot
  determine" is the honest answer, and it already has a configured policy.
- *Fail open on an invalid signature.* An invalid signature is not a missing CRL; it is evidence
  the file is not what it claims. `fail_open` remains available for genuine unavailability.

**Cost, stated plainly.** A deployment with several issuing CAs must now supply a CRL that covers
the certificate being presented; one file cannot do it. That is a real operational constraint, and
it is better to discover it at login with a clear refusal than to believe revocation is being
enforced when it is not.

## D-108 — An adapter is only as verified as the contract behind it (NEX-140, `c2bf416`)

**Context.** NEX-140 adds a state-aware adapter whose module describes the vendor's wire shapes as
fact: `state` plus typed questions, `noul` / `choice` / `score` answers, probability distributions,
`|2p - 1|` as the confidence for a yes/no answer, and an expected rubric level rescaled by
`len(rubric) - 1`. The PR's own body said "no live Jev call is claimed anywhere", and every test
uses `httpx.MockTransport`. But the repository documentation still read as if the integration were
verified, because the only limitation statement predated the adapter.

**Decision.** An implemented adapter and a verified integration are different claims, and the
repository states which one it holds. `docs/JEV_MCP_INTEGRATION.md` §6.1 records the adapter as
*implemented, not verified live*: no authoritative vendor contract is present, no live request is
recorded, and `DECISIONING_PROVIDER=systemone` is not a working production integration until a
recorded live exchange and a conformance run exist. The stub stays the default. `docs/API.md` and
`.env.example` repeat the limitation where an operator will meet it.

**Why not remove the adapter until the contract arrives.** The transport, bounds, abstention
behaviour, selection validation and conformance suite are independent of the wire shape and are
already reviewed and tested; deleting them would throw away work the contract will need. The risk
is not the code, it is a reader believing the code proves the integration.

**Why not mark it verified because the shapes are plausible.** Plausibility is what a guessed
contract looks like. Issue #7 exists precisely because a "working" integration against an invented
shape fails against the real service, and a passing mock suite would not reveal it.

**Cost, stated plainly.** Enabling `systemone` now is an explicit operator decision to send
approved facts to an endpoint whose answer shape this repository cannot vouch for. That is visible
at boot, in the docs, and in the environment template rather than buried in a module docstring.

---

## D-109 — Pantheon replaces NEXUS as the agent framework; the tooling keeps its name (NEX-145, `92ba9d2`)

**Context.** The repository ran on a five-skill NEXUS framework: coordination,
architecture guardianship, autonomous recovery, dependency planning, and vertical
slices, plus `NEXUS.md`. It also carries `tools/nexus_*` — eight CLIs that enforce
the branch policy, bind reviews to a SHA, cap remediation cycles, and verify that
a merge landed on `ai-dev` — and a `docs/NEXUS/` state set that those tools read
and write. The mission is to adopt the nine-skill Pantheon framework from
`anotherhale/orynth` and fully retire NEXUS: a replacement, not a layer.

The hazard is that "retire NEXUS" reads as "delete everything called nexus". The
skills are prose an agent loads; the tools are the only mechanical enforcement of
the branch and review contract. Deleting the second to satisfy the first would
remove the guard while leaving the documents that describe it.

**Decision.** The *agent framework* becomes Pantheon: nine skills under
`.agents/skills/`, catalogued in `.agents/skills/pantheon/README.md`, described by
`PANTHEON.md`, which replaces `NEXUS.md`. The five NEXUS skill directories are
deleted and their capabilities mapped onto the Pantheon roles. The *enforcement
infrastructure* keeps its name: `tools/nexus_*`, `docs/NEXUS/` (state, checkpoint,
review ledger, branch contract), and the `nexus/**` work-branch prefix are
unchanged, and the Pantheon skills instruct the agent to keep using them.

The policy check was widened while it was being repointed: it globs every
`*/SKILL.md`, not `nexus-*`, so a future skill cannot reintroduce a policy
contradiction by being named something else. A new
`tests/architecture/test_pantheon_framework.py` guards the structure — nine
skills, no legacy directory, no active instruction invoking a retired skill, and
the separation-of-duties statements that keep ATHENA from approving itself,
THEMIS read-only and non-merging, and APOLLO distinct from review.

**Alternatives rejected.**

- *Keep NEXUS alongside Pantheon.* Two authorities for the same decisions, and
  the contradiction the branch-policy test was written to catch (one document
  saying "target `main`", another "never merge `main`") returns in a new form.
  The mission explicitly forbids it.
- *Rename `tools/nexus_*` and `docs/NEXUS/` to `pantheon_*`/`docs/PANTHEON/`.*
  Cosmetic, and expensive: the review ledger is SHA-bound history read by
  `nexus_review`, the branch contract path is asserted by a test, and every
  execution-log entry references the current paths. A rename is a separate,
  larger change with its own migration; it buys nothing for this mission.
- *Port Orynth's IEC runtime vocabulary.* Those concepts describe a different
  product's runtime. Importing them would describe a system this repository does
  not have — the same defect class as claiming an unverified integration.
- *Author nine skills from scratch instead of importing.* The mission is to
  replace the framework with Pantheon, not to invent a lookalike; importing and
  adapting keeps the names, responsibilities and operating principles traceable
  to the source commit.

## D-110 — A column's type is part of its contract; parity is checked where the provider differs (NEX-146, `362ed17`)

**Context.** Three migrations (`e5a9c3b7d812`, `7c4e9b2a81f5`, `c4e7a1b93d05`)
declared `sa.DateTime(timezone=True)` for
`agent_approval_requests.second_decided_at`, `operator_grants.revoked_at` and
`policy_versions.approved_at`; the models declare `UTCDateTime`. SQLite stores
both spellings identically, so the whole suite — and every local gate — agreed
with both. On PostgreSQL they are different types, and `alembic check` reported
the drift the first time it was run against a real server. ADR-006 had promised
"no drift on either provider" since the decorator landed; nothing enforced it.

The behavioural half is worse than the schema half. `UTCDateTime` exists because
PostgreSQL converts an aware datetime to the session's wall clock on a
timezone-less column; it avoids that by binding a *naive* UTC value. A
timezone-aware column reintroduces the same shift from the other side: the naive
value is interpreted in the session's timezone, so the stored instant moves by the
server's offset and the row reads back wrong.

**Decision.** The database is brought to the models, not the models to the
database. Revision `e6b3d7f21a48` converts the three columns to `TIMESTAMP WITHOUT
TIME ZONE` on PostgreSQL with `USING <column> AT TIME ZONE 'UTC'`, which keeps the
instant and does not depend on the deploy session's timezone; SQLite is a no-op.
`tests/persistence/test_postgres_schema_parity.py` builds the schema with Alembic
and pins both the column types and `compare_metadata` equality, and CI gained a
`backend-postgres` job plus `alembic check` on SQLite so the promise is enforced
rather than narrated.

**Alternatives rejected.**

- *Change the models to `DateTime(timezone=True)`.* That is the alternative ADR-006
  already rejected: it makes the schema provider-dependent, and it would leave
  `UTCDateTime`'s normalisation contract describing a column that no longer obeys
  it. It also converts a latent shift into a permanent one for every future write.
- *Leave the columns and document the drift.* `alembic check` would stay red on
  PostgreSQL forever, which trains readers to ignore it — the same failure mode as
  a permanently skipped test.
- *A bare `ALTER COLUMN … TYPE timestamp`.* PostgreSQL would reinterpret existing
  values in the session timezone, moving every stored revocation, approval and
  second-signature instant by the server's offset. The explicit `USING` clause is
  the whole point.
- *Repair rows already written through a non-UTC session.* Not possible: the value
  the application bound is not recoverable from a shifted instant. The migration
  preserves what the application has been reading and stops further movement; a
  deployment that needs the old values corrected has to know what wrote them.

## D-111 — Alembic's autogenerate cannot see a CHECK constraint, so the schema test names them itself (NEX-147, `a53be16`)

**Context.** NEX-146 added `compare_metadata(...) == []` as the parity gate between
the migrated schema and the models, and its THEMIS review recorded the limit as a
LOW finding: Alembic does not compare CHECK constraints. Acting on that finding
found a defect rather than a formality. `tool_invocations` declares four checks;
revision `5d0b71f8ac34` created two, and `b2e5c81f4a07` added the `previous_hash`
and `intent_hash` **columns** without the length checks the model declares. Every
test builds its schema from the model with `create_all` on SQLite, so the checks
were enforced throughout the suite and missing from every migrated database —
production is PostgreSQL. It is the NEX-124 class again (`ck_organization_audit_events_*`
against `audit_*`), one layer further out: then the names disagreed, here the
constraint was never created at all.

**Decision.** The parity test compares CHECK-constraint **names** per table
directly, reading `pg_constraint` joined to `pg_class` and scoped by
`current_schema()`. Revision `f2c8a91d6e07` creates the two missing constraints.
The comparison is deliberately by name, not by expression: PostgreSQL rewrites a
check's text (`status = 'active'` becomes `status::text = 'active'::character varying`),
so an expression comparison would fail on formatting rather than meaning and
would be normalised away by whoever fixed it. The name is the part the models and
migrations must agree on, and it is the part that was wrong both times.

**Alternatives rejected.**

- *Let `alembic check` stand as the parity gate.* It cannot see this constraint
  type at all, so the gate would keep reporting a clean schema while a model
  invariant is unenforced in production. A green check that cannot fail is worse
  than no check, because it is read as evidence.
- *Compare rendered expressions.* See above: normalisation, not meaning. It would
  also be provider-specific, which is the thing ADR-006 exists to avoid.
- *Assert enforcement by inserting a bad row.* Requires seeding an agent, a token
  and a user to satisfy the foreign keys, to prove something PostgreSQL
  guarantees by definition — a present CHECK constraint is enforced. Existence is
  the invariant that can actually be wrong.
- *Add the checks to the models only and let `create_all` carry them.* That is
  precisely the state that produced the defect.

## D-112 — A gate that takes its evidence from the party it judges cannot fail (NEX-148, `d17d7e7`)

**Context.** `nexus_merge` exists to prove a merge landed on `ai-dev` and left
`main` alone. It read the *after* refs itself and took the *before* refs from the
command line, unchecked. `integration_advanced` is `integration_before !=
integration_after`, so any SHA that merely differed from the new head satisfied it.
This session ran the gate against PR #73 with a fabricated SHA and received
`VERIFIED`, a claim about a value that appears nowhere in the repository.

**Decision.** The before-ref is **observed**: the PR's merge commit comes from
GitHub and its first parent is the head the branch had when the merge landed.
`--integration-before` survives as an optional cross-check — supplied and correct
it passes, supplied and wrong it exits `1` naming the true parent — so the flag
can no longer be evidence, only a claim that is tested. Where ancestry cannot be
established (a rebase merge, a parentless commit) the tool fails closed rather than
inventing a before-state.

**Alternatives rejected.**

- *Leave the flag and document the risk.* A documented hole in the gate is still a
  hole: the tool is run by an agent under time pressure, and "pass the SHA you
  observed" is exactly the instruction a careless run satisfies by copying the
  value it is trying to prove.
- *Check that the supplied value is an ancestor of the new head.* Better, but it
  still lets the caller choose the starting point; a value far enough back is an
  ancestor and still reads as "advanced". The merge commit's parent is the only
  observation that names the actual starting point.
- *Require `git fetch` and walk history locally.* The clone's refspec maps only
  `refs/heads/main`, so `origin/ai-dev` can be a frozen snapshot that agrees with
  itself — the reason the existing code reads refs with `ls-remote` and not
  `rev-parse`.

**Consequence, and what is still open.** `--release-before` has the same shape and
cannot be derived after the fact: it is compared for equality with the live
`main`, so a caller who copies the observed value always passes. That is now
stated in the tool rather than implied away, and NEX-149 carries the fix — chain
each run to the release head the previous run recorded.

## D-113 — A fact that cannot be observed afterwards is anchored to recorded state (NEX-149, `c47fc06`)

**Context.** NEX-148 made the `ai-dev` before-ref observable (the merge commit's
parent). `main` has no equivalent: nothing in git records where it pointed before
you looked, so `--release-before` remained a caller assertion compared for equality
with the live branch. Any caller could satisfy it by copying the value it was
supposed to prove.

**Decision.** The comparison is chained to durable state. `CHECKPOINT.json` records
`release_head` — the `main` head the last verification observed — and each run
compares the live `main` against *that*, not against what it was told. A `main`
that moved between runs therefore reports `RELEASE_MOVED` (exit `10`), and a
checkpoint without the field fails closed. `--release-before` is retained only as a
cross-check that exits `1` when it disagrees with the record.

**Alternatives rejected.**

- *Drop the flag and compare nothing.* The check would then be absent rather than
  unfalsifiable, which is worse: the boundary question is real.
- *Trust the caller and document the gap.* That is what NEX-148 replaced for the
  integration branch, for the reason that a documented hole is still a hole.
- *Reconstruct `main`'s history from reflogs or the API.* The API exposes only the
  current head, and a local reflog records what this clone fetched, not what the
  remote did — the same stale-ref hazard `nexus_merge` already reads around with
  `ls-remote`.

**Consequence.** Advancing `release_head` becomes an operational step in the state
commit. Forgetting it blocks the next verification with an actionable error instead
of passing silently, and a deliberate owner promotion of `ai-dev` into `main` now
surfaces as `RELEASE_MOVED` — which is the honest report, not noise.

## D-114 — A refusal is an answer, and an opinion is not an action (NEX-150)

**Context.** The decisioning layer had a port, a state-aware adapter, a closed
question catalogue and a conformance suite, but no product caller: the only thing
that asked it anything was a synthetic scenario that reads no record. Adding a
real caller forced two questions the demo had let us avoid.

*What does the model declining mean?* Jev answers a question it will not answer
with `{"type": "refusal"}`. The adapter treated that as `MALFORMED_OUTPUT`, which
is a claim about **our** parsing, and `PROVIDER_ERROR`, which is a claim about
**their** availability. Neither is true, and each sends an operator to the wrong
place.

*What does the client see?* A response reporting only `choice: low_risk` reads as
a decision. It is not one: the application decides whether to use an opinion,
against a threshold the model does not control.

**Decision.**

1. A refusal abstains with its own reason, `PROVIDER_REFUSED`. The abstention
   vocabulary distinguishes *declined* from *malformed* from *unreachable*,
   because the three have different remedies.
2. The response carries both halves: the provider's answer (`choice`, `score`,
   `probabilities`, `confidence`) **and** the application's judgement of it
   (`accepted`, `abstention_reason`, `explanation`). `advisory_only` is always
   `true`.
3. The question is a name from a closed subset of the catalogue; the wording, the
   answer shape and the candidate set come from the domain. The client chooses
   *which* question, never *what* it says.
4. Note text reaches a provider only under the operator's existing disclosure
   switch (`ASK_JUDGMENT_SCOPE=excerpts`), never by default, and the approved
   state is echoed back so a reviewer can see what left the process.

**Alternatives rejected.**

- *Map a refusal to `LOW_CONFIDENCE`.* That reads as "the model was unsure" — a
  different claim about a model that was certain enough to decline.
- *Return `409`/`422` when the model declines.* The request was valid and the
  provider answered; an HTTP error would invite a retry of a settled question.
- *Return only the provider's answer and let the UI decide.* The threshold, the
  acceptance rule and the abstention vocabulary are application policy; in a
  component, two clients could disagree about the same opinion.
- *Send the note's content by default because answers improve.* Whether to
  disclose is an operator's decision, not a feature's.

**Consequence.** A UI can show an opinion and, beside it, whether the application
used it — and a provider that declines is visibly different from one that broke.
Issue #7 stays open: a live observation is not a contract.

---

## D-115 — One bound for text that leaves the process, and the mark fits inside it (NEX-151)

**Context.** Two surfaces disclose note text to a judgment provider: Ask's
evidence excerpts (`domain/ask/evidence.py`) and a note review's excerpt
(`application/use_cases/note_judgment.py`). Each bounded it itself. Ask truncated
on a word boundary and appended `…`; the review sliced at 200 characters with no
mark at all. THEMIS recorded the consequence during the NEX-150 review: *the
excerpt is truncated before the envelope, so an over-cap excerpt is silently a
prefix.*

Two defects hide in that arrangement, and only the second is visible from the
outside:

1. **A silent cut.** A review's excerpt ended mid-word. The provider was asked a
   question about a sentence that looks finished, and nothing in the request or
   the echoed state said otherwise.
2. **A mark that does not fit.** Ask's renderer appended `…` *after* taking
   `limit` characters, so it could return 201 characters against a 200-character
   cap. `ContextEnvelope.from_candidates` measures the rendered value, classifies
   anything over the cap as withheld, and names it in
   `over_cap_context_fields`. An excerpt whose first 200 characters contained no
   space was therefore not truncated — it was **dropped**, and the disclosure
   report said the field was over cap rather than absent by policy. Measured, not
   reasoned: `"x" * 5000` renders to 201 characters and is withheld.

**Decision.**

1. One renderer, `bounded_text`, in `domain/agent/context.py` beside
   `MAX_FIELD_VALUE_LENGTH` — the cap and the way to respect it live together.
   Both surfaces call it; `ask._bounded` and `evidence._bounded` are thin
   delegates.
2. The renderer guarantees `len(result) <= limit`. The ellipsis is taken out of
   the budget, not added to it. A marker that pushes the value over the cap it was
   asked to honour is worse than no marker, because it converts a disclosure into
   a withholding.
3. A cut is always marked, so the mark is visible in the provider's prompt *and*
   in the approved state echoed to the caller. "We sent the whole note" is not a
   mistake a future adapter can make silently.
4. The review response says whether its excerpt was cut (`excerpt_truncated`), and
   the panel says so too. An opinion about the opening passage is a different
   claim from an opinion about the note, and the reader is told which one they
   have.

**Alternatives rejected.**

- *Leave each surface its own bound.* Then the disclosure limit depends on which
  route you called, and no document can state it.
- *Slice at exactly `limit` and accept the overrun.* That is the dropped-excerpt
  defect above: the field never reaches the provider.
- *Return the cut flag without the mark.* The provider — the thing computing the
  answer — still sees a sentence that looks finished. The flag only helps a human
  reading the response afterwards.
- *Truncate to a larger cap so cutting is rare.* The cap is a disclosure
  decision, not a rendering detail; enlarging it to avoid an edge case inverts the
  reason it exists.

**Consequence.** One number describes what any judgment surface may send, the
cut is visible on both sides of the boundary, and a long excerpt is sent cut
rather than withheld. `TestBoundedText` pins the two properties (mark present,
value within the cap).

Mutation counts are a property of the suite *and* of the mutation, so both are
named. On the committed content (3 196 tests): replacing the renderer with
`return text[:limit]` — no word boundary, no mark — fails **five**; dropping only
the ellipsis fails **five**; appending the mark past the cap
(`text[:limit] + "…"`, the original Ask defect) fails **six**. Earlier numbers are
historical, not current: four at `dd8a4f3` (a smaller suite), and five at
`6f12809` for a slice-at-limit mutation that kept the word-boundary logic
(measured repo-wide by THEMIS).

**What the review added.** THEMIS found that three of the properties this decision
relies on were asserted by tests that pass without them: the word-boundary case
asserted something a hard cut also satisfies, the `scope == excerpts` guard had no
test at all, and a non-positive limit escaped the guarantee entirely (`text[:-1]`
is a slice, not an empty window). The guarantee is now enforced by refusing a
non-positive limit — a disclosure bound of zero is a caller bug, and returning
`""` would look like a successful bound — and each mutation now fails the test
written for it. A test that survives the mutation it exists to catch is worse than
no test: it certifies the bug.

**What the second review added.** The flag also has to describe what *left the
process*, and two settings can stop the text leaving: `scope` (no text at all) and
`enabled` (the provider is never called). The guard covered the first and not the
second, so a disabled review of a long note reported a cut passage it never sent.
The flag is now computed from `enabled` as well, in the use case — the client
renders the field rather than second-guessing it, because a UI that filters a
server claim leaves every other consumer of that claim uncorrected. `state` still
echoes the prepared excerpt when decisioning is disabled; that is the separate
NEX-150 question of what "sent" means in the echoed state, not the flag.

## D-116 — An association is a discovery signal, not a permission (NEX-81, `1a7d5c3`)

The multi-note judgment needs to find notes around an anchor. The safe shape is
not "the anchor's project, so every note in it is in scope": a project, team,
label, or typed relationship may only put a note on the candidate list. Every
candidate is loaded again through the same note-read policy as
`GET /notes/{id}`, and then checked against the external-disclosure policy
separately. A private note linked to the anchor is silently absent — not a 403,
not a title in provenance, not a count in the response.

Read permission is not disclosure approval. The default policy is owner-only, so
a note shared READ with the caller can be visible in the note-context panel and
still be withheld from Jev. That is deliberate, and the response says only that
the anchor was not disclosed; it never names the withheld candidate.

The switch is off by default (`MULTI_NOTE_CONTEXT_ENABLED=false`) so the existing
single-note contract is unchanged. Turning it on does not widen
`ASK_JUDGMENT_SCOPE`: metadata-only stays metadata-only. The assembler is bounded
before it loads anything (60 discovery candidates, 5 sources, 200 chars per
excerpt, 1 000 chars aggregate), deduplicates by note id while preserving every
inclusion reason, and ranks deterministically. `considered_count` is diagnostic
only and is not exposed, because a count of inaccessible candidates is still a
disclosure about their existence.

