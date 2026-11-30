# Recovery Protocol — surviving session failure

Closes the documentation half of issue #18: *the autonomous mission must not be
coupled to the lifecycle of a single chat, agent invocation, or execution
session.* This is the canonical description of how a run is watched, how it is
resumed, and what the loop genuinely cannot do without an external actor.

Read this before changing `nexus_watch`, `nexus_resume`, `nexus_retry`, or the
checkpoint schema. The state machine below is what the tools implement; if a
change makes the prose untrue, the prose is wrong *and* so is the change.

---

## 1. The three questions, and who answers them

| Question | Tool | Reads | Never does |
| --- | --- | --- | --- |
| Is the run alive and moving? | `nexus_watch` | A heartbeat + a clock you pass in | Start work, select a ticket, read the wall clock |
| Where does it resume? | `nexus_resume` | The checkpoint **and** GitHub | Trust the checkpoint over GitHub |
| Is this failure worth retrying? | `nexus_retry` | A failure *kind* + attempt count | Retry an unchanged failure |

They are deliberately separate. A watchdog that could also select a ticket is a
second planner, and two planners racing is how the same ticket gets built twice.
The only recovery verb `nexus_watch` can emit is **RECOVER**, which means "run
`nexus_resume`" — never "run `nexus_cycle` directly", because only resume
reconciles the checkpoint against GitHub.

---

## 2. Mission state machine

```
                 ┌──────────────────────────────────────────┐
                 │                                          │
   (start) ──▶ RECOVER ──▶ SELECT ──▶ IMPLEMENT ──▶ VALIDATE │
                 ▲                        │            │     │
                 │                        ▼            ▼     │
                 │                      PR_CREATE ──▶ REVIEW │
                 │                                     │     │
                 │                          ┌──────────┴──┐  │
                 │                          ▼             ▼  │
                 │                     REMEDIATE ◀── REJECT   │
                 │                          │ (≤3 cycles)     │
                 │                          ▼                 │
                 └──── checkpoint ◀──── MERGE ◀── APPROVE ─────┘
```

Every arrow into `RECOVER` is a place a session can die. Each transition is
written to the checkpoint **after** the action it records, which is why the
checkpoint is always at most one transition behind reality — and why recovery
must reconcile rather than trust it.

### Resume decision (from `nexus_resume`, in priority order)

1. **ESCALATE** — checkpoint and GitHub cannot both be right (two open PRs; a PR
   the checkpoint calls merged is still open). A human decides.
2. **CONTINUE_PR** — an open PR exists. Resume its lifecycle; never start a
   ticket beside it.
3. **CONTINUE_TASK** — no PR, but `active_task` is set. Resume that work.
4. **START** — nothing active; the next *eligible* ticket. A ticket the
   checkpoint records as completed is **not** eligible (`ALREADY_COMPLETED`),
   because a merged PR does not always close its issue.
5. **IDLE** — nothing active, nothing eligible.

GitHub wins every disagreement. A checkpoint is a claim about the past; GitHub is
the present.

---

## 3. Supervisor behaviour

`nexus_watch` reads a heartbeat file (default `docs/NEXUS/heartbeat.json`):

```json
{
  "holder": "host-pid",
  "beat_at": "2026-11-30T14:20:00+00:00",
  "progress": "PR#28",
  "progress_since": "2026-11-30T14:05:00+00:00",
  "phase": "REVIEW"
}
```

- `progress` is a token that **must change when the run advances** (a PR number, a
  completed-step count, a hash of the working set). A run that beats on schedule
  with an unchanged token is a retry loop, and beating is exactly what a stuck
  loop does.
- `progress_since` is when the current token was first set. A stuck run keeps
  beating, so `beat_at` is always fresh for it; only the token's own clock can
  show the wedge.

| Health | Meaning | Action | Exit |
| --- | --- | --- | --- |
| `FRESH` | Beating within TTL, token moving | CONTINUE | 0 |
| `STALLED` | Beating, token unchanged past the stall window | RECOVER | 12 |
| `EXPIRED` | No beat within TTL | RECOVER | 12 |
| `DEAD` | Holder's process is gone on this host | RECOVER | 12 |
| `ABSENT` | No heartbeat file | RECOVER | 12 |
| `CORRUPT` | Bad timestamp, beat in the future, unreadable file | ESCALATE | 13 |
| — | Malformed input (bad JSON, bad `--now`) | error | 1 |

