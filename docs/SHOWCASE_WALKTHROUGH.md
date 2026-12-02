# Showcase walkthrough

A script for demonstrating Bluestaq Notes on the showcase dataset: who to be,
what to click, and what each screen proves. It assumes nothing about the
audience beyond "they have used a notes app".

The data is described in [`DEMO_DATA.md`](DEMO_DATA.md); this file is only the
*route through it*.

## Before you start

```bash
# Rebuild the demo database from scratch (development only; refuses to run
# in production). Seeds notes and the organization, and prints both counts.
DATABASE_PROVIDER=sqlite DATABASE_URL="sqlite:///./notes.db" ENVIRONMENT=development \
  .venv/bin/notes-service showcase --reset
```

Start the API (`notes-service serve --port 8010`) and the frontend
(`npm run dev` in `frontend/`, with `VITE_API_BASE_URL=http://127.0.0.1:8010`).
Switch identity from the account menu in the header — the selector is built from
`GET /api/v1/demo/identities`, so every persona below is one click away. The
**Admin** view is the button next to *List* and *Board* in the header.

Two views to keep straight, because the product keeps them straight:

- the **notes** workspace (list, folders, editor, sharing, stars, search);
- the **admin console** (organizations, members, structure, audit log).

They are separate authorization surfaces. That separation is the story.

## The cast

| Be | Identity | Notes demo | Admin demo |
| --- | --- | --- | --- |
| Alex Morgan | `a1111111-…` | owns the folder tree, 8 notes, reads 10 shared with him | `org_owner` — everything, including export |
| Sarah Chen | `a2222222-…` | WRITE on 5, cannot manage sharing | `org_admin` — can reshape the structure |
| Marcus Johnson | `a3333333-…` | owns product notes, shares one WRITE | `org_member` — read-only |
| Emily Rodriguez | `a4444444-…` | READ-only on *Platform Architecture Overview* | `org_security_admin` — read + audit, no writes |
| David Kim | `a5555555-…` | busiest collaborator; 11 stars | `org_member` — reports to Sarah |
| Olivia Parker | `a6666666-…` | owns notes shared with Alex and Sarah | `org_auditor` — read + audit, no export |
| James Wilson | `a7777777-…` | external collaborator: small drive, big "shared with me" | no standing at all |

## 1. A member's workspace (2 minutes)

As **Alex**: `My Drive` shows the folder tree (Executive & Strategy, Engineering,
Architecture, Product Planning, Security & Compliance, Meeting Notes, Research,
Personal Notes). `All notes` is longer than `My Drive` because it includes what
others shared with him.

Open *Platform Architecture Overview*. The editor shows headings, a list, a
quote, a link and a code block, so every toolbar control has something to act on.
Star it; open `Starred`; search for a phrase and watch the result set narrow
(server-side, debounced).

Then switch to **Emily** and open the same note. It is read-only, and
`Share…` is absent: she holds **READ**. Try to save — the API answers **403**,
because she can see the note and may not write it. That distinction (403 for
"known but insufficient", 404 for "not yours") is deliberate; see
[ADR-008](ADR/ADR-008-http-error-semantics.md).

## 2. The admin console (5 minutes)

Stay as **Alex** and press **Admin**. The organization list shows one tenant,
**Bluestaq Technologies**, with *Your role: Owner*.

### Members

| Member | Role | Status | Reports to |
| --- | --- | --- | --- |
| Alex Morgan — VP Engineering | Owner | active | — |
| Sarah Chen — Principal Engineer | Admin | active | Alex |
| Emily Rodriguez — Security Engineer | Security admin | active | Alex |
| Olivia Parker — Engineering Manager | Auditor | active | Alex |
| Marcus Johnson — Product Manager | Member | active | Alex |
| David Kim — Senior Engineer | Member | active | Sarah |

What to point out: the roster shows **job titles** and **organization roles**
side by side, and they are different things. David reports to Sarah, so the
reporting line has two levels rather than a single star.

### Structure

A division (**Engineering**) with two departments under it (**Platform**,
**Architecture**), plus **Product**, **Security & Compliance** and **Executive**.
Each department holds one team, and each team shows its roster with one **Lead**
and at least one **Member**:

| Team | Unit | Lead | Member |
| --- | --- | --- | --- |
| Platform Engineering | Platform | Sarah | David |
| Architecture & Infrastructure | Architecture | David | Sarah |
| Product Management | Product | Marcus | Olivia |
| Security & Compliance | Security | Emily | Sarah |
| Executive Leadership | Executive | Alex | Olivia |

Three people (Sarah, David, Olivia) appear on two teams, so "a person can be on
more than one team" is visible rather than asserted.

