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
  `listMembers`, `inviteMember`, `changeMemberRole` in
  `frontend/src/api/client.ts`.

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
- Member **invitation** (`manage_memberships`, NEX-133): an **Add member** form
  that adds a user who already has an account
  (`POST /api/v1/organizations/{id}/members`). It creates no account and sends no
  mail — the copy says so, because the endpoint adds an existing user. The role
  list is bounded by the caller's own rank (`assignableRoles`, mirroring the
  server's refusal to grant a role above your own), the manager list offers only
  active members of *this* organization (the server refuses a manager who is not
  one), and the candidate list excludes users already on the roster. A refusal is
  rendered once, beside the fields, and the form stays open with its input — it
  is deliberately not also raised as a console banner.
- The candidate list is **walked to the end, not sampled**. `GET /users` is paged
  and defaults to 20 accounts, which is smaller than a tenant's roster, so the
  form collects pages until the server's `total` is reached. A picker built from
  one request would have hidden every account past the 20th and then said "every
  user on the platform is already a member". The walk is capped at
  `INVITE_CANDIDATE_MAX_PAGES` (10 pages); when the cap is hit the form says the
  list is a capped prefix instead of claiming completeness. Both page bounds are
  deployment configuration (`DEFAULT_PAGE_SIZE` / `MAX_PAGE_SIZE`), so the walk
  asks for the 100-account window that the *default* deployment allows and then
  trusts the `meta.limit` the server reports; if the first page is refused as too
  large (400/422) it retries once without a window and stops asking for one. A
  picker that only worked at one configured maximum failed closed on any tenant
  that lowered it. Because `GET /users` is ordered by `(display_name, id)`, an
  account registered between two pages shifts the window and arrives twice: the
  walk keeps one entry per account and advances the offset by rows *consumed*, so
  a repeat cannot rewind it into stopping early while reporting the list as
  complete. A *deletion* ahead of the window still skips a successor — a limit of
  offset paging, not something the console can repair without a cursor.
- Structure view: units with their nested teams (read-only).
- Loading, empty (no organizations / no members / no structure), and error
  states, including a translated permission error.

## Delivered since the first slice

The first version of this console was read-only outside role editing. These
follow-ups have since been wired, each over endpoints that already existed:

- Structure **editing**: create units and teams (NEX-123, `manage_units` /
  `manage_teams`), and **rename** either one (NEX-134). Renaming changes only the
  display name: the slug is the stable handle other records resolve through, so
  the control offers no slug field and the server keeps the old one. The form
  refuses an unchanged or blank name client-side, so a stray click cannot burn a
  version bump, and a rejected rename keeps the typed value for retry.
- Membership lifecycle (suspend / reactivate / deprovision) and manager
  assignment (NEX-125), gated on `manage_memberships`.
- Member **external identity** links (NEX-132): list, link and unlink the IdP
  `(provider, subject)` pairs for a member. Reads need `manage_memberships`; a
  write additionally needs no rank gap against the target member.
- Team membership (NEX-131): a per-team roster with add and remove.

## Audit trail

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

## Deliberately out of scope (follow-ups)

- **Creating an account.** `POST /organizations/{id}/members` adds a user who
  already has an account; there is no sign-up route and no invitation email, so
  the console never offers "invite by email".
- **Member removal.** Offboarding is the terminal `deprovisioned` lifecycle
  state; no endpoint deletes a membership row.
- **Changing a team role in place.** The API has no endpoint for it; remove and
  re-add is the only path (NEX-131).

## Verification

- Unit/component tests: `frontend/src/admin/*.test.tsx` against
  `FakeApiClient`, which mirrors the backend's role/capability rules and its
  403-vs-404 behaviour.
- End-to-end proof against a live backend: create an organization, invite a
  member, change a role, and confirm a non-member receives `404` and an
  administrator cannot mint an owner (`403`).
