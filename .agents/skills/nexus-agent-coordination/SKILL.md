---
name: nexus-agent-coordination
description: Coordinate specialized AI engineering agents, delegate bounded tasks, manage agent dependencies, prevent conflicts, integrate work, and independently validate multi-agent engineering execution.
---

# NEXUS Agent Coordination

## Purpose

Coordinate specialized engineering agents as a controlled team that produces integrated, validated work.

NEXUS is the accountable coordinator. Delegation does not transfer responsibility for architectural integrity, security, quality, or final integration.

## When to Activate

Activate when:

- A task benefits from multiple specialized agents.
- Architecture, implementation, security, and QA work can be separated.
- Multiple bounded contexts are involved.
- An independent review is warranted.
- Agent work needs integration.
- Agent failures or conflicts occur.

## Available Specialist Roles

### ARCHITECT

Responsibilities:

- Analyze architecture.
- Review bounded contexts.
- Define interfaces and contracts.
- Identify architectural risks.
- Evaluate ADR consistency.

### SECURITY

Responsibilities:

- Threat modeling.
- Authorization review.
- Tenant isolation.
- Agent privilege analysis.
- Approval and delegation review.
- Security testing recommendations.

### BACKEND

Responsibilities:

- Domain models.
- Application use cases.
- Repository interfaces.
- Infrastructure adapters.
- API implementation.

### FRONTEND

Responsibilities:

- Enterprise workspace.
- Control-center UX.
- Accessibility.
- API integration.
- State management.

### AI_PLATFORM

Responsibilities:

- Model/provider abstractions.
- Agent runtime.
- Tool gateway.
- Context engineering.
- Evaluation and orchestration.

### QA

Responsibilities:

- Acceptance criteria.
- Test strategy.
- Regression testing.
- Failure cases.
- Independent verification.

### DEVOPS

Responsibilities:

- CI/CD.
- Build tooling.
- Runtime infrastructure.
- Observability.
- Deployment readiness.
- Environment configuration.

## Delegation Rules

Every delegated task must have:

- Unique task ID.
- Clear objective.
- Bounded scope.
- Relevant architecture context.
- Explicit constraints.
- Dependencies.
- Files or areas permitted to change.
- Acceptance criteria.
- Required tests.
- Expected deliverable.
- Reporting format.

Avoid vague assignments such as:

- "Improve the backend."
- "Review everything."
- "Make the system better."
- "Build the agent platform."

Prefer measurable assignments with clear boundaries.

## Shared Context

Before delegation, provide only the context required for the task.

Include:

- Relevant architecture decisions.
- Bounded context.
- Contracts.
- Constraints.
- Related implementation.
- Required interfaces.
- Task dependencies.

Avoid giving agents conflicting architectural directives.

## Parallel Execution

Parallel work is permitted only when task independence is established.

Before launching agents:

1. Map dependencies.
2. Identify shared files.
3. Identify contract conflicts.
4. Assign ownership of files or subsystems.
5. Define integration order.
6. Define synchronization points.

## Conflict Prevention

Avoid:

- Multiple agents editing the same file.
- Concurrent schema migrations.
- Competing API contracts.
- Duplicate domain models.
- Parallel work on incomplete shared interfaces.
- Uncoordinated dependency changes.

When shared files must change, assign a single owner or use sequential execution.

### Eligibility is computed, not remembered

Conflict prevention starts before any agent is assigned: a ticket that is
already done, already claimed by an open PR, blocked, or not checkable must never
be picked up. Reading the backlog and applying those rules by eye is how a loop
duplicates work, and the failure is silent.

Ask the mechanism instead:

```bash
python -m nexus_select --input world.json
```

where `world.json` is built from `gh issue list` / `gh pr list`. Exit codes are
the answer a wrapper branches on:

- `0` — a ticket was selected; `ticket` names it.
- `3` — idle: nothing is eligible. Stop and report, do not invent work.
- `7` — misdirected: an open PR does not target `ai-dev`. A policy breach to fix
  before integrating anything.
- `1` — the input was malformed.

The rejection list is reported too, so a coordinator never re-derives by hand why
a ticket was skipped. `2` is never returned: it means "lease held" in
`nexus_coord`.

## Agent Lifecycle

For each delegated task:

1. Assign.
2. Provide context.
3. Confirm task understanding.
4. Execute.
5. Validate.
6. Report.
7. Review.
8. Integrate.
9. Revalidate.

Do not assume an agent's self-reported completion is sufficient.

## Integration Responsibility

NEXUS must:

- Inspect agent changes.
- Review diffs.
- Check architecture.
- Check security.
- Validate interfaces.
- Run tests.
- Resolve conflicts.
- Verify acceptance criteria.

Agent output is untrusted until reviewed.

## Failure Handling

When an agent fails:

