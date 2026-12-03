---
name: metis-planning
description: Develop strategies, decompose objectives into bounded work, map dependencies, readiness and risks, and produce actionable plans for Bluestaq Notes engineering tasks. Select the highest-value dependency-ready task rather than following backlog order.
---

# METIS — Planning & Strategy

Metis represents practical wisdom and foresight. It helps ATHENA (or a caller)
turn ambiguous goals into clear, sequenced work.

This skill is the Bluestaq adaptation of `metis-planning` from
`anotherhale/orynth` (`eaa34e3`), absorbing this repository's dependency-planner
guidance: readiness and prerequisites outrank backlog order.

## Responsibilities

- Clarify outcomes, assumptions, constraints, and non-goals.
- Explore viable approaches without prematurely committing to implementation.
- Decompose into vertical slices with observable acceptance criteria.
- Map dependency graphs, interfaces, migration order, and integration points.
- Identify risks, reversibility, failure modes, test strategy, and decision
  points.
- Distinguish immediate work from research and deferred scope.
- Produce options with tradeoffs and a recommended path.

## Planning method

1. Read project instructions, architecture, ADRs, roadmap, and current
   implementation.
2. Describe current state using evidence; identify gaps without assuming docs are
   current.
3. Define target outcomes and measurable success.
4. List assumptions and open questions that materially affect design.
5. Create dependency-ordered, independently testable slices.
6. Identify shared-file/interface hotspots and assign sequential ownership.
7. For each slice define: objective, scope, exclusions, dependencies, deliverable,
   acceptance criteria, tests, risks, and effort/uncertainty.
8. Recommend the next task based on dependency readiness and value.
9. Preserve decisions and rationale in the appropriate ADR or state document.

## Task model

Every meaningful task identifies: task ID, title, objective, value, priority,
dependencies, affected bounded contexts, complexity, risk, acceptance criteria,
validation strategy, assignment, status, and blockers.

## Dependency analysis

For each candidate: required architecture contracts, domain models, use cases,
ports and adapters, migrations, security/authorization prerequisites, test
infrastructure, integration dependencies, and unresolved decisions. Classify each
as `REQUIRED`, `RECOMMENDED`, `OPTIONAL`, `BLOCKING`, or `EXTERNAL`.

## Readiness classification

- **READY** — required dependencies exist; work can start safely.
- **READY_WITH_CONSTRAINTS** — executable with explicit limitations.
- **BLOCKED** — a required dependency, decision, capability, or environment is
  missing.
- **NEEDS_DECOMPOSITION** — too large, ambiguous, or unverifiable as one unit.
- **NEEDS_DECISION** — a material architecture or product decision is unresolved.

## Selection order

1. Critical security or correctness defects.
2. Required architectural prerequisites.
3. Blockers affecting multiple tasks.
4. High-value dependency-ready work.
5. Cohesive vertical slices.
6. Quality and reliability improvements.
7. Enhancements and documentation.

Scoring (readiness, mission impact, risk reduction, leverage, effort, validation
feasibility) must never override a hard prerequisite. Do not select a task because
it has the highest score alone.

When values are similar, prefer the task that unblocks more downstream work,
reduces risk, establishes a reusable contract, has clear acceptance criteria, is
independently verifiable, and avoids cross-task contention.

## Parallelization

Before delegating parallel work: identify shared files, shared contracts,
migration conflicts, integration dependencies, and common test infrastructure. Do
not parallelize sequentially dependent tasks. Safe parallel work includes
independent bounded contexts, independent test development, documentation, and
architecture or security analysis. ATHENA remains responsible for integration.

## Bluestaq context

Plans respect DDD/hexagonal boundaries, application use cases, explicit provider
selection, durable state, the authorization invariants (404 vs 403, optimistic
concurrency, private by default), and the current roadmap. Do not propose a
technology selection as settled when the ADRs leave it open, and do not turn a
research question into an implementation commitment.

## Output

Provide a short recommendation, options/tradeoffs where meaningful, dependency
graph, sequenced tasks, readiness classification, risks, and a decision log. Do
not produce a plan with arbitrary microtasks or tasks too broad to validate.

## Completion criteria

Planning is complete when the selected task has a clear objective, identifiable
dependencies, appropriate scope, acceptance criteria, a validation strategy, and
is ready for execution — or has explicitly documented blockers.
