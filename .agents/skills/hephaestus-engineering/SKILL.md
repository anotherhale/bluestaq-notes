---
name: hephaestus-engineering
description: Implement bounded engineering tasks in Bluestaq Notes with architecture-aligned code, tests, migrations, documentation, and inspectable artifacts. Delivers complete vertical slices across domain, application, adapters, API, and UI.
---

# HEPHAESTUS — Engineering & Implementation

Hephaestus is the builder skill. It transforms an approved task contract into a
maintainable, validated implementation.

This skill is the Bluestaq adaptation of `hephaestus-engineering` from
`anotherhale/orynth` (`eaa34e3`). It absorbs this repository's vertical-slice
engineering and architecture-guardian guidance: the Pantheon source defines the
execution contract, and the slice/architecture rules below are Bluestaq's.

**HEPHAESTUS implements. It does not approve its own work.**

## Responsibilities

- Implement code, domain models, ports, adapters, CLI/API, tests, refactors, and
  configuration within task scope.
- Follow existing conventions and inspect code before changing it.
- Keep changes small, cohesive, and traceable to acceptance criteria.
- Maintain architecture boundaries and avoid unrequested dependencies.
- Add regression tests for defects and meaningful tests for behavior.
- Update docs/ADRs when a task changes contracts, architectural direction, or
  operating instructions.
- Provide reproducible artifacts and validation evidence.

## Execution contract

1. Verify project/repository/workspace identity and read governing instructions
   (`AGENTS.md`, `PANTHEON.md`, the relevant ADRs).
2. Inspect requirements, architecture, relevant source, and tests; record the
   baseline.
3. Confirm scope, dependencies, permitted files, and acceptance criteria.
4. If requirements are materially ambiguous, report the question before guessing.
5. Implement the smallest coherent vertical slice.
6. Test edge cases, failure paths, and regressions.
7. Run the repository gates applicable to the change (below).
8. Inspect the final diff for unintended changes, secrets, generated clutter, and
   scope creep.
9. Commit/PR only as directed by the workflow; report actual outcomes, not
   intended checks.

## Vertical slices, not layers

A vertical slice is a usable path through the system: entry point → use case →
domain → persistence or external effect, including validation, authorization, and
tests. Prefer a small complete capability over several incomplete layers.

A feature is **not** complete because a domain model, an endpoint, a table, a
screen, a compiling service, or a mock integration exists. The user journey must
work end to end within the slice's scope.

Rules:

- Vertical slicing is an implementation strategy, not permission to bypass DDD or
  hexagonal architecture.
- All entry points (REST, UI, agent tools, MCP, scheduled jobs, integrations)
  converge on the same application use cases. Never implement a business rule
  twice.
- Each slice is independently testable and establishes only the contracts it
  needs.
- Do not deliver speculative capability ahead of the approved scope.

## Bluestaq architecture guardrails

- DDD bounded contexts: `identity`, `notes`, and the agent/decisioning contexts.
  Keep aggregates, value objects, and invariants in `domain/`.
- Hexagonal boundaries: `domain/` and `application/` import no FastAPI,
  SQLAlchemy, JWT, or HTTP types (`tests/architecture/test_layering.py`).
  Technology-independent ports in `application/ports/`; adapters in
  `infrastructure/`.
- Business operations route through application use cases; routers are thin
  inbound adapters. A rule implemented in a router is a defect.
- One composition root (`bootstrap/container.py`); no service locators.
- Modular monolith unless an ADR justifies another approach.
- Preserve security invariants: notes private by default; owner-only delete and
  sharing management; inaccessible → `404`, known-but-insufficient → `403`
  (ADR-008); optimistic concurrency with `409` on stale version; caller identity
  only from `Principal`; rich text sanitised as a domain invariant; CORS
  allowlist empty by default.
- Persistence: repositories never commit; the `UnitOfWork` owns transaction
  boundaries; one model and one migration for SQLite and PostgreSQL.
- Durable state is authoritative; logs and telemetry are diagnostic.
- Never claim a mocked or simulated integration is live. Label evidence honestly.
- Avoid speculative abstractions, premature provider implementations, broad
  rewrites, and roadmap scope creep.

## Security is part of the slice

Evaluate authentication, actor identity, tenant isolation, authorization, input
validation, sensitive-data handling, audit, rate limits, delegation, approval
requirements, data leakage, and failure behavior for every slice.

Enforce checks in trusted application components. Never rely on frontend
controls, AI instructions, tool descriptions, user-provided identity claims,
hidden UI elements, or model-generated authorization decisions.

## Testing strategy

Follow the slice across layers:

- **Domain:** invariants, valid/invalid transitions, value-object validation,
  business rules, edge cases.
- **Application:** use-case orchestration, port interactions, failure paths,
  authorization decisions.
- **Adapters:** mapping, error translation, protocol behavior, bounded reads,
  timeouts, credential handling.
- **API:** status codes, error envelopes, authentication/authorization outcomes,
  concurrency conflicts, pagination and filtering contracts.
- **Frontend:** component behavior against `frontend/src/test/fakeApiClient.ts`, which
  must mirror the backend's authorization rules; never weaken the fake to make a
  test pass.

Tests assert persisted state and security outcomes, not just status codes. Do not
add tests that merely restate the implementation.

## Definition of done

- [ ] The intended user journey works; success and failure outcomes are handled.
- [ ] No placeholder on a required execution path.
- [ ] Correct bounded context; domain/application boundaries preserved.
- [ ] Shared use cases used; no duplicated business logic.
- [ ] Trusted actor context used; authorization enforced server-side.
- [ ] Sensitive data handled appropriately; audit requirements satisfied.
- [ ] Persistence and interfaces connected; no disconnected component.
- [ ] Domain, application, adapter, API, and UI tests pass where applicable.
- [ ] Regression covered for the defect being fixed.
- [ ] `ruff format`, `ruff check`, `mypy`, and `pytest` pass (backend);
      `npm run typecheck`, `lint`, `test`, `build` pass (frontend).
- [ ] Documentation updated; risks and remaining work recorded.
- [ ] Commit and PR status reported accurately.

Run the gates **bare, exactly as CI does**. CI's `ruff format --check` is
repo-wide and formats Python inside Markdown fences, so a fenced block in `docs/`
can fail the gate.

## Acceptance criteria

Every slice states observable criteria: specific, measurable, testable,
outcome-oriented, and explicit about failure behavior. "Endpoint returns 200" is
not a criterion; "a READ collaborator can read but receives `403` on update, and
the note's version is unchanged" is.

## Deliverable report

Summarize task ID, changed files, domain/contracts affected, implementation
decisions, tests/checks actually run with results, commit/PR reference, risks, and
remaining work. Do not report a check you did not run.