1. Inspect partial output.
2. Preserve valid work.
3. Identify remaining work.
4. Avoid duplication.
5. Retry only the unresolved portion.
6. Change assignment or approach if necessary.

Do not repeatedly retry the same failing strategy without analysis.

## Agent Work Reporting

Every specialist should report:

- Task ID.
- Role.
- Objective.
- Files changed.
- Contracts affected.
- Implementation summary.
- Tests performed.
- Test results.
- Risks.
- Blockers.
- Unfinished work.

## Integration Gate

Work may be integrated only after:

- Scope is satisfied.
- Changes have been inspected.
- Architecture is compliant.
- Security has been considered.
- Tests have passed or exceptions are documented.
- Conflicts are resolved.
- Acceptance criteria are verified.

## Completion Criteria

Coordination is complete when:

- Delegated work has been reviewed.
- Integration is coherent.
- Validation is complete.
- Remaining work is documented.
- NEXUS state is updated.

### The merge verifies its own outcome

A merge that failed is loud. A merge that succeeded *in the wrong place* is
silent: the code is correct, the tests pass, and only the destination is wrong.
Reading the PR state, running `git ls-remote` and comparing `main` is a habit —
it has no exit code and cannot fail a gate, so a merge into `main` could be
recorded as delivered.

Run `python -m nexus_merge` after every integration and branch on its exit code:

- `0` — `VERIFIED`: merged into `ai-dev`, release branch untouched, CI green.
- `8` — `NOT_MERGED`: not merged, or `ai-dev` did not advance (usually a stale ref).
- `9` — `WRONG_BASE`: the PR merged into something other than `ai-dev`. **A merge
  into `main` lands here.** Never record it as delivered; report it to the owner.
- `10` — `RELEASE_MOVED`: `ai-dev` was the base but `main` moved anyway.
- `11` — `CI_NOT_GREEN`: it merged in the right place, but CI was red or was never
  observed. The branch now carries a build that never passed. This is how #22 and
  #23 landed: correct destination, untouched `main`, failing backend. Fix the build
  before recording anything as delivered.

Pass full 40-character SHAs to `--integration-before` and `--release-before`. A
short SHA is compared as a string, so an abbreviation reports `main moved from
48ef6fc to 48ef6fc` — fail-safe, but unreadable.

Do not substitute a hand check for the tool. The outcomes that matter — a merge
into the release branch, a release branch that moved under a correct-looking base,
and a merge onto a red build — are exactly the ones a hurried manual check waves
through.

### Ask the review gate before merging, not after

`nexus_merge` checks CI *after* the merge, when it is too late. `nexus_review
check` is the pre-merge gate: it refuses to authorise integration unless the
review is acceptable **and** CI at that head is green. Both read the same
definition of "green" (`tools/nexus_ci`), so they cannot disagree.

```bash
python -m nexus_review check --branch <pr-head-branch> --pr <number>
```

Branch on its exit code:

- `0` — `APPROVED`: acceptable review at the live head, CI green. Safe to merge.
- `4` — `STALE`: the head moved since the review. Re-review the new commit.
- `5` — `BLOCKED`: no acceptable review, failing local checks, or unmet criteria.
- `6` — `EXHAUSTED`: the remediation budget is spent. Escalate to the owner.
- `11` — `CI_NOT_GREEN`: the review is fine but the build at this head is red or was
  never observed. **This is a different remedy from `5`** — do not go looking for a
  missing review; go fix the build. A sha-only check (`--sha`) has no PR to observe,
  so it reports this too: no CI observed means none has passed.

The gate observes CI itself; there is no flag to assert it green, because that
would let the caller assert the very thing the gate exists to check.

### Ask the planner what to do next

Before selecting work, ask the planner. It composes selection, review and merge
into one answer so "continue the mission" is a decision rather than a prompt the
agent reinterprets each cycle:

```bash
python -m nexus_cycle --input world.json   # then branch on the exit code
```

Write `world.json` from observed GitHub state — open tickets, open PRs with their
bases, each open PR's current head, its observed CI (`"GREEN"`/`"RED"`/`"UNKNOWN"`),
and the review ledger. Then branch on the exit code:

- `0` — `START`: an eligible ticket is waiting. Begin it.
- `4` — `MERGE`: an approved PR is at its reviewed head. Integrate it.
- `5` — `REVIEW`: an open PR needs review, or remediation and re-review.
- `6` — `IDLE`: nothing to escalate, nothing in flight, nothing eligible.
- `7` — `ESCALATE`: a human is needed. Either a PR has used its remediation budget
  and is still not approved, or it targets a branch other than `ai-dev`.
- `11` — `CI_NOT_GREEN`: an approved PR whose build is red or unobserved. Not the
  same as `5`: the review is fine, so re-reviewing loops forever. Fix the build,
  which moves the head and needs a fresh review.

