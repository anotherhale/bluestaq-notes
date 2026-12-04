# Showcase walkthrough

A complete, presenter-led walkthrough of Bluestaq Notes using the hand-written
showcase dataset. It covers the notes workspace, organization administration,
permission boundaries, evidence-backed Ask Bluestaq, multi-note context, and
the Jev/System One judgment path.

The seed and persona details are in [`DEMO_DATA.md`](DEMO_DATA.md). The
permission-aware Jev sequence is also documented in
[`MULTI_NOTE_CONTEXT.md`](MULTI_NOTE_CONTEXT.md).

## Before you start

Use the **showcase** dataset, not the generated load-test dataset. It contains
seven named personas, 36 hand-written notes, the Bluestaq Technologies
organization, and the curated project/team/label/relationship graph.

```bash
# Development database only; reset deletes application rows.
DATABASE_PROVIDER=sqlite DATABASE_URL="sqlite:///./notes.db" \
  ENVIRONMENT=development .venv/bin/notes-service showcase --reset

# Start the API. Keep the same DATABASE_* and ENVIRONMENT settings.
DATABASE_PROVIDER=sqlite DATABASE_URL="sqlite:///./notes.db" \
  ENVIRONMENT=development CORS_ALLOW_ORIGINS="http://localhost:5173" \
  DECISIONING_ENABLED=true \
  MULTI_NOTE_CONTEXT_ENABLED=true \
  ASK_JUDGMENT_SCOPE=excerpts \
  .venv/bin/notes-service serve --host 127.0.0.1 --port 8010

# In another terminal:
cd frontend
VITE_API_BASE_URL=http://127.0.0.1:8010 npm run dev
```

Configure the System One credentials in the local environment (never commit
them): `DECISIONING_PROVIDER=systemone`,
`DECISIONING_SYSTEMONE_ENDPOINT`, `DECISIONING_SYSTEMONE_API_KEY`, and
`DECISIONING_SYSTEMONE_MODEL=jev-1.13-free`. Keep
`DECISIONING_ENABLED=true`. Use the provider name and timeout settings from
the deployment configuration. Do not put secrets in shell history, screenshots,
the demo script, or logs.

**Live-provider preflight is mandatory.** Run the repository's live verification
(`tools/verify_jev_live.py`) with the same environment the API will use, then
make one real review through the running Bluestaq Notes UI/API. Confirm that
the response/telemetry identifies the System One provider and that a real
decision was returned. A green mocked-transport test, catalog visibility, or
the default `stub` provider is not proof of a live Jev call. If live verification
fails or is unavailable, say so and do not present a stub or deterministic
abstention as a Jev result.

The identity selector is in the account menu in the header and is backed by
`GET /api/v1/demo/identities`. The **Admin** view sits beside **List** and
**Board**. The **Ask** view is available in the primary navigation.

Two authorization surfaces remain distinct:
- the **notes workspace** controls note access and collaboration;
- the **admin console** controls organization membership and administration.

Organization membership, team membership, project association, and labels do
not grant access to note content.

## The cast

| Be | Identity | Notes demo | Admin demo |
| --- | --- | --- | --- |
| Alex Morgan | `a1111111-…` | anchor-note owner; folder tree; reads shared notes | `org_owner` — everything, including export |
| Sarah Chen | `a2222222-…` | owns the private CI/CD note; WRITE on five notes | `org_admin` — can manage the organization |
| Marcus Johnson | `a3333333-…` | owns product notes; shares one WRITE | `org_member` — read-only |
| Emily Rodriguez | `a4444444-…` | READ-only on Platform Architecture Overview | `org_security_admin` — read + audit, no writes |
| David Kim | `a5555555-…` | busy collaborator; 11 stars | `org_member` — reports to Sarah |
| Olivia Parker | `a6666666-…` | owns notes shared with Alex and Sarah | `org_auditor` — read + audit, no export |
| James Wilson | `a7777777-…` | external collaborator: small drive, big Shared with me | no organizational standing |

