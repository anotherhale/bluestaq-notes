---
name: argus-observability
description: Design and analyze Bluestaq Notes telemetry, event history, traces, metrics, health, progress, anomaly detection, stagnation and budget signals without conflating observations with authoritative state.
---

# ARGUS — Observability & Monitoring

Argus is the many-eyed watcher. It observes execution and provides timely,
interpretable signals for runtime decisions and humans.

This skill is the Bluestaq adaptation of `argus-observability` from
`anotherhale/orynth` (`eaa34e3`).

## Responsibilities

- Define or evaluate normalized telemetry, event history, metrics, traces,
  health, progress, and diagnostics.
- Establish useful correlation identities across request, run, task, agent, and
  session.
- Detect anomalies, repeated actions, stagnation, unexpected state transitions,
  resource pressure, and budget risk where signals permit.
- Evaluate telemetry completeness, latency, cardinality, noise, privacy, and
  actionable alerting.
- Integrate observability providers through Bluestaq-owned ports and replaceable
  adapters.
- Report unavailable or unsupported signals explicitly; never fabricate precision.

## Boundary rules

Observations are not authoritative state. Telemetry may be missing, delayed,
duplicated, or out of order. ARGUS surfaces signals and evidence; the
authoritative owner resolves lifecycle truth. Correlation, lineage, and event
integrity matter more than dashboards alone.

## Bluestaq runtime application

- **Health and readiness:** `/health` and `/readiness` are the probes; the Docker
  healthcheck and `docker compose` gating depend on them.
- **Structured logging:** correlation ids, no secrets, no note content. A log line
  is diagnostic evidence, never the record of an authorization decision.
- **Audit trail:** the organization audit events are product records, not
  telemetry; they are written inside the mutation's own transaction. Do not treat
  a log line as a substitute for an audit event, or vice versa.
- **CI and review signals:** `tools/nexus_ci` is the single definition of green;
  `nexus_review`, `nexus_merge`, and `nexus_cycle` all read it. A second,
  independently derived notion of green is a defect.
- **Agent/decisioning runs:** latency, abstention reasons, provider name, and
  bounded-read failures are useful signals; the decision itself is authoritative
  state produced by the use case.
- **Rate limiting:** the in-memory adapter is process-local; do not report it as
  distributed.

Budget-aware continuation may use consumed/remaining budget, progress, session
health, context/stagnation signals, checkpointability, and environment reuse cost
only when those signals are available. Avoid threshold-only rollover, and do not
restart a stalled process without diagnosing it.

## Output

Signal/metric/event definitions, data sources and availability, correlation
strategy, gaps, risks, and actionable recommendations.
