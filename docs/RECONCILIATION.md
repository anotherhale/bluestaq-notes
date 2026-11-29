# Delivery Reconciliation (R41)

Every other gate in this repository tests *a branch*. None of them tested
*whether the branch's work reached `main`.* That gap is R41, and it is not
hypothetical: PR #5 was squash-merged at `14b2a67`, four security commits were
pushed to its branch afterwards, and every gate stayed green while that work sat
stranded on a dead branch. The reconciliation guard judges the delivery instead
of the branch.

## The question it answers

For one merged PR, given the shas recorded at merge time:

1. Which paths did the PR change (`base..head`)?
2. For each one, does `main` now contain that change?

A path is **delivered** if `main` has the post-merge content for it. It is
**missing** — the finding that matters — if `main` does not. Anything the guard
cannot prove either way is **unproven**, and unproven is never reported as
delivered.

## Verdicts

| State | Meaning | Gate |
| --- | --- | --- |
| `RECONCILED` | every changed path is provably on `main` | passes |
| `UNRECONCILED` | at least one path is provably absent | fails |
| `INDETERMINATE` | delivery of at least one path cannot be proven | **fails** |

`INDETERMINATE` fails on purpose. A guard whose unknown state passes is a guard
that reports success when it has learned nothing. The three are distinct on the
process exit code as well (`0` / `1` / `2`), so a caller that only sees a status
can still tell a proven loss from an unproven one.

## Why a path can be unprovable

Blob comparison against the current `main` is evidence, not proof, because
`main` moves after a merge:

- a later commit rewrote the file wholesale (documentation is the usual case);
- a conflict was resolved by hand, so the merged content matches neither side;
- the change landed and was then deliberately reverted.

The guard tries to tell these apart. It has an "ever appeared on main" history
check, which resolves the common case of a change that landed and was later
modified. What survives that is genuinely unprovable from git alone.

## Reviewed acceptances

Some historic findings cannot be resolved by git at all. Rather than leave the
gate red forever — which trains people to ignore it — those findings are covered
by a reviewed exemption in `docs/NEXUS/reconciliation-accepted.json`.

The rules are enforced by the loader (`tools/nexus_reconcile/acceptance.py`), not
by convention:

- **One record, one exemption.** An acceptance names a `record_id`, which covers
  exactly one verdict at one set of shas. A later verdict for the same PR is a
  different id and is *not* covered. There is no "accept this PR" or "accept this
  path" scope to widen.
- **A proven loss can never be accepted.** `UNRECONCILED` means a path is
  missing. Absence is proof, not doubt. The loader refuses it.
- **A passing record cannot be accepted.** Accepting it hides nothing, and the
  entry is stale.
- **Provenance is mandatory.** A blank `reason` is an unexplained mute; a blank
  `accepted_by` is nobody's decision. Both are refused.
- **A corrupt register is not an empty one.** Unparseable JSON raises rather than
  reading as "no exemptions".
- **Stale acceptances are refused.** At gate time an acceptance must name a
  verdict that actually exists in the ledger; a mismatch fails the gate instead
  of being quietly ignored.

An acceptance is also reported on every run, with its reason and author. An
exemption nobody sees is indistinguishable from a bug.

### Adding one

Only after confirming the finding is genuinely unprovable — not merely
inconvenient:

```bash
# 1. See the open finding and its record id.
PYTHONPATH=tools .venv/bin/python -m nexus_reconcile.cli status

# 2. Confirm what the finding is about before excusing it.
#    Check the path exists on main, that it is not product code, and that
#    later commits explain the difference.

# 3. Add the entry with a real reason and a real author, then prove the gate.
PYTHONPATH=tools .venv/bin/python -m nexus_reconcile.cli status --fail-on-unresolved
```

Re-run without the acceptance file to confirm the gate still fails — an
exemption that does not change the outcome means the finding was never open.

## Workflows

- `.github/workflows/r41-reconcile-merge.yml` runs on `pull_request: closed` and
  reconciles the PR that just merged.
- `.github/workflows/r41-reconcile-audit.yml` runs daily and on demand. A merge
  event is a moment; the incident is only visible later, so the audit re-derives
  verdicts from `main` and the ledger.

Both are `contents: read` with no secrets and no `${{ }}` interpolation of
event-derived values into `run:` blocks. They upload evidence as an artifact and
never push: the tracked ledger is updated by a reviewed commit.

### Concurrency: serialise, never cancel

Each workflow declares a `concurrency` group with `cancel-in-progress: false`.
The merge workflow is keyed per PR, so a retried reconciliation waits for the
running one rather than racing it.

