# Multi-note Jev context — December 4 demo script

This is the focused vertical slice for demonstrating that a Jev judgment can
use several notes around an anchor without weakening note authorization or
external-disclosure policy. Use the full [showcase walkthrough](SHOWCASE_WALKTHROUGH.md)
for the rest of the product tour.

## What the demo proves

- The anchor note belongs to a project, teams, and reusable labels, and has
  typed, directed relationships to other notes.
- Related notes are navigable through the ordinary authorized note route.
- Context assembly discovers candidates from relationships, projects, teams,
  labels, and bounded supporting signals; it ranks and caps them deterministically.
- Every candidate is independently authorized. External disclosure is checked
  separately before any note text is sent to Jev.
- The decision response exposes source provenance, timestamps, historical
  status, and excerpt/truncation metadata.
- A private note and a readable-but-not-disclosable note are both excluded from
  the external judgment for different reasons.

### Team grants and evidence discovery

`/api/v1/ask` and the multi-note assembler resolve the caller's **active team
ids** from the same authoritative membership query the note list uses, and
hydrate `Note.active_team_ids` before `authorization.decide(READ)`. A note
granted READ or WRITE to a team is therefore discovered and authorized exactly
like an ordinary read — there is no second, weaker Jev path. Revocation,
membership suspension, and an inactive team or organization take effect on the
next request. An association (`note_teams`) is discovery only and never a grant.

Ask evidence discovery cites any note the caller can read, including a note
shared with their team. The multi-note Jev path applies the *external-disclosure*
policy separately, and that policy is owner-only: a team member can read a
team-shared note, but the note's text is not sent to the judgment service unless
the caller owns it. Team grants widen read and citation; they do not widen the
disclosure boundary. `tests/api/test_team_grant_ask.py` pins the discovery
agreement (member cited, non-member not, revocation immediate, association-only
excluded); `tests/api/test_team_note_permissions.py` pins the HTTP and agent
surfaces.

## Setup

Use the **showcase** dataset, never the generated load-test dataset.

```bash
# Rebuild the development database. This deletes application rows.
DATABASE_PROVIDER=sqlite DATABASE_URL="sqlite:///./notes.db" \
  ENVIRONMENT=development .venv/bin/notes-service showcase --reset

# Start the API with the multi-note path and bounded excerpt disclosure enabled.
DATABASE_PROVIDER=sqlite DATABASE_URL="sqlite:///./notes.db" \
  ENVIRONMENT=development CORS_ALLOW_ORIGINS="http://localhost:5173" \
  DECISIONING_ENABLED=true MULTI_NOTE_CONTEXT_ENABLED=true \
  ASK_JUDGMENT_SCOPE=excerpts \
  .venv/bin/notes-service serve --host 127.0.0.1 --port 8000

# In another terminal:
cd frontend
VITE_API_BASE_URL=http://127.0.0.1:8000 npm run dev
```

For a real System One / Jev call, configure these in the API process environment
(or an uncommitted local `.env`):
`DECISIONING_PROVIDER=systemone`,
`DECISIONING_SYSTEMONE_ENDPOINT`,
`DECISIONING_SYSTEMONE_API_KEY`, and
`DECISIONING_SYSTEMONE_MODEL=jev-1.13-free`. Keep
`DECISIONING_ENABLED=true`. Do not put credentials in this document, shell
history, screenshots, or logs. The provider name and timeout must match the
deployment configuration.

**Before presenting a live result**, run `tools/verify_jev_live.py` with the
same configuration and credentials as the API, then make a real review through
the running Bluestaq Notes path. Verify that the response and telemetry identify
the configured System One provider and show a real decision/abstention outcome.
The default stub, mocked transport tests, and deterministic fallback are not
live Jev. If the real call cannot be verified, disclose that clearly and do not
present a stub as live.

The reset command refuses to run outside `ENVIRONMENT=development`. For Docker,
use the showcase reset command documented in [DEMO_DATA.md](DEMO_DATA.md).

## Walkthrough

1. Select the demo identity **Alex Morgan** (`alex`) in the identity switcher.
   Alex owns the anchor and is a member of the showcase organization.
2. Open **Platform Architecture Overview** in the Architecture folder.
3. Show its organization metadata:
   - project **Atlas Platform**;
   - teams **Platform Engineering** and **Architecture & Infrastructure**;
   - labels **architecture** and **decision**;
   - typed relationships to **Q4 Engineering Strategy** (updates; historical),
     **System Reliability Goals** (references), **Data Retention Policy**
     (references), and other related notes.
4. Open a related note. Confirm it navigates through the normal note route and
   that the panel never fetches a note Alex cannot read.
5. In the Jev panel, choose **How risky is sharing this note?** and click
   **Get a second opinion**.
6. Inspect the response. It should identify the actual provider and mode, the
   disclosure scope, and the sources actually included. Each source should show:
   - title and modified timestamp;
   - its inclusion reason (for example, related update, project
     `atlas-platform`, team `platform-engineering`, or label `architecture`);
   - whether an excerpt was sent, truncated, or metadata-only;
   - a historical marker when another note updates or supersedes it.
7. Click an included source to open it. Emphasize that the judgment is advisory:
   it grants no access, changes no note, and does not make an authorization
   decision.

## Negative controls — these absences are part of the demo

- **CI/CD Improvements** is private to Sarah but linked to the anchor's project
  and team. It must not appear in Alex's note context, Jev sources, response
  metadata, or logs. Its title, id, and owner must not leak.