Arbitration order matters and is pinned by tests:

- **A dead holder outranks the clock.** A run that died right after beating is
  dead even though its beat is fresh; checking expiry first would wait out the
  whole TTL for nothing.
- **A failed probe is never read as death.** `UNKNOWN` falls back to the TTL.
  Declaring a live run dead lets a successor write beside it.
- **A foreign host is never probed.** We cannot see another host's process
  table, so only the time bound applies.

Exit codes continue the loop's sequence and are **disjoint** from the other
tools: `12` RECOVER and `13` ESCALATE are not `7` (escalate) or `8` (continue),
because a supervisor's verdict is a different question from a cycle's.

---

## 4. Failure taxonomy and retry policy

From `nexus_retry`. Only two kinds are retryable — the world failing momentarily.

| Kind | Retryable? | Response |
| --- | --- | --- |
| `TRANSIENT` | yes | Retry after backoff + jitter |
| `NETWORK` | yes | Retry after backoff + jitter |
| `COMMAND_FAILED` | no | The code is wrong; fix it, do not re-run it |
| `SESSION_CRASH` | no | Resume through `nexus_resume`, not by replaying the phase |
| `CONTEXT_EXHAUSTED` | no | Re-running the same prompt fails the same way |
| `INVALID_CHECKPOINT` | no | Repair step or a human |
| `DUPLICATE_WORK` | no | Not ours to retry — BLOCKED |
| `PERSISTENT_FAILURE` | no | Stop and escalate |
| `DESTRUCTIVE_UNCERTAIN` | no | A human decides; retrying is how an irreversible mistake is made twice |

A repeat of an **unchanged** failure (same fingerprint) exhausts immediately: the
world did not change, so neither will the outcome. Backoff is
`min(base · 2^(n-1), cap)` minus downward-only jitter, deterministic given the
caller's jitter, so a decision is reproducible in a test.

---

## 5. Restart procedure (fresh session)

When `nexus_watch` returns RECOVER, the new session does **only** this:

1. **Load** the checkpoint (`docs/NEXUS/CHECKPOINT.json`) — as a claim, not a fact.
2. **Reconcile GitHub live** — open issues, open PRs, merged PRs, branch tips via
   `git ls-remote` (never `rev-parse` on a possibly-stale ref).
3. **Run `nexus_resume`** — it decides CONTINUE_PR / CONTINUE_TASK / START /
   ESCALATE / IDLE from both sources.
4. **Resume from that decision.** Do not re-select, do not restart the ticket, do
   not open a second PR for work that already has one.

Do **not** start a fresh chat and begin the ticket from scratch. That is the
duplicate-work failure this whole protocol exists to prevent.

---

## 6. What this genuinely cannot do (honest limits)

The mission is *durable*, not *self-launching*. Within one host and one OH
runtime, a crashed executor is detected by `nexus_watch` and its work is
recovered by a new session. What no in-process tool can do is start that new
session if the runtime itself is gone. The strongest practical substitute is an
**external wake**:

- a scheduled job (cron / CI schedule) that runs `nexus_watch` and, on RECOVER,
  launches a fresh session;
- a GitHub event (issue/PR comment) that triggers the same.

This repository does not ship such a launcher, and claiming otherwise would
overstate autonomy. The decision logic is complete and tested; the wake is the
operator's to wire. When the watcher is run by hand or by a cron, the protocol
above is what it must follow.

---

## 7. Proven by tests

- `tests/watch/test_watch.py` — every health state and every arbitration rule.
- `tests/watch/test_watch_cli.py` — the exit-code contract a supervisor branches on.
- `tests/watch/test_recovery_injection.py` — the AC8 crash points, each driven
  through the real watcher **and** the real resume reconciler, asserting work is
  continued or started **exactly once**.
- Mutation battery: 18/18 guards killed (see the NEX-120 execution-log entry).
