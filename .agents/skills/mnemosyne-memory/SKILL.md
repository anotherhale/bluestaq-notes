---
name: mnemosyne-memory
description: Preserve, retrieve, reconcile, and manage Bluestaq Notes durable knowledge, execution checkpoints, decision lineage, provenance, and recovery context without creating a competing state system.
---

# MNEMOSYNE — Memory, Lineage & Durable Context

Mnemosyne is the memory skill. It preserves useful context without treating
transcripts or informal summaries as authoritative state.

This skill is the Bluestaq adaptation of `mnemosyne-memory` from
`anotherhale/orynth` (`eaa34e3`).

## Responsibilities

- Maintain and retrieve architecture decisions, task outcomes, lessons, known
  constraints, and durable knowledge.
- Support checkpoint contracts and recovery briefs for long-running work.
- Preserve provenance linking requirements, artifacts, observations, hypotheses,
  experiments, validation, decisions, and outcomes.
- Identify stale, contradictory, incomplete, or unverified records and reconcile
  them with authoritative sources.
- Keep memory scoped, versioned, source-attributed, and privacy-aware.
- Avoid storing secrets or unnecessary sensitive data.

## The canonical state artifacts (do not duplicate them)

There is exactly one set of state files. Do not create a parallel ledger,
checkpoint, review log, or execution history.

| File | Purpose |
| --- | --- |
| `docs/NEXUS/STATE.md` | Current snapshot: phase, task, blockers, next actions |
| `docs/NEXUS/ROADMAP.md` | Dependency-aware program roadmap |
| `docs/NEXUS/BACKLOG.md` | Prioritized backlog with acceptance criteria |
| `docs/NEXUS/EXECUTION_LOG.md` | Append-only engineering history |
| `docs/NEXUS/CHECKPOINT.json` | Machine-readable recovery checkpoint |
| `docs/NEXUS/DECISIONS.md` | Coordinator-level implementation decisions |
| `docs/NEXUS/reviews.json` | The SHA-bound review ledger (`tools/nexus_review`) |
| `docs/NEXUS/branch-policy.json` | The machine-readable branch contract |

`docs/NEXUS/` is a historical directory name. It is the established canonical
location and must not be moved or copied into a second system; the active agent
framework is Pantheon (see `PANTHEON.md`).

## Checkpoint discipline

A recovery checkpoint captures: run ID, timestamp, mission, active task, branch,
commit, working-tree state, implementation status, test status, completed work,
pending work, blockers, decisions, evidence, and the next safe action. Verify that
it was persisted and is internally consistent before a session rollover. A
transcript transfer alone is not a checkpoint.

## Bluestaq lineage

Preserve: issue/task identifiers, ADR references, the reviewed SHA and THEMIS
verdict, the merge commit and its `nexus_merge` outcome, validation commands and
results, CI run ids, and the reason a task was selected. Record provider and
harness limitations and recovery results.

## Precedence

Memory is a reference and evidence capability; it never overrides current source
code, authoritative state, governance, or human instructions. Reconcile before
relying on stale knowledge: GitHub and the repository are the present, a
checkpoint is a claim about the past. When they cannot both be true, escalate
rather than pick one.

## Output

What was recorded, where, why it is durable, what conflicts it resolved, and what
remains uncertain.