### Audit log

Twenty-seven events, newest first, all attributed to Alex — because the dataset
was built by the product's own use cases, not written into tables:

| Action | Count |
| --- | --- |
| `organization.created` | 1 |
| `unit.created` | 6 |
| `team.created` | 5 |
| `member.invited` | 5 |
| `team_member.added` | 10 |

Filter by action, by result, or by actor. Press **Export** — as the owner Alex
holds `export_audit` — and the download is a CSV of the same trail.

## 3. Separation of duties (3 minutes)

This is the part that a screenshot cannot show, so do it live.

| Be | Admin view | What it proves |
| --- | --- | --- |
| **Sarah** (admin) | Members, Structure, Audit log — all editable; Export present | an administrator can run the organization |
| **Emily** (security admin) | Audit log present, **no create controls**, **no Export** | the security role is read-only in this build |
| **Olivia** (auditor) | Audit log present, **no Export** | reading a trail is not the same capability as extracting it |
| **Marcus** (member) | Members and Structure read-only, **no Audit log tab** | membership is not administration |
| **James** (external) | Empty organization list | a collaborator on a note is not a member of the tenant |

Then try it from the other side — the UI hides what the API refuses, and the API
refuses anyway:

```bash
# 403: a plain member may not create a team.
curl -s -o /dev/null -w '%{http_code}\n' -X POST \
  -H 'X-Demo-User-ID: a3333333-3333-4333-8333-333333333333' \
  -H 'Content-Type: application/json' \
  -d '{"unit_id":"c0000000-0000-4000-8000-000000000004","name":"Shadow","slug":"shadow"}' \
  http://127.0.0.1:8010/api/v1/organizations/b0000000-0000-4000-8000-000000000001/teams

# 404: the external collaborator cannot tell the tenant exists.
curl -s -o /dev/null -w '%{http_code}\n' \
  -H 'X-Demo-User-ID: a7777777-7777-4777-8777-777777777777' \
  http://127.0.0.1:8010/api/v1/organizations/b0000000-0000-4000-8000-000000000001
```

And the boundary that matters most: **Emily administers security, and still
cannot read a private note.** As Emily, open nothing of Alex's that was not
shared with her — *Quarterly Goals* answers **404**. An administrative role is
not a content key.

## 4. Live administrative operations (5 minutes)

Everything below writes a real audit event, which then appears at the top of the
Audit log. The seed deliberately does not pre-bake these states — you are
watching the operation, not a fixture.

As **Alex**:

1. **Change a role.** Members → Marcus → set role to *Admin*. His controls
   appear; the audit log gains `member.role_changed`. Change it back to *Member*.
2. **Change a reporting line.** Members → David → *Reports to* → Alex. The org
   chart moves him out of Sarah's line; the audit log gains
   `member.manager_changed`.
3. **Suspend, then reactivate.** Members → Sarah → *Suspend*. Sarah's next
   request is refused as unauthenticated for the tenant (401) — suspension
   removes the entitlement, not just a permission. *Reactivate* restores her
   exactly as she was, and both steps are in the trail.
4. **Create a team.** Structure → any unit → new team → *Developer Experience*.
   It appears in the unit with an empty roster; add a member from the roster
   control. Two more audit events.

> Deprovisioning is terminal. Do not demonstrate it on a persona you still need
> for the rest of the walkthrough — reseeding will not reactivate them, because
> the seeder leaves existing memberships alone. Use `showcase --reset` if you
> do.

## What this demo does *not* claim

- The **security administrator is read-only** in this build. Do not describe it
  as "can manage security teams": the capability matrix does not grant it.
- An organization has **no description field** — slug, name and status only.
  The "what is this organization" text lives in the docs, not in a fake field.
- **James is not a member.** There is no external-collaborator role; the product
  models him through note sharing.
- The **audit trail is dated at seed time**, not backdated over weeks. It is a
  record of the seeding that actually ran.
- Boards are per-user and client-side ([ADR-010](ADR/ADR-010-whiteboard-client-side.md));
  a card never mutates a note.

## Where to look in the code

| Layer | File |
| --- | --- |
| Dataset (units, teams, roster) | `src/notes_service/infrastructure/db/showcase_organization.py` |
| Seeding, reset | `src/notes_service/infrastructure/db/showcase_seed.py` |
| CLI (`showcase`, `--reset`, `--now`) | `src/notes_service/cli.py` |
| Role matrix | `src/notes_service/domain/organization/value_objects.py` |
| Admin console | `frontend/src/admin/AdminConsole.tsx` and siblings |
| Tests | `tests/persistence/test_showcase_organization.py`, `tests/api/test_showcase_organization_api.py` |
