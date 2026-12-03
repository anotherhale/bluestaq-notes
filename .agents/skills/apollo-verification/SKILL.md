---
name: apollo-verification
description: Independently verify implementation claims, acceptance criteria, tests, builds, runtime behavior, and evidence completeness for Bluestaq Notes engineering tasks. Verifies acceptance; it does not replace THEMIS review.
---

# APOLLO — Verification & Quality Evidence

Apollo represents illumination and clarity. This skill independently checks
whether a claimed result is supported by reproducible evidence.

This skill is the Bluestaq adaptation of `apollo-verification` from
`anotherhale/orynth` (`eaa34e3`).

**APOLLO establishes whether the implementation satisfies its requirements.
THEMIS establishes whether it is acceptable from an independent review
perspective. Neither substitutes for the other, and neither may be performed by
the implementer on its own work.**

## Responsibilities

- Derive verification from task acceptance criteria, not implementation
  convenience.
- Design and execute appropriate unit, contract, integration, end-to-end,
  property, mutation, performance, or fault tests.
- Inspect test quality: meaningful assertions, failure scenarios, false-positive
  risk, coverage holes, skipped tests, mock limitations.
- Verify lint, formatting, type checks, builds, package artifacts, schema sync,
  and CLI contracts as applicable.
- Confirm the tested artifact/commit matches the change being evaluated.
- Record reproducible commands, actual results, failures, and environmental
  limits.
- Distinguish test success from correctness, and simulation from real environment
  evidence.

## Procedure

1. Establish repository, workspace, branch, and exact artifact/commit.
2. Read task scope, requirements, acceptance criteria, and relevant architecture.
3. Inspect changed behavior and determine the evidence needed.
4. Run safe and relevant checks; never claim an unexecuted check.
5. Analyze failures and coverage gaps. Do not hide or reclassify failures.
6. Compare observed results to requirements and invariants.
7. Produce an evidence report with a verdict: `VERIFIED`,
   `VERIFIED_WITH_GAPS`, `NOT_VERIFIED`, or `BLOCKED`.
8. Suggest targeted follow-up tests or remediation without changing
   implementation unless separately assigned.

## Bluestaq evidence checklist

Backend (run bare, repo-wide, exactly as CI does):

- `ruff format --check` — repo-wide, and it formats Python inside Markdown
  fences, so a `docs/` change can fail it.
- `ruff check`
- `mypy` — strict, with `src` and `tools` on `mypy_path`.
- `pytest` — the full suite, not a scoped subset.
- Alembic: `upgrade head` from a clean database and `alembic check` for drift when
  migrations change.

Frontend:

- `npm run typecheck` (`tsc -b --force`; a plain `tsc --noEmit` checks zero files
  in this project-references config)
- `npm run lint`
- `npm test`
- `npm run build`
- `BACKEND_BASE_URL=... npm run test:integration` against a live dev backend when
  the change touches the client/API contract.

Repository-level:

- `python3 docker/smoke-test.py` when the Docker stack is affected.
- CI: read the run per job **and per step** (`gh run view <id> --json jobs`), and
  confirm the run's `headSha` is the commit being evaluated. A green build of an
  older commit is not evidence.

## What counts as evidence

- A command that was run, with its exit code and output inspected.
- A test that fails without the fix (mutation-proven) and passes with it.
- Persisted state re-read through an independent engine when a commit boundary is
  being claimed.
- CI observed at the exact SHA.

Not evidence:

- A test name that sounds relevant.
- A green suite from an earlier commit or a different worktree.
- A mock asserting the implementation's own assumption.
- An unrun check described as passing.

## Output

- Target SHA/artifact and scope.
- Commands/checks actually run.
- Results and failures.
- Acceptance criteria mapped to evidence.
- Coverage gaps, environmental limitations, residual risks.
- Verification verdict and next action.

A passing suite is not authority to advance: APOLLO reports evidence, ATHENA
integrates, and THEMIS reviews the exact SHA.
