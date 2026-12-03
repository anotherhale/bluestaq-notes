# Bluestaq Autonomous Builder v1 — Final Report

Closes **AC11** of issue #11: *"Final report lists implementation, artifacts, proof
evidence, limitations, and owner-controlled ai-dev → main process."*

Written after the last acceptance criterion (AC9) landed, so it describes the
loop as it is, not as it was planned. Every claim below is tied to a file, a
command, or a merge that can be re-run.

---

## 1. What was built

An OH-native autonomous development loop with **no new runtime, no ORYNTH, no
distributed coordination**. It is five small tools plus one skill, each a pure
decision where possible and a thin CLI around it. The loop's judgement lives in
functions that take observed state and return a decision; the CLIs only parse
JSON and map a decision to an exit code.

| Tool | Question it answers | Why it is separate |
| --- | --- | --- |
| `nexus_select` | Which ticket is eligible? | Eligibility is computed from open tickets and open PRs, never remembered |
| `nexus_review` | Is a verdict current and acceptable? | A verdict is bound to a commit and goes stale the moment the head moves |
| `nexus_merge` | Did the merge land on `ai-dev` and leave `main` alone? | A merge that reports success but lands on the wrong branch is the failure this guards |
| `nexus_cycle` | What is the single next action? | One question per cycle, answered from GitHub alone |
| `nexus_resume` | Where does an interrupted run pick up? | `nexus_cycle` cannot see a run that died mid-implementation |
| `nexus_coord` | Who holds the lease / the claim? | Server-side compare-and-swap on git refs, so two agents cannot both win |
| `nexus_retry` | Is a failure worth retrying, and how long? | The *kind* decides, not a single counter: retrying a broken test three times is not resilience |
| `nexus_watch` | Is the run still making progress, or dead, or wedged? | The supervisor that starts recovery when the executor stops |

### The loop

```
recover ──▶ select ──▶ implement ──▶ review (THEMIS, SHA-bound)
   ▲                                        │
   │                                        ▼
   └──── integrate (nexus_merge) ◀── remediate (bounded at 3)
                    │
                    ▼
              checkpoint ──▶ next ticket
```

`nexus_resume` runs **before** `nexus_cycle`. Without it, a run that died
mid-implementation looks identical to a fresh start, and the ticket is built a
second time.

---

## 2. Artifacts

### Code

| Path | What it is |
| --- | --- |
| `tools/nexus_select/` | Ticket eligibility |
| `tools/nexus_review/` | SHA-bound verdicts, remediation bound |
| `tools/nexus_merge/` | Merge verification (4 outcomes) |
| `tools/nexus_cycle/` | The planner |
| `tools/nexus_resume/` | The recovery gate |
| `tools/nexus_coord/` | Lease + claim primitives over git refs |
| `tools/nexus_retry/` | Failure taxonomy, bounded retry with backoff and jitter |
| `tools/nexus_watch/` | Heartbeat supervisor: FRESH / STALLED / EXPIRED / DEAD / ABSENT / CORRUPT |
| `.agents/skills/athena-coordination/SKILL.md` | The operating instructions the loop follows (migrated from NEXUS to the Pantheon framework; see `PANTHEON.md`) |
| `.agents/skills/themis-independent-pr-review/SKILL.md` | The independent review procedure |
| `docs/NEXUS/branch-policy.json` | The branch contract, machine-readable |
| `tests/architecture/test_branch_policy.py` | Holds prose, skills and CI to that contract |

### State

`docs/NEXUS/`: `STATE.md`, `CHECKPOINT.json`, `EXECUTION_LOG.md`, `reviews.json`,
`BACKLOG.md`, `DECISIONS.md`, `ROADMAP.md`. No competing state files were added.

The `tools/nexus_*` CLIs and this `docs/NEXUS/` path are retained as compatibility
infrastructure after the agent framework moved to Pantheon (`.agents/skills/`,
`PANTHEON.md`). They are the mechanical enforcement of the contract above, not the
framework itself.

---

## 3. Acceptance criteria — evidence

Audited mechanically, not from memory. Each row is a file or command that can be
re-run.