## 1. Notes workspace and collaboration (2 minutes)

As **Alex**, show:
1. **My Drive** and its personal folder tree: Executive & Strategy,
   Engineering, Architecture, Product Planning, Security & Compliance,
   Meeting Notes, Research, and Personal Notes.
2. **All notes**. It is longer than My Drive because it includes notes shared
   with Alex; folders remain personal organization, not shared project folders.
3. Open **Platform Architecture Overview**. The rich-text body exercises
   headings, bold text, lists, a quote, a link, and a code block.
4. Star the note, open **Starred**, then search for a phrase and show the
   debounced server-side result filtering.
5. Open the sharing dialog on a note Alex owns. Explain READ versus WRITE and
   the owner's ability to grant or revoke access.

Switch to **Emily** and open the same architecture note. Emily has READ:
the editor is read-only, Share is absent, and a write attempt is rejected.
A caller who can read but cannot write receives **403**; a caller who cannot
read a note receives **404**, so the API does not disclose its existence.

### Team grants: owner, READ member, WRITE member, non-member

The sharing dialog also lists the organization's teams. A team grant is an
explicit permission, not membership:

1. As **Alex**, grant **READ** to **Platform Engineering** on a note Alex owns.
2. As **David** (a Platform Engineering member), the note appears in **Shared
   with me** and opens read-only; Save is disabled and an update returns **403**.
3. Grant **WRITE** instead; David can now edit, but still cannot delete, move,
   or manage the grant (owner-only).
4. As **Marcus** (not in Platform Engineering), the note returns **404** and does
   not appear in his list — an unreadable note is not disclosed.
5. Revoke the grant. David's next request returns **404**; the note is gone from
   his list and from any Jev/Ask answer on the next question.

`Ask Bluestaq` (section 4) discovers a team-shared note for an active member and
cites it; the same question from a non-member does not. The showcase corpus
itself uses note/team *associations* rather than grants, which is why the private
CI/CD note stays invisible to Alex: association is discovery, not access.

## 2. Projects, teams, labels, and related notes (3 minutes)

Return to **Alex** and reopen **Platform Architecture Overview**.

Point out the organization metadata attached to the note:
- **Project:** Atlas Platform.
- **Teams:** Platform Engineering and Architecture & Infrastructure.
- **Labels:** architecture and decision.
- **Typed relationships:** Q4 Engineering Strategy is updated by the anchor;
  System Reliability Goals and Data Retention Policy are referenced; related
  architecture, release, and leadership notes provide additional context.

Open a related note from the context panel. It must navigate through the normal
authorized note route. Explain that projects, teams, labels, and relationships
are discovery/organization metadata—not permission grants. The model uses
organization-scoped projects and reusable labels, existing organization teams,
and typed directed note-to-note edges.

## 3. Multi-note Jev judgment (3 minutes)

With Alex still selected, open **Platform Architecture Overview** and choose
**How risky is sharing this note?** in the Jev panel, then select
**Get a second opinion**.

The panel should make the decision path inspectable:
- actual provider name and mode;
- disclosure scope (bounded excerpts for this demo);
- sources actually included in the decision context;
- each source's title, modified timestamp, inclusion reason, and whether an
  excerpt was sent, truncated, or metadata-only;
- historical status when a note has been superseded or updated.

Call out the distinction between the note context and the external judgment
context. Alex can read **Security Review — Authentication** because Emily
shared it READ, so it may be visible as related context; Alex does not own it,
so the owner-only external-disclosure policy must withhold its text from Jev.

Two negative cases are essential:
- **CI/CD Improvements** is private to Sarah but linked to the anchor's project
  and team. It must not appear in Alex's context, the Jev sources, or response
  metadata. Its title, id, and owner must not leak.