The choice matters. `cancel-in-progress: true` also gives single-writer
behaviour, but it does so by **killing the attempt that is holding the
evidence** — the run that read the branch and was part-way through writing the
ledger and uploading the artifact. A guard whose own execution can be cancelled
is a guard that can lose the finding it just made, with no error to notice.
Waiting costs a minute; cancelling costs the record. `tests/reconciliation/test_workflow_invariants.py`
pins this, along with the read-only permissions, the `always()` artifact upload,
the absence of `${{ }}` in `run:` blocks, and the base-ref checkout.

## Durability of the evidence

Two layers, deliberately separated by privilege:

| Layer | Written by | Survives | Rewritable |
| --- | --- | --- | --- |
| Run artifact (`r41-reconciliation-<pr>`) | the workflow, `contents: read` | 90 days | no |
| `docs/NEXUS/reconciliation-ledger.jsonl` | a reviewed commit | forever | only by review |

The artifact is the immediate, tamper-resistant copy: CI cannot rewrite it, and
it is uploaded even when the run fails, so a crash still leaves a trace. The
tracked ledger is the durable one, and it is updated by a human-reviewed commit
rather than by CI — a workflow able to push could also rewrite the evidence it
exists to attest.

The gap this leaves is real and intentional: between a merge and the commit that
records it, the tracked ledger lags the artifact. The audit workflow closes the
gap in the other direction — it re-derives verdicts from `main` and the ledger on
a schedule, so a finding is not lost because the follow-up commit was forgotten.
The artifact is the tie-breaker when the two disagree, because it was written at
the moment the evidence was read.

## Evidence provenance

A verdict can be correct while the *claim about its evidence* is false. The guard
therefore records where the source-commit list came from:

- `captured` — written by the merge event, so it describes the branch as it was
  at merge time. This is what the workflow now does: it runs `git rev-list` at
  merge time and stores the list in the payload.
- `derived` — rebuilt from a clone later, for a hand-run audit or an old PR.
  It describes the branch as it is *now*, which is weaker: the branch may have
  been force-pushed or rebased since.
- empty — the origin cannot be established. The summary says "origin not
  recorded" rather than assuming either. This covers an older record that
  predates the field, **and a list passed by hand on `--source-commit`**: the
  CLI cannot tell a human assertion from an event capture, so it does not
  promote the assertion to `captured`.

The verdict is unaffected. Only the honesty of the provenance line changes, and
the summary never describes a derived list as merge-time evidence.

## Operator commands

```bash
# Reconcile one PR at merge time (never applies acceptances: a fresh verdict
# must fail on its own merits).
PYTHONPATH=tools .venv/bin/python -m nexus_reconcile.cli merge \
  --repo-dir . --repo anotherhale/bluestaq-notes --pr 5 \
  --base-sha <base> --head-sha <head> --merge-sha <merge>

# Re-audit a set of merged PRs from a payload, then apply the ledger gate.
PYTHONPATH=tools .venv/bin/python -m nexus_reconcile.cli audit \
  --repo-dir . --payload r41-audit-input.json

# The gate CI runs.
PYTHONPATH=tools .venv/bin/python -m nexus_reconcile.cli status --fail-on-unresolved
```

## Evidence and reproducibility

`docs/NEXUS/reconciliation-ledger.jsonl` is append-only and idempotent: a verdict
that matches the latest record for that PR is not re-appended, so re-running the
audit does not grow the file. Records are stored compact; delivery is a pure
function of the recorded shas, so a verdict can be re-derived on demand with
`--full` rather than stored pre-expanded.

## Proving the guard still guards

`tools/nexus_reconcile/mutation_check.py` breaks the guard in 27 specific ways —
accepting a proven loss, tolerating a missing base, trusting a corrupt ledger,
reporting intermediate commits as losses, treating a local branch as remote
evidence, claiming a derived commit list as merge-time evidence, and so on — and
requires the test suite to fail for each. All 27 must be killed. A guard that
passes its own tests while being broken is the defect this file exists to
prevent:

```bash
.venv/bin/python tools/nexus_reconcile/mutation_check.py
```

## Recommended branch protection

The guard is only as good as the gate that consults it. Recommended settings for
`main` (owner action; this repository does not configure protection from code):

1. **Require the `R41 Merge Reconciliation` check to pass.** It fails the build
   on `UNRECONCILED` and on `INDETERMINATE`, so a stranded merge cannot land
   behind a green build.
2. **Require the `status --fail-on-unresolved` gate**, which is what reads the
   tracked ledger and the reviewed acceptances.
3. **Do not enable "Require branches to be up to date before merging" together
   with auto-merge without re-checking the reconciliation job.** The guard reads
   `main` at run time; a force-update invalidates a run that already completed.
4. **Keep `pull_request` (not `pull_request_target`) as the trigger.** Switching
   would run repository code with write context.
5. **Do not require an approval from the PR author's own account** — GitHub
   refuses self-approval, so a one-collaborator repository would deadlock.

Item 3 is the one that bites: it is a correctness property of *when* the guard
runs, not of the guard itself, and no test in this repository can observe it.
