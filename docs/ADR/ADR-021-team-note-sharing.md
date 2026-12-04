# ADR-021: Explicit team-level note sharing

- **Status:** Accepted for implementation
- **Date:** 2026-12-03
- **Related:** Issue [#83](https://github.com/anotherhale/bluestaq-notes/issues/83), ADR-002, ADR-004, ADR-008, ADR-011

## Context

Bluestaq Notes currently models a note permission as a direct grant to one user. The organization bounded context separately models teams and team memberships. A user's membership in a team, and a note's association with a team or project, must not implicitly grant access to note content.

The collaboration model needs an owner-controlled way to share a note with a team. Effective access must follow current membership state, not a snapshot of the team roster taken when the note was shared.

## Decision

Implement team sharing as a distinct grant type and persistence relation, separate from the existing direct-user `note_permissions` relation.

A team grant identifies the note, target team, READ or WRITE permission, granting user, and creation timestamp. The existing direct-user permission table and API contract remain unchanged. Do not convert it to a nullable `user_id` / `team_id` polymorphic table: retaining distinct relations preserves existing foreign-key, uniqueness, and query guarantees while making the principal type explicit in persistence.

### Grant creation and management

- Only the note owner may create, change, list, or revoke a team grant.
- A target team must exist, be active, and belong to the same organization as the note owner's active organization membership.
- A note must have an unambiguous tenant scope before it can be shared with a team. Notes without a qualifying organization context remain eligible for direct-user sharing only.
- A team grant is unique per `(note_id, team_id)`. Re-sharing updates the existing permission level rather than creating a duplicate.
- READ permits reading. WRITE permits reading and updating note content. Neither permits delete, move, or permission administration.
- Team lead, organization admin, and other administrative roles do not imply note-content access.

### Effective authorization

Evaluate team grants against authoritative current state for each request (or a cache with equivalent strict invalidation):

1. The grant exists for the note and one of the user's teams.
2. The team is active.
3. The team membership is active.
4. The user's organization membership for the team's organization is active.
5. The organization is operational.
6. The note and team belong to the same organization.

A suspended, deprovisioned, or removed member immediately loses team-derived access. Archiving the team or suspending/archiving the organization also removes effective access. Rejoining a team restores access only if the grant still exists and the other conditions hold.

Direct-user grants and ownership remain independent paths. The highest applicable READ/WRITE level wins, but team membership by itself never grants note access.

### Retrieval and agent context

The same effective-access predicate must govern single-note reads, list/search results, pagination totals, and Jev/agent context retrieval. Filtering must happen in the repository query before pagination and before content is assembled.

Unauthorized notes must not leak through titles, snippets, identifiers, relationship metadata, counts, search results, error differences, or agent context. Jev acts with the requesting principal's effective authority; it must not broaden access because it is an agent.

### Architecture

- Domain: represent team grants as an explicit note-sharing concept; keep team membership lifecycle rules in the organization bounded context.
- Application: owner-authorized share/update/list/revoke use cases coordinate notes and organization repositories through the Unit of Work.
- Ports: expose active team membership and team grant persistence through repository protocols.
- Infrastructure: implement SQLAlchemy persistence and indexed, tenant-scoped access queries.
- Presentation: add team-specific endpoints and response schemas without changing direct-user endpoints.
- Agent paths: reuse the same authorized note-list/read use cases; do not implement a parallel Jev permission check.

## Alternatives considered

### Polymorphic principal columns on `note_permissions`

Rejected for the first implementation. It would require making the current non-null user foreign key nullable, adding principal-type-dependent constraints, changing existing repository contracts, and widening the blast radius of a feature that can be represented cleanly by a separate relation.

### Expand team grants into per-user grants when sharing

Rejected. It snapshots membership, requires fan-out updates on every membership lifecycle change, creates revocation races, and loses the distinction between a direct grant and a team-derived grant.

### Treat team membership as implicit access

Rejected. It would expose private notes without the owner's explicit action and conflate organization administration with content authorization.

## Consequences

- Existing direct-user grants remain backward compatible and retain their database constraints.
- Team grants are evaluated dynamically, so membership and organization lifecycle changes take effect without ACL fan-out.
- The repository must provide an efficient, indexed path from active team memberships to accessible notes.
- All note retrieval and agent context paths must share the same access predicate; partial enforcement is not an acceptable release state.
- Migration rollback must remove only the new team-grant relation and must not alter existing direct-user grants.
