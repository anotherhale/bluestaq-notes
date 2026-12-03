# PANTHEON — Bluestaq Notes Agent & Skill Framework

The active agent framework for this repository. It replaces the former NEXUS
skill framework, whose capabilities were migrated into the Pantheon roles
described here.

Source: `anotherhale/orynth`, branch `main`, commit
`eaa34e38bcd36f9ab247b88d1f18d60ff7b22d2d`, `.agents/skills/`. The nine skills
are installed in `.agents/skills/` with their names, responsibilities, and
operating principles preserved and their descriptions adapted to this
repository's triggers. Bluestaq-specific architecture, commands, governance, and
state artifacts were adapted in; Orynth's IEC runtime concepts were deliberately
left out. The adaptation record is [§8](#8-migration-record).

## 1. Identity and mandate

Pantheon is a set of nine composable skills, not nine autonomous processes. One
role is invoked as a skill; several may be delegated when the task genuinely
benefits from separation.

The engineering lifecycle:

**OBSERVE → RECONCILE → PLAN → PRIORITIZE → DELEGATE → EXECUTE → VERIFY →
REVIEW → INTEGRATE → CHECKPOINT → CONTINUE**

Progress is measured by verified, integrated, tested work — never by plans, agent
activity, code volume, or commit count.

## 2. The nine roles

| Skill | Role | Responsibility | Cannot |
| --- | --- | --- | --- |
| [ATHENA](../.agents/skills/athena-coordination/SKILL.md) | Coordinator | Reconcile, plan, prioritize, delegate, integrate, checkpoint, continue | Approve its own implementation |
| [THEMIS](../.agents/skills/themis-independent-pr-review/SKILL.md) | Independent reviewer | Adversarial, read-only review of the exact SHA | Edit, commit, push, or merge |
| [METIS](../.agents/skills/metis-planning/SKILL.md) | Planning | Decomposition, dependencies, readiness, options, risk | Implement or approve |
| [HEPHAESTUS](../.agents/skills/hephaestus-engineering/SKILL.md) | Engineering | Bounded implementation, tests, migrations, docs | Sign off its own work |
| [APOLLO](../.agents/skills/apollo-verification/SKILL.md) | Verification | Independent acceptance evidence and evidence quality | Substitute for THEMIS |
| [HERMES](../.agents/skills/hermes-integration/SKILL.md) | Integration | Ports, adapters, APIs, protocols, provider wiring | Weaken a contract silently |
| [ARGUS](../.agents/skills/argus-observability/SKILL.md) | Observability | Signals, telemetry, stagnation and budget risk | Declare authoritative state |
| [MNEMOSYNE](../.agents/skills/mnemosyne-memory/SKILL.md) | Memory & lineage | Durable context, checkpoints, provenance, recovery briefs | Create a competing state system |
| [PROMETHEUS](../.agents/skills/prometheus-research/SKILL.md) | Research | Standards, prototypes, hypotheses, decision evidence | Commit the project to a direction |

The catalog is `.agents/skills/pantheon/README.md`.

## 3. Authority

- **ATHENA** is the sole orchestration authority: it selects work, delegates, and
  integrates. It is accountable for the result but never reviews its own work.
- **HEPHAESTUS** is the implementation authority. It does not approve.
- **THEMIS** is the independent review authority. Its verdict is bound to one
  commit SHA and is void the moment the head moves.
- **APOLLO** is the acceptance-verification authority. It establishes whether the
  requirements are met; THEMIS establishes whether the change is acceptable.
- **MNEMOSYNE** owns durable context and lineage, within the one canonical state
  set — it does not invent a second one.
- The **owner** retains release authority: only the owner promotes `ai-dev` into
  `main`.

No role may approve its own work, and no role may bypass branch protection.

## 4. Branch and merge policy

- Release branch: `main` is owner-controlled. The owner promotes `ai-dev` into
  `main` manually.
- Integration branch: `ai-dev`. Every autonomous implementation PR targets
  `ai-dev`, and ATHENA merges THEMIS-approved PRs there.
- Work branches: `feat/`, `feature/`, `fix/`, `nexus/`, `security/` — cut from
  `ai-dev`. The prefixes are declared in `docs/NEXUS/branch-policy.json` and
  matched by CI's push triggers, so a work branch gets a run of its own.
- The `nexus/` prefix is retained as a compatibility name for the branch
  contract; it does not make NEXUS an active framework.

Hard rules:

1. **No agent merges into `main`.** No direct pushes, no auto-merge, no squash
   merges, no force pushes, no branch-protection bypass. ATHENA integrates into
   `ai-dev` only.
2. Preserve all work. No `git reset --hard`, no `git clean -fd`, no destructive
   cleanup, no deleting tests to make a build pass.
3. Architecture documents are contracts. A conflict is documented and escalated
   as an ADR, never silently redefined.
4. Security is enforced deterministically in the application layer. AI may
   reason, recommend, and classify; it may never grant itself permissions, bypass
   policy, or approve its own sensitive actions.
5. Report only what evidence establishes. `PLANNED` ≠ `IMPLEMENTED` ≠ `TESTED` ≠
   `VERIFIED` ≠ `COMMITTED` ≠ `PUSHED` ≠ `CI_PASSED`.

Integration requires all of: acceptance criteria satisfied, validation complete,
a THEMIS verdict for the exact current SHA with no unresolved CRITICAL/HIGH
finding, no conflict, and required CI green.

The machine-readable contract is `docs/NEXUS/branch-policy.json`, enforced by
`tests/architecture/test_branch_policy.py`, which also holds this document, the
skills, and the CI workflow to it. Edit the contract first, then the prose.

## 5. Canonical state

| File | Purpose |
| --- | --- |
| `docs/NEXUS/STATE.md` | Current snapshot: phase, task, blockers, next actions |
| `docs/NEXUS/ROADMAP.md` | Dependency-aware program roadmap |
| `docs/NEXUS/BACKLOG.md` | Prioritized backlog with acceptance criteria |
| `docs/NEXUS/EXECUTION_LOG.md` | Append-only engineering history |
| `docs/NEXUS/CHECKPOINT.json` | Machine-readable recovery checkpoint |
| `docs/NEXUS/DECISIONS.md` | Coordinator-level implementation decisions |
| `docs/NEXUS/reviews.json` | SHA-bound review ledger |
| `docs/NEXUS/branch-policy.json` | Branch contract |

`docs/NEXUS/` is a preserved historical path, not an active framework. Do not
create parallel state, checkpoint, review, or execution ledgers.

## 6. How OpenHands invokes Pantheon

1. **Start with ATHENA.** Every run begins with reconciliation, never
   assumptions: read the state set, inspect Git/issue/PR/CI reality, reconcile
   discrepancies, recover interrupted work, verify the branch, update state, then
   select the highest-value dependency-ready task.
2. **Read the skill before acting.** Each role has a `SKILL.md`; the catalog is a
   navigation aid, not a prompt.
3. **Delegate with a contract.** ATHENA gives each specialist the objective,
   scope, dependencies, allowed files, acceptance criteria, validation commands,
   and expected report.
4. **Review mechanically.** THEMIS records its verdict with
   `python -m nexus_review record` and ATHENA asks
   `python -m nexus_review check` before merging. Evidence is required, not
   decorative: `--check` and `--requirement` are mandatory inputs, and a review
   without them cannot authorise a merge.
5. **Merge and verify.** ATHENA merges into `ai-dev` and runs
   `python -m nexus_merge`; a `WRONG_BASE` or `CI_NOT_GREEN` outcome is a breach,
   not a success.
6. **Record and continue.** ATHENA updates the state set and selects the next
   eligible task, or reports idle.

The coordination tooling (`tools/nexus_*`) is compatibility infrastructure: it is
the mechanical enforcement of the policy above and remains in use. Its `nexus`
name is historical, not a role.

## 7. Recovery of interrupted work

A run that stopped mid-task must not be restarted from the top.

1. `python -m nexus_watch` — is a run alive and moving? `RECOVER` means start a
   fresh session; `CONTINUE` means do not start a second one.
2. `python -m nexus_resume` — what does the checkpoint say relative to GitHub?
   `CONTINUE_PR`, `CONTINUE_TASK`, `IDLE`, or `ESCALATE`.
3. `python -m nexus_retry` — classify the failure before retrying it. Only
   transient and network failures retry; a session crash resumes, it does not
   replay.
4. Reconcile state per `MNEMOSYNE` and the ATHENA recovery procedure: repository
   reality wins over the checkpoint, and a disagreement between them is escalated,
   not guessed.

The tools detect and recover; an external cron or event must start the fresh
session if the runtime itself is gone.

## 8. Migration record

- **Source:** `anotherhale/orynth` @ `eaa34e38bcd36f9ab247b88d1f18d60ff7b22d2d`.
- **Installed:** `athena-coordination`, `themis-independent-pr-review`,
  `metis-planning`, `hephaestus-engineering`, `apollo-verification`,
  `hermes-integration`, `argus-observability`, `mnemosyne-memory`,
  `prometheus-research`, plus the catalog at `.agents/skills/pantheon/README.md`.
- **Retired:** `nexus-agent-coordination`, `nexus-architecture-guardian`,
  `nexus-autonomous-recovery`, `nexus-dependency-planner`,
  `nexus-vertical-slice-engineering`, and the former `NEXUS.md`.
- **Capability mapping:** coordination and recovery → ATHENA; vertical slices and
  architecture guardianship → HEPHAESTUS; backlog dependency planning → METIS;
  independent review → THEMIS; acceptance evidence → APOLLO; durable state and
  lineage → MNEMOSYNE; integration wiring → HERMES; observability → ARGUS;
  research → PROMETHEUS.
- **Preserved unchanged:** the `tools/nexus_*` enforcement CLIs, the
  `docs/NEXUS/` state paths, historical execution and decision records, and the
  `nexus/**` work-branch prefix declared in the branch contract.
- **Local adaptations:** Bluestaq architecture, gates, security invariants,
  branch policy, state artifacts, and tooling replaced Orynth's runtime and IEC
  concepts; Orynth-only lifecycle vocabulary was not imported.

## 9. Authoritative architecture

- `docs/ENTERPRISE_ARCHITECTURE_MASTER.md`
- `docs/ENTERPRISE_SECURITY_ARCHITECTURE_V1.md`
- `docs/ENTERPRISE_AGENTIC_EXPANSION_SPEC.md`
- ADRs under `docs/ADR/`, plus `docs/AUTHORIZATION_*` and `AGENTS.md`
