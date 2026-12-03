# Bluestaq Notes Pantheon — Agent & Skill Catalog

These skills use Greek mythology names as mnemonic identities for reusable
capabilities. Names are identities, not architecture: each skill remains
discoverable, composable, and replaceable. The runtime must not hardcode these
names or assume every skill is an autonomous agent.

Imported from `anotherhale/orynth` at commit
`eaa34e38bcd36f9ab247b88d1f18d60ff7b22d2d` (`.agents/skills/`), adapted to this
repository: the role definitions, responsibilities, and operating principles are
the source's; the architecture, commands, branch policy, and state artifacts are
Bluestaq's. IEC/Orynth runtime concepts were deliberately **not** imported — see
`PANTHEON.md` for the adaptation record.

## Core agents

| Skill | Role | Primary responsibility |
|---|---|---|
| [ATHENA](../athena-coordination/SKILL.md) | Coordinator | Plan, prioritize, delegate, integrate, reconcile, and maintain continuous progress |
| [THEMIS](../themis-independent-pr-review/SKILL.md) | Independent critic/reviewer | Adversarial read-only review of exact changes and evidence |

## Specialist skills

| Skill | Role | Invoke for |
|---|---|---|
| [METIS](../metis-planning/SKILL.md) | Planning & strategy | Decomposition, dependencies, options, risks |
| [HEPHAESTUS](../hephaestus-engineering/SKILL.md) | Engineering | Implementation, refactoring, bounded coding tasks |
| [APOLLO](../apollo-verification/SKILL.md) | Verification | Tests, builds, acceptance evidence, independent checks |
| [HERMES](../hermes-integration/SKILL.md) | Integration | Ports/adapters, APIs, protocols, provider wiring |
| [ARGUS](../argus-observability/SKILL.md) | Observability | Signals, telemetry, monitoring, stagnation and budget risk |
| [MNEMOSYNE](../mnemosyne-memory/SKILL.md) | Memory & lineage | Durable context, checkpoints, provenance, recovery records |
| [PROMETHEUS](../prometheus-research/SKILL.md) | Research & experiments | Technology research, prototypes, hypotheses, decision evidence |

## Operating relationship

ATHENA owns coordination and integrated delivery accountability. Specialists are
invoked as skills or delegated agents when the task benefits from them; don't
spawn agents for every task. THEMIS remains independent and read-only. APOLLO
verifies evidence; THEMIS judges correctness, risks, and architectural fit.
ATHENA integrates and updates authoritative backlog/checkpoint state.

**No role approves its own work.** ATHENA coordinates but does not review its own
integration; HEPHAESTUS implements but does not sign off; APOLLO verifies
acceptance but does not substitute for THEMIS; THEMIS judges but never merges.

## Architecture fit (Bluestaq Notes)

- DDD bounded contexts: `identity` and `notes`, plus the agent/decisioning
  contexts under `src/notes_service/domain/`.
- Hexagonal boundaries: `domain/` and `application/` import no FastAPI,
  SQLAlchemy, JWT, or HTTP types (`tests/architecture/test_layering.py`).
- Business operations route through application use cases; REST, UI, agents, MCP,
  and integrations are inbound/outbound adapters.
- Modular monolith unless an ADR justifies another approach.
- Notes are private by default; authorization is enforced in the application
  layer, never by a client or a model.
- Durable state is authoritative; telemetry and logs are diagnostic.
- Evidence substantiates claims; validation verifies them; reconciliation
  compares observed state with authoritative state.
- Reliability is a quality of the implementation, not a separate architecture
  pillar.

## Governance

- Autonomous PRs target `ai-dev`; `main` is owner-controlled. **No agent merges
  into `main`** — the owner promotes `ai-dev` manually.
- A merge requires a THEMIS verdict bound to the exact head SHA, current CI, no
  unresolved CRITICAL/HIGH finding, and no conflict. A changed SHA voids the
  verdict.
- The branch contract is `docs/NEXUS/branch-policy.json`, enforced by
  `tests/architecture/test_branch_policy.py`.

## Activation

Each skill has a dedicated `SKILL.md`. Read the specific skill before invoking
it. The catalog is a navigation aid, not a combined prompt or implementation
spec. The operating model, invocation guidance, and recovery procedure live in
`PANTHEON.md` at the repository root.