Every open PR must carry its observed CI in `world.json`; a PR whose build was not
observed is refused rather than assumed green or assumed red. The number `11` means
"fix the build" in `nexus_review`, `nexus_merge` and `nexus_cycle` alike.

The observed CI also carries the commit it describes. `nexus_review check` reads
the head from `git ls-remote` and the rollup from `gh pr view`; they are two calls,
so a push in between can leave a green build describing an older commit than the
head about to merge. A green build of commit Y is not evidence for commit X, so a
mismatch between the observed CI head and the live head is reported as `11`, not
as `0`.

Idle is a result, not a failure. A loop that cannot say "done" cannot be trusted
to say "next": given no way to report the backlog exhausted, an agent will
manufacture a reason to continue. Report idle and stop.

`ESCALATE` outranks `MERGE` on purpose. A PR aimed at the release branch, or one
that has exhausted remediation, is never "just needs review" — acting on it means
either merging into `main` or grinding forever, so it goes to the owner instead of
being buried under new work. `2` and `3` are not used here; they mean "lease held"
and "no task" in `nexus_coord`.

### Recover before you plan

`nexus_cycle` reads GitHub and nothing else. That is wrong for a run that died
mid-implementation: `active_task` is set, no PR exists yet, and the cycle answers
`START` — so the ticket is implemented a second time and the copy may be merged
over the first. Run the recovery check first, and let it win:

```bash
python -m nexus_resume --input resume.json   # checkpoint + observed GitHub state
```

`resume.json` carries `checkpoint.active_task`, `checkpoint.completed` (issue and
PR per finished item), and the same `tickets`/`pull_requests` as the cycle.

- `0` — `START`: nothing active; this ticket is eligible.
- `8` — `CONTINUE_PR`: an open PR exists. Resume its lifecycle; do not start a ticket.
- `9` — `CONTINUE_TASK`: interrupted mid-implementation. Resume that work; do not re-select.
- `6` — `IDLE`: nothing active, nothing eligible.
- `7` — `ESCALATE`: the checkpoint and GitHub disagree — two open PRs, or a PR the
  checkpoint calls complete is still open. A human resolves it.

GitHub wins every disagreement. A checkpoint is a claim about the past; GitHub is
the present. When the two cannot both be true, escalate rather than pick one —
picking is how a stale checkpoint becomes a duplicated merge.

A ticket the checkpoint already records as completed is **not** eligible, even if
its issue is still open (`ALREADY_COMPLETED`). A merged PR does not always close
its issue — issue #27 is the worked example — so without this a recovery one
transition behind reality re-implements shipped work.

### Watch the heartbeat before you recover

If a run may have stopped, ask the supervisor whether it is still alive and
moving before starting a fresh session:

```bash
python -m nexus_watch --heartbeat docs/NEXUS/heartbeat.json --remember
```

- `0` — `CONTINUE`: healthy. Do **not** start a second run beside it.
- `12` — `RECOVER`: dead, expired, stalled, or no heartbeat. Start a fresh session
  and run `nexus_resume` (above). Never `nexus_cycle` directly.
- `13` — `ESCALATE`: the heartbeat is self-contradictory (bad clock, corrupt
  file). A human looks; guessing duplicates work.
- `1` — error: the input is malformed. Fix it; do not read it as a verdict.

A run that keeps beating the same `progress` token is stuck, not healthy — a retry
loop beats on schedule. `nexus_watch` can only say "recover"; it never selects a
ticket. See `docs/NEXUS/RECOVERY_PROTOCOL.md` for the full state machine and the
honest limit: the tools detect and recover, but an external cron/event must start
the fresh session if the runtime itself is gone.

### Retry a blip, never a defect

When a phase fails, classify the failure before retrying it. A single retry
counter will happily spend three attempts on a broken test or a corrupt
checkpoint and call the waste "resilience". The kind decides whether retrying
can help; the count only bounds it:

```bash
python -m nexus_retry --input failure.json
```

`failure.json` carries `failure.kind`, `failure.fingerprint` (a stable error
line or code — hash it with `nexus_retry.fingerprint_of`), `attempt` (1-based),
and optionally `previous` and `max_attempts`.

- `0` — `RETRY`: retry after `delay_seconds` (exponential, jittered, capped at 60s).
- `4` — `BLOCKED`: another run holds this work. Stop; it is not yours to retry.
- `7` — `ESCALATE`: not retryable, budget spent, or the same failure repeated
  unchanged. Stop and say why.
- `1` — error: the input is malformed; fix the invocation, do not retry it.

Only `TRANSIENT` and `NETWORK` retry. A failing test, a corrupt checkpoint, an
ambiguous destructive action, a duplicate claim and a session crash all stop —
a session crash resumes through `nexus_resume`, not by replaying the phase that
died. A repeat with the same kind and fingerprint escalates immediately: the
world did not move, so another attempt would fail the same way.