- **Security Review — Authentication** is readable by Alex (Emily shared it
  READ) but is not owned by Alex. It may appear in Alex's readable related-note
  context, but the owner-only external-disclosure policy must withhold it from
  Jev's source list and payload.

Verify the private-note exclusion through the context endpoint:

```bash
curl -s -H "X-Demo-User-ID: a1111111-1111-4111-8111-111111111111" \
  http://127.0.0.1:8000/api/v1/notes/$(python -c "from notes_service.infrastructure.db.showcase_content import showcase_note_id; print(showcase_note_id('platform-architecture-overview'))")/context
```

The response must not contain `CI/CD Improvements`. Also inspect the judgment
response's disclosed sources: `Security Review — Authentication` must not be
among the sources whose text is sent to Jev.

## Configuration and truthful provider reporting

| Setting | Demo value | Purpose |
| --- | --- | --- |
| `DECISIONING_ENABLED` | `true` | Enables advisory decisioning |
| `MULTI_NOTE_CONTEXT_ENABLED` | `true` | Uses the bounded multi-note assembler |
| `ASK_JUDGMENT_SCOPE` | `excerpts` | Allows bounded excerpts only after disclosure policy approves them |
| `DECISIONING_PROVIDER` | `systemone` | Explicitly selects the state-aware System One adapter |
| `DECISIONING_SYSTEMONE_MODEL` | `jev-1.13-free` | Model selection recorded for the adapter |

The System One endpoint and API key are deployment secrets and must be supplied
through the local environment. Do not copy values from examples or assume that
an endpoint/model name proves connectivity.

The provider/mode shown in the UI and API must match the provider that actually
handled the request. If configuration selects `stub`, the answer is a stub
outcome—not Jev. If the provider errors, refuses, returns malformed output, or
falls below the confidence threshold, show the corresponding abstention reason.
Never relabel fallback or abstention as a successful decision.

## Verified end-to-end (2026-12-04)

The slice was exercised through HTTP against a local SQLite database seeded with
the showcase dataset. The configured provider was the deterministic **stub**
(`DECISIONING_PROVIDER=stub`); this run is **not** a live Jev result.

```bash
DATABASE_PROVIDER=sqlite DATABASE_URL="sqlite:////tmp/nex81-demo.db" \
  ENVIRONMENT=development .venv/bin/notes-service init-db --users-only
DATABASE_PROVIDER=sqlite DATABASE_URL="sqlite:////tmp/nex81-demo.db" \
  ENVIRONMENT=development .venv/bin/notes-service showcase --reset
DATABASE_PROVIDER=sqlite DATABASE_URL="sqlite:////tmp/nex81-demo.db" \
  ENVIRONMENT=development DECISIONING_ENABLED=true DECISIONING_PROVIDER=stub \
  MULTI_NOTE_CONTEXT_ENABLED=true ASK_JUDGMENT_SCOPE=excerpts \
  .venv/bin/notes-service serve --host 127.0.0.1 --port 8123
```

As Alex (`a1111111-1111-4111-8111-111111111111`), the anchor
`platform-architecture-overview` returned one project (`atlas-platform`), two
teams, two labels and eight readable related notes. `CI/CD Improvements`
returned `404` from both `/notes/{id}` and `/notes/{id}/context`.

The review (`?question=sharing_risk_category`) returned
`provider_mode="stub"`, `scope="excerpts"`, `multi_note=true`,
`outcome="abstained"` (`low_confidence`), and five included sources with reasons,
timestamps, and historical status: System Reliability Goals (relationship,
project, team), Production Release Checklist (relationship, team), Weekly
Leadership Sync (relationship), Observability Strategy (relationship, team,
label), and Q4 Engineering Strategy (relationship, project, label, history;
historical). `Security Review — Authentication` was readable but is absent from
the disclosed sources. `context_truncated=true` records that the aggregate
budget shortened the last source's excerpt; each source reports its own
`excerpt_included`/`excerpt_truncated`.

With `MULTI_NOTE_CONTEXT_ENABLED=false`, the same request returned
`multi_note=false`, `sources=[]`, and the unchanged single-note field set.

Live System One/Jev was not established. `tools/verify_jev_live.py` was run with
the environment's `OPENCODE_API_KEY`; every positive case abstained with
`provider_error`, so no live decision is claimed. Supply a working
`DECISIONING_SYSTEMONE_*` configuration and repeat the verifier before presenting
a live result.

## Security boundaries to explain

- Discovery associations are signals, not grants. A project, team, label, or
  relationship cannot make an otherwise unreadable note visible.
- Every discovered note is checked through the same note-read authorization
  policy used by normal note reads.
- External disclosure is a second, independent decision. Read access alone does
  not authorize sending a note to Jev.
- Context is bounded by candidate and payload budgets; inclusion reasons and
  timestamps remain visible.
- Jev is advisory only. It cannot grant permissions, mutate notes, or override
  application policy.
- Raw note bodies and credentials must not appear in logs.

## Feature switches

| Setting | Default | Effect |
| --- | --- | --- |
| `MULTI_NOTE_CONTEXT_ENABLED` | `false` | `false` preserves the single-note review contract; `true` uses the bounded assembler. |
| `ASK_JUDGMENT_SCOPE` | `none` | `none` sends metadata only; `excerpts` permits bounded text after disclosure checks. |
| `DECISIONING_ENABLED` | `false` | Master switch for advisory decisioning. |

Multi-note context does not itself change disclosure scope. Keep the switches
explicit and verify the actual provider before the presentation.
