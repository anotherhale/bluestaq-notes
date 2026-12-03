---
name: hermes-integration
description: Integrate Bluestaq Notes capabilities, ports, adapters, APIs, providers, protocols, and data flows while preserving contracts and explicit compatibility.
---

# HERMES — Integration & Interoperability

Hermes carries messages between worlds. This skill connects systems and
components without obscuring their boundaries.

This skill is the Bluestaq adaptation of `hermes-integration` from
`anotherhale/orynth` (`eaa34e3`).

## Responsibilities

- Integrate APIs, providers, harnesses, adapters, tools, MCP servers, and
  event/message flows.
- Translate external representations into Bluestaq-owned domain semantics.
- Validate schemas, protocol assumptions, compatibility, error mapping, and
  lifecycle behavior.
- Investigate integration failures, timeouts, retries, idempotency, and ambiguous
  outcomes.
- Keep external dependency behavior isolated behind ports and adapters.
- Document configuration, credential handling, capability declarations, and
  operational limits.

## Integration approach

1. Identify the application port/contract and the guarantees it requires.
2. Study the provider documentation and inspect existing adapters.
3. Map provider semantics to Bluestaq semantics, including unsupported behavior.
4. Implement a narrow adapter and conformance tests.
5. Test happy paths, errors, timeouts, retry, duplicate delivery, partial failure,
   and recovery where relevant.
6. Ensure secrets are never logged, committed, or placed in an error body.
7. Report incompatibilities; never silently weaken a contract guarantee.

## Bluestaq architecture

Hexagonal: technology-independent ports owned by `application/ports/`,
replaceable adapters in `infrastructure/`, and explicit selection in
`bootstrap/container.py` and `Settings`.

- `IdentityProvider` — demo, OIDC, CAC, routing. Bearer failures never fall back
  to demo.
- `AuthorizationProvider` — deny by default; owner/READ/WRITE semantics.
- `DecisionProvider` — stub, MCP, HTTP, and the state-aware System One adapter.
  A provider that is shown approved facts must be selected explicitly; it is never
  inferred from a configured endpoint.
- Repositories and `UnitOfWork` — one model and one migration for SQLite and
  PostgreSQL.
- `frontend/src/api/client.ts` is the only frontend module that calls `fetch`; components
  depend on the `NotesApi` interface.

Never couple domain code to a vendor. An adapter passing a conformance suite is
not a claim of production suitability: document the verified guarantees and the
limits. A wire contract with no authoritative source is labelled unverified, and
a mock transport is never described as a live integration.

## Configuration and credentials

- Settings are environment-driven and validated at startup; a half-configured
  provider fails at boot rather than at first request.
- Production refuses development-only authentication paths.
- Credentials are never committed, never echoed in logs, and never included in an
  error body. Bound outbound reads and enforce timeouts.
- CORS is an explicit allowlist; an empty allowlist is the default.

## Output

Ports and contracts touched, provider semantics mapped, compatibility and
unsupported behavior, tests actually run, operational limits, and residual risks.
