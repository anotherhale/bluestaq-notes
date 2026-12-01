# Administration console

The admin console is the tenant-administration surface for Bluestaq Notes. It is
built entirely on the organization APIs that already exist under
`/api/v1/organizations`; it adds no backend endpoints and no new authorization
rules. Its job is to make the server's own model — organizations, members,
roles, units and teams — operable by a human.

## Where it lives

- Frontend: `frontend/src/admin/` (`AdminConsole.tsx`, `AdminMembers.tsx`,
  `AdminOrgChart.tsx`, and the pure `helpers.ts`).
- Reached from the header **Admin** tab (`AppView = "admin"`).
- Wire types: `frontend/src/api/types.ts` (`Organization`, `Membership`,
  `OrgUnit`, `Team`, `OrgCapability`, ...), mirroring
  `presentation/schemas.py` exactly.
- Client methods: `NotesApi.listMyOrganizations`, `listOrgUnits`, `listTeams`,
  `listMembers`, `changeMemberRole` in `frontend/src/api/client.ts`.

## Authorization model

The console never decides access; the server does. Two server-provided facts
drive everything it renders:

- `caller_role` — the caller's **own** role in the selected organization.
- `caller_capabilities` — the caller's own capabilities, derived server-side from
  `ROLE_CAPABILITIES` (`domain/organization/value_objects.py`).

The console gates controls on those capabilities (e.g. role editing requires
`manage_roles`) so it never offers an action the server would reject. That is a
**display convenience, not enforcement**: every write is still authorized
server-side, and a request made without the capability fails with `403`.

Reads are scoped server-side to organizations the caller belongs to. A
non-member gets `404` (the server does not confirm an organization exists to
someone with no membership); a member with an insufficient capability for a
write gets `403`. This is the same 404-vs-403 split used for notes
(`docs/ADR/ADR-008`).

## Capabilities and roles

Roles and their capabilities are defined in one place on the server
(`ROLE_CAPABILITIES`). Summarised:

| Role | Can view | Can manage structure/membership | Can view audit |
| --- | --- | --- | --- |
| Owner | yes | yes (incl. ownership) | yes |
| Administrator | yes | yes | yes |
| Security admin | yes | no | yes |
| Auditor | yes | no | yes |
| Member | yes | no | no |

The console additionally bounds the roles it *offers* by the caller's own rank
(`assignableRoles`), so an administrator is never shown "Owner". The server
enforces the same rule independently (an administrator cannot assign a role
above their own).

## What this slice covers

- Organization list (scoped to the caller) with each organization's status.
- Member directory: display names, titles, role, lifecycle status, and a
  capability-gated role selector that refuses the caller's own row and
  deprovisioned members.
- Structure view: units with their nested teams (read-only).
- Loading, empty (no organizations / no members / no structure), and error
  states, including a translated permission error.

## Deliberately out of scope (follow-ups)

- Structure **editing** (create/move units and teams). The endpoints exist
  (`manage_units` / `manage_teams`); this slice renders structure before
  offering edits, so the console does not imply editing that is not wired.
- Membership lifecycle actions (suspend / reactivate / deprovision) and
  manager assignment. Endpoints exist; the console shows status but does not
  yet drive these transitions.
- Audit views (`view_audit`). The console renders the organization audit trail
  (`GET /api/v1/organizations/{id}/audit-events`, NEX-124, ADR-019) in the
  **Audit log** tab, with server-side filters and paging.
- Audit **export** (`export_audit`). The **Audit log** tab offers an **Export
  CSV** button (NEX-128) that downloads the trail
  (`GET /api/v1/organizations/{id}/audit-events/export`, NEX-127) with the
  viewer's current filters applied. The button is shown only to a caller whose
  server-computed capabilities include `export_audit` — a distinct capability the
  server does **not** imply from `view_audit` — so an auditor who may read the
  trail never sees a control the server would refuse. When the trail exceeds the
  server's export cap the UI says the file is the *newest slice*, never
  presenting a truncated extract as complete.

## Verification

- Unit/component tests: `frontend/src/admin/*.test.tsx` against
  `FakeApiClient`, which mirrors the backend's role/capability rules and its
  403-vs-404 behaviour.
- End-to-end proof against a live backend: create an organization, invite a
  member, change a role, and confirm a non-member receives `404` and an
  administrator cannot mint an owner (`403`).