| AC | Requirement | Evidence | Status |
| --- | --- | --- | --- |
| AC1 | `ai-dev` exists and is the documented integration target | `branch-policy.json` `integration_branch`; `git ls-remote --heads origin ai-dev` | PASS |
| AC2 | NEXUS skills forbid merging `main` | `branch-policy.json` + `tests/architecture/test_branch_policy.py` (holds NEXUS.md, AGENTS.md and `ci.yml` to it) | PASS |
| AC3 | Independent reviewer is discoverable and read-only | `.agents/skills/themis-independent-pr-review/SKILL.md` states read-only | PASS |
| AC4 | Selection avoids blocked/duplicate/in-progress; PRs target `ai-dev` | `tools/nexus_select/` (PR #19) | PASS |
| AC5 | Reviews are SHA-bound and go stale on any head change | `tools/nexus_review/` (PR #14) | PASS |
| AC6 | Remediation is bounded with escalation | `nexus_review` `MAX_REMEDIATION_CYCLES` (PR #16) | PASS |
| AC7 | Validation evidence is truthful, recorded and required | `nexus_review` consults it before approving (PR #17) | PASS |
| AC8 | Merge to `ai-dev` is verified | `nexus_merge`, 4 outcomes incl. `VERIFIED` (PR #20) | PASS |
| AC9 | Recovery without duplicate or unsafe actions | `tools/nexus_resume/` (PR #22) — see §4 | PASS |
| AC10 | End-to-end proof of continuation and idle | `tools/nexus_cycle/` (PR #21) — see §4 | PASS |
| AC11 | This report | This file | PASS |

---

## 4. Proof evidence

### Nine PRs, every one reviewed at an exact SHA, merged into `ai-dev`

| PR | Slice | Landing commit | Method |
| --- | --- | --- | --- |
| #13 | Establish `ai-dev` as the integration branch | `551e62a` | squash |
| #14 | SHA-bound review verdicts | `a440909` | squash |
| #15 | Remediate THEMIS findings on NEX-108 | `d2805ef` | squash |
| #16 | Bound the remediation loop | `8597977` | squash |
| #17 | Require validation evidence | `36ab1a2` | squash |
| #19 | Compute ticket eligibility | `492b1f1` | merge commit |
| #20 | Verify merges land on `ai-dev` | `520383f` | merge commit |
| #21 | Planner can reach idle | `32d6afb` | merge commit |
| #22 | Recovery resumes instead of restarting | `d544c9d` | merge commit |

The split is not cosmetic. #13–#17 were **squash**-merged, #19–#22 **merge**-committed.
A squash is what stranded work in this repository before (NEX-106): commits pushed
to a branch *after* the squash point never land. The merge-commit method used from
#19 on does not have that failure mode. `git rev-list --count origin/main..origin/ai-dev`
reports **23** — the number of commits, not the number of PRs; 4 of them are merge
commits and the rest are their contents.

`main` was never touched by any of them. `main` head at the time of writing:
`48ef6fce` — unchanged since before NEX-107.

### Proof of the "continue, do not restart" property (AC9)

The decision, dogfooded against the **shipped** checkpoint:

```
$ python -m nexus_resume --input /tmp/real_resume.json
{"action": "CONTINUE_PR", "pr": 10, "reason": "PR #10 is open; resume its lifecycle rather than starting new work", "ticket": null}
exit=8
```

`CONTINUE_TASK` (exit 9) is the outcome `nexus_cycle` cannot produce: the
checkpoint names active work, no PR exists, so the run resumes rather than
re-selecting the ticket.

### Mutation batteries

Every guard was proved load-bearing by mutation. Two batteries:

- **Cycle (C1–C18):** 16 red, 1 documented equivalent (unreachable branch).
- **Resume (R1–R15):** 15 red, 0 survivors.

The resume battery found two real holes before merge:

1. **R10** — a non-string `active_task` (`123`) was coerced to `None`, which means
   "nothing active" — the restart hazard in its purest form. Fixed with a test.
2. **R6** — reported `SKIP`, not green, because a reformat moved the anchor. The
   battery reports SKIP for exactly this; the anchor was updated and re-verified
   red. The guard was never broken.

A third defect was found by dogfooding: `python -m nexus_resume` failed with
*"No module named nexus_resume.\_\_main\_\_"*. Fixed, with a subprocess test that
runs the documented command.

### A CRITICAL defect the tests could not see

The most useful finding of the mission came from **independent review, not from
the test suite**. `nexus_resume` accepted only object-shaped completions, but the
real `CHECKPOINT.json` mixes six prose strings with three objects. The tool could
not read the checkpoint it exists to read. The original dogfood used a synthetic
file and passed. THEMIS parsed the shipped file and it failed.

Fixed at `8051da7`; `TestTheRealCheckpoint` now runs the CLI against the shipped
file, and mutation R15 proves that test bites. **Lesson: dogfooding against a
hand-written input proves the logic, not the integration.**

---

## 5. Validation

Run bare, exactly as CI does (`.github/workflows/ci.yml`), on the merged tree:

| Gate | Result |
| --- | --- |
| `.venv/bin/ruff format --check` | clean (whole repo) |
| `.venv/bin/ruff check` | `All checks passed!` |
| `.venv/bin/mypy` | `Success: no issues found in 160 source files` |
| `.venv/bin/python -m pytest` | `2371 passed, 4 skipped` |

Baseline at mission start was `1960 passed / 4 skipped`; the tree now runs
`2371`. **Every gate was run, and only what was run is reported.** The exact
file count `ruff format` prints is deliberately not quoted here — adding a file
changes it, and a number that drifts is a number that misleads.

---

## 6. Limitations — stated, not hidden

1. **`nexus_cycle` and `nexus_resume` are separate commands.** The skill tells the
   loop to run recovery first. A single entry point that runs both in order would
   remove the chance of running only the second. Not done: it is a distinct slice
   and nothing today runs the loop without following the skill.

2. **Prose completions in `CHECKPOINT.json` cannot contradict GitHub.** They carry
   no PR number, so they are skipped by the conflict check. Pattern-matching the
   prose for a number would be a guess dressed as a fact. The consequence: an
   early-run completion that disagrees with GitHub will not be caught.

3. **`ESCALATE` on two open PRs assumes one driver per cycle.** The claim registry
   (`nexus_coord`) can tell whether two PRs have distinct holders; the resume gate
   does not consult it yet. Under the current single-driver loop this is correct;
   under parallel agents it would over-escalate. This is the same LOW finding
   recorded against PR #21.

4. **The proof is two cycles, not a long run.** Issue #11 asks for "at least two
   cycles if backlog permits". Nine PRs landed, but they were driven within a
   handful of sessions, not by an unattended multi-hour run. Continuity across a
   genuine process restart is proven by `nexus_resume`'s tests, not by having
   survived one in production.

5. **CI on `ai-dev` is advisory.** By design (Solo Developer / Active Development
   profile): no required status checks, no required approvals. CI is evidence, not
   a gate. A red CI would not block a merge mechanically; it is caught by THEMIS
   re-running the gates, which is a human-agent check, not an enforced one.

---

## 7. Owner-controlled `ai-dev` → `main`

**NEXUS never merges to `main`.** This is enforced three ways:

1. `docs/NEXUS/branch-policy.json` declares `agent_must_never_merge_to: main`.
2. `tests/architecture/test_branch_policy.py` holds `NEXUS.md`, `AGENTS.md` and the
   CI workflow to that JSON — the prose cannot drift from the contract.
3. `nexus_merge` reports `RELEASE_MOVED` if `main` changes across a merge, so a
   merge that touched the release branch is detected even if it "succeeded".

The promotion process, owned entirely by the human:

```bash
# Owner only. Not an agent action.
git checkout main
git merge --no-ff ai-dev
git push origin main
```

At the time of writing `ai-dev` is **23 commits ahead of `main`** (9 merged PRs) and
`main` is unchanged at `48ef6fce`. The owner decides when to promote.

---

## 8. Next

Issue #11's eleven acceptance criteria are met. What remains is product work, not
loop infrastructure:

- **The LOW findings in §6.1 and §6.3** — a combined entry point, and having
  `nexus_resume` consult the claim registry.
- **The open product backlog** — the loop is ready to drive it; each cycle begins
  with `nexus_resume`, then `nexus_cycle`, and the answer decides the action.

The loop is complete enough to be trusted with the backlog, and honest enough to
say where it is not.
