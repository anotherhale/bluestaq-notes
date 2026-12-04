"""Database seeding for demo users and a realistic demo dataset.

Two levels of seeding are provided:

* :func:`seed_demo_users` — the demo *users* only. This is the stable, minimal
  primitive the test suite relies on for a known set of actors.
* :func:`seed_demo_data` — the users **plus** a full, realistic graph of folders,
  notes, sharing grants, and stars generated deterministically by
  :mod:`notes_service.infrastructure.db.demo_content`. This is what makes a
  freshly started service look like a real multi-team deployment.

Both are **idempotent**: users are matched by email and every generated row uses
a deterministic (``uuid5``) primary key, so running the seed twice is a no-op and
never duplicates data. Seeding is additive — it never deletes rows a user
created through the API.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session

from notes_service.application.ports.identity import DEMO_PROVIDER_NAME
from notes_service.domain.identity.entities import ExternalIdentity, User
from notes_service.domain.identity.value_objects import Email, UserId
from notes_service.infrastructure.db.agent_seed import seed_agent_specs
from notes_service.infrastructure.db.demo_agents import DEMO_AGENTS
from notes_service.infrastructure.db.demo_content import (
    DEMO_TEAMS,
    DEMO_USERS,
    DemoDataset,
    DemoTeam,
    DemoUserSpec,
    build_demo_dataset,
)
from notes_service.infrastructure.db.models import UserRow
from notes_service.infrastructure.db.organization_repositories import (
    SqlAlchemyOrganizationMembershipRepository,
    SqlAlchemyOrganizationRepository,
    SqlAlchemyOrganizationUnitRepository,
    SqlAlchemyTeamMembershipRepository,
    SqlAlchemyTeamRepository,
)
from notes_service.infrastructure.db.repositories import (
    SqlAlchemyExternalIdentityRepository,
    SqlAlchemyFolderRepository,
    SqlAlchemyNotePermissionRepository,
    SqlAlchemyNoteRepository,
    SqlAlchemyNoteStarRepository,
    SqlAlchemyTeamNotePermissionRepository,
    SqlAlchemyUserRepository,
)

DEMO_PROVIDER = DEMO_PROVIDER_NAME


def seed_demo_users(session: Session) -> list[User]:
    """Insert the demo users if absent and return the full set."""
    users_repo = SqlAlchemyUserRepository(session)
    identity_repo = SqlAlchemyExternalIdentityRepository(session)
    seeded: list[User] = []

    for spec in DEMO_USERS:
        user = users_repo.get_by_email(Email(spec.email))
        if user is None:
            user = User(
                id=UserId(spec.id),
                email=Email(spec.email),
                display_name=spec.display_name,
                status=spec.status,
            )
            users_repo.add(user)
            session.flush()
            identity_repo.add(
                ExternalIdentity.link(
                    user_id=user.id,
                    provider=DEMO_PROVIDER,
                    subject=str(user.id),
                )
            )
        seeded.append(user)

    session.flush()
    return seeded


def seed_demo_data(session: Session, *, now: datetime | None = None) -> DemoDataset:
    """Seed the demo users and their generated folders/notes/shares/stars.

    Returns the generated dataset. Idempotent: existing rows (matched by their
    deterministic primary key) are left untouched, so this is safe to run on
    every container start.
    """
    seed_demo_users(session)

    stamp = now or datetime.now(UTC)
    dataset = build_demo_dataset(now=stamp)

    folders_repo = SqlAlchemyFolderRepository(session)
    notes_repo = SqlAlchemyNoteRepository(session)
    permissions_repo = SqlAlchemyNotePermissionRepository(session)
    stars_repo = SqlAlchemyNoteStarRepository(session)
    organizations_repo = SqlAlchemyOrganizationRepository(session)
    units_repo = SqlAlchemyOrganizationUnitRepository(session)
    teams_repo = SqlAlchemyTeamRepository(session)
    organization_memberships_repo = SqlAlchemyOrganizationMembershipRepository(session)
    team_memberships_repo = SqlAlchemyTeamMembershipRepository(session)
    team_permissions_repo = SqlAlchemyTeamNotePermissionRepository(session)

    # The tenant structure must exist before a note can be bound to it or a
    # team grant can reference a team.
    if dataset.organization is not None and organizations_repo.get(dataset.organization.id) is None:
        organizations_repo.add(dataset.organization)
    if (
        dataset.organization_unit is not None
        and units_repo.get(dataset.organization_unit.id) is None
    ):
        units_repo.add(dataset.organization_unit)
    for team in dataset.teams:
        if teams_repo.get(team.id) is None:
            teams_repo.add(team)

    for folder in dataset.folders:
        if folders_repo.get(folder.id) is None:
            folders_repo.add(folder)

    for note in dataset.notes:
        existing = notes_repo.get(note.id)
        if existing is None:
            notes_repo.add(note)
            if note.organization_id is not None:
                notes_repo.save_organization(note)
        elif note.organization_id is not None and existing.organization_id != note.organization_id:
            # A team share binds the note to its tenant; the binding is not an
            # access grant. Rewrite only when it differs, so a re-seed does not
            # bump ``updated_at`` (and reorder "recently updated") every restart.
            notes_repo.save_organization(note)

    for membership in dataset.organization_memberships:
        if (
            organization_memberships_repo.get_for_user(
                membership.organization_id, UserId(membership.user_id)
            )
            is None
        ):
            organization_memberships_repo.add(membership)

    for team_membership in dataset.team_memberships:
        if (
            team_memberships_repo.get_for_user(
                team_membership.team_id, UserId(team_membership.user_id)
            )
            is None
        ):
            team_memberships_repo.add(team_membership)

    for permission in dataset.permissions:
        permissions_repo.upsert(permission)

    for team_permission in dataset.team_permissions:
        team_permissions_repo.upsert(team_permission)

    for star in dataset.stars:
        stars_repo.add(star.note_id, star.user_id)

    seed_agent_specs(session, DEMO_AGENTS, now=stamp)

    session.flush()
    return dataset


def clear_users(session: Session) -> None:
    """Remove all users (and, by cascade, their notes and permissions)."""
    session.query(UserRow).delete()


__all__ = [
    "DEMO_PROVIDER",
    "DEMO_TEAMS",
    "DEMO_USERS",
    "DemoDataset",
    "DemoTeam",
    "DemoUserSpec",
    "clear_users",
    "seed_demo_data",
    "seed_demo_users",
]