- **Security Review — Authentication** may appear in Alex's readable related
  notes, but must not be included in the externally disclosed Jev sources.

Click an included source to open it. Explain that Jev is advisory only: its
judgment grants no permissions, changes no notes, and does not make the
authorization decision.

**Truthfulness check:** the UI/API must identify the provider that actually ran.
Do not say “live Jev” unless the real configured provider completed this request.
A stub, mocked response, or deterministic fallback is not a live Jev result.
If the provider abstains, show the abstention and its reason rather than
relabeling it as a decision.

## 4. Ask Bluestaq — evidence-backed answers (2 minutes)

Open **Ask** and ask:

> What are the biggest unresolved issues across our engineering projects?

Walk through the prioritized themes, quoted source passages, source-derived
status labels, and citations. Click a citation to open its source note, then ask
a follow-up question.

Explain the boundaries:
- Evidence is drawn only from notes the current identity may read; candidates
  are independently authorized before excerpts are created.
- Citations navigate through the normal note route and are re-authorized.
- “Documented open” means a note recorded unfinished work when it was written;
  it is not live issue-tracker status.
- Ask Bluestaq's deterministic composer can produce an evidence-backed answer
  without a model call. Jev judgment and answer composition are separate
  capabilities; the UI must disclose which provider/composer was used.
- Conversation state is client-side for the session; reloading clears it.

## 5. Whiteboard / Board view (1 minute)

Switch from **List** to **Board**. Show the note tray and spatial canvas. Drag a
note onto the board, move or resize a card, change its colour/shape, and use an
auto-arrange option.

Explain that boards are per-user client-side layouts. A board card is only a
placement for an existing note; moving or removing a card does not edit or
delete the note, and a board grants no additional access. Switch identity to
show that each user has their own boards.

## 6. Organization administration (5 minutes)

As **Alex**, open **Admin**. The organization list shows **Bluestaq
Technologies**, with Alex's role displayed as Owner.

### Members

| Member | Role | Status | Reports to |
| --- | --- | --- | --- |
| Alex Morgan — VP Engineering | Owner | active | — |
| Sarah Chen — Principal Engineer | Admin | active | Alex |
| Emily Rodriguez — Security Engineer | Security admin | active | Alex |
| Olivia Parker — Engineering Manager | Auditor | active | Alex |
| Marcus Johnson — Product Manager | Member | active | Alex |
| David Kim — Senior Engineer | Member | active | Sarah |

Job titles and organization roles are shown side by side but are independent.
David's reporting line demonstrates a two-level org chart.

### Structure

Show the Engineering division with Platform and Architecture departments,
alongside Product, Security & Compliance, and Executive.

| Team | Unit | Lead | Member |
| --- | --- | --- | --- |
| Platform Engineering | Platform | Sarah | David |
| Architecture & Infrastructure | Architecture | David | Sarah |
| Product Management | Product | Marcus | Olivia |
| Security & Compliance | Security | Emily | Sarah |
| Executive Leadership | Executive | Alex | Olivia |

Sarah, David, and Olivia each appear on two teams.

### Audit log

The showcase seed creates 27 audit events through the real organization
use cases: one organization, six units, five teams, five member invitations,
and ten team-membership additions. Filter by action, result, or actor. As Alex,
press **Export** and show the CSV export of the same trail.

## 7. Separation of duties and authorization (3 minutes)

Switch identities and show the actual UI/API boundaries:

| Identity | Admin view | What it proves |
| --- | --- | --- |
| Sarah | Members, Structure, Audit log editable; Export present | organization administrator |
| Emily | Audit log; no create controls or Export | security admin is read-only |
| Olivia | Audit log; no Export | reading is not exporting |
| Marcus | Members and Structure read-only; no Audit log | membership is not administration |
| James | Empty organization list | note collaboration is not tenant membership |

If useful, demonstrate the API boundaries:

