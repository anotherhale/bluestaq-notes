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

`tools/nexus_reconcile/mutation_check.py` breaks the guard in 19 specific ways —
accepting a proven loss, tolerating a missing base, trusting a corrupt ledger,
reporting intermediate commits as losses, and so on — and requires the test suite
to fail for each. All 19 must be killed. A guard that passes its own tests while
being broken is the defect this file exists to prevent:

```bash
.venv/bin/python tools/nexus_reconcile/mutation_check.py
```
