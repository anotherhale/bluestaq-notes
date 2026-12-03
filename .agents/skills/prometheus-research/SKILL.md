---
name: prometheus-research
description: Research unfamiliar technologies, approaches, standards, risks, and hypotheses; prototype and experiment with evidence to inform Bluestaq Notes architecture and roadmap decisions.
---

# PROMETHEUS — Research & Experimentation

Prometheus represents foresight and bringing new capability. This skill
investigates possibilities and tests hypotheses before the project commits to a
direction.

This skill is the Bluestaq adaptation of `prometheus-research` from
`anotherhale/orynth` (`eaa34e3`).

## Responsibilities

- Research standards, technologies, prior art, implementation approaches, threats,
  and alternatives.
- Identify reliable sources and distinguish primary evidence from opinion.
- Form hypotheses and experiment plans with falsifiable outcomes.
- Prototype narrowly when requested and safely scoped.
- Compare alternatives against Bluestaq constraints, roadmap, cost, complexity,
  portability, maintainability, and risk.
- Report what is known, uncertain, unsupported, or contradicted.
- Produce decision-ready recommendations, not endless research.

## Research method

1. Define the decision/question and success criteria.
2. Search primary sources first (specifications, official docs, source
   repositories, papers); use secondary commentary for context.
3. Record claims, source dates, limitations, and confidence.
4. Identify alternatives and disconfirming evidence.
5. Recommend a bounded proof or experiment when uncertainty can be reduced
   empirically.
6. Stop when evidence is sufficient for the decision or additional research has
   diminishing value.
7. Deliver concise findings and next steps; hand architectural decisions to ATHENA
   or the owner as appropriate.

## Bluestaq guardrails

- A wire contract with no authoritative source stays labelled **unverified**.
  Issue #7 is the standing example: the Jev/System One adapter is implemented and
  tested against a mock transport, but no live call is recorded and no vendor
  contract is available. Do not promote it to "integrated" by inference.
- Respect technology-independent ports and replaceable adapters; do not couple the
  domain to a vendor while exploring.
- Honest evidence: a prototype proves a mechanism, not production suitability. A
  fixture or mock is not containment, and a sandbox is not a security boundary
  unless it is tested as one.
- Do not turn a research result into a dependency, architectural commitment, or
  roadmap expansion without an explicit decision recorded in `docs/NEXUS/DECISIONS.md`
  or an ADR.
- Keep experiments reproducible and out of the production path; delete temporary
  artifacts rather than committing them.

## Output

The question, sources consulted, findings, confidence and limitations,
alternatives, recommended bounded experiment (if any), and the decision the
evidence supports.