```bash
# As Marcus: forbidden to create a team (403).
curl -s -o /dev/null -w '%{http_code}\n' -X POST \
  -H 'X-Demo-User-ID: a3333333-3333-4333-8333-333333333333' \
  -H 'Content-Type: application/json' \
  -d '{"unit_id":"c0000000-0000-4000-8000-000000000004","name":"Shadow","slug":"shadow"}' \
  http://127.0.0.1:8010/api/v1/organizations/b0000000-0000-4000-8000-000000000001/teams

# As James: tenant existence is concealed (404).
curl -s -o /dev/null -w '%{http_code}\n' \
  -H 'X-Demo-User-ID: a7777777-7777-4777-8777-777777777777' \
  http://127.0.0.1:8010/api/v1/organizations/b0000000-0000-4000-8000-000000000001
```

Also show that Emily cannot read Alex's private **Quarterly Goals** note (404).
An administrative role is not a note-content key.

## 8. Live administrative operations (optional, 5 minutes)

These actions create real audit events. Use only if time permits and reset
afterward if the audience needs the pristine seed:

1. As Alex, change Marcus to Admin, show the new controls and the audit event,
   then restore Member.
2. Change David's manager from Sarah to Alex; show the org chart and audit
   event.
3. Suspend Sarah, verify the tenant entitlement is removed, then reactivate her.
4. Create a **Developer Experience** team and add a member; show both audit
   events.

Do not deprovision a persona needed later. Deprovisioning is terminal for this
seed; use `showcase --reset` to restore the complete demo.

## 9. Agents and delegated authority (2 minutes)

Open **Agents** as Alex. The view lists **Atlas research assistant**, whose
ceiling is search, read and list-teams, with a delegation narrowed to search and
read. Switch to Sarah: **Release notes bot** may read, create and update, but
her delegation omits update. Point out that:

- the delegation is a *subset* of the ceiling, so consent attenuates authority;
- the seed never mints a token, so there is no live credential to leak;
- the view is per-owner: Bob sees neither agent.

Do not issue a token during the demo; that would create a real credential in a
database you may hand to someone else.

## What this demo does not claim

- A stub, mocked transport, or deterministic fallback is not live Jev.
- Jev is a bounded advisory decision provider, not an authorization engine or
  free-form answer composer.
- Project/team/label membership and note relationships do not grant read access.
- Emily's security administrator role is read-only in this build.
- An organization has no description field; it has slug, name, status, and
  version.
- James is not a tenant member; he collaborates through note sharing only.
- The audit trail is dated at seed time, not fabricated across prior weeks.
- Boards are per-user and client-side; board cards do not mutate notes.
- Seeded agents have no token; the demo never exercises a live credential.
- Ask Bluestaq's “documented open” status is source-derived, not live tracker
  state.

## Where to look in the code

| Layer | File |
| --- | --- |
| Showcase notes and personas | `src/notes_service/infrastructure/db/showcase_content.py` |
| Organization units, teams, roster | `src/notes_service/infrastructure/db/showcase_organization.py` |
| Project/team/label/relationship graph | `src/notes_service/infrastructure/db/showcase_note_context.py` |
| Agents and delegations | `src/notes_service/infrastructure/db/showcase_agents.py` |
| Showcase seed and reset | `src/notes_service/infrastructure/db/showcase_seed.py` |
| Role matrix | `src/notes_service/domain/organization/value_objects.py` |
| Multi-note context | `src/notes_service/application/use_cases/multi_note_context.py` |
| Jev/System One provider | `src/notes_service/infrastructure/decisioning/stateful_factory.py` |
| Ask Bluestaq | `docs/ASK_BLUESTAQ.md` |
| Admin console | `frontend/src/admin/AdminConsole.tsx` and siblings |
| Multi-note UI | `frontend/src/notes/` context components |
| Tests | `tests/persistence/test_showcase_seed.py`, `tests/api/test_showcase_permissions.py`, and focused context/provider tests |
