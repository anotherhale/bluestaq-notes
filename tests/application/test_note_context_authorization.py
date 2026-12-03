"""Tenant and ownership rules for organizing a note's context.

These exercise the use cases directly, because the P0 slice has no HTTP route for
creating associations: the seed is the only writer. The same rules a future
editor route must enforce are pinned here.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy.orm import Session, sessionmaker

from notes_service.application.errors import AccessDenied
from notes_service.bootstrap.config import DatabaseProvider, Environment, Settings
from notes_service.bootstrap.container import Container, build_container
from notes_service.domain.errors import InvariantViolation
from notes_service.domain.identity.principal import Principal
from notes_service.domain.identity.value_objects import Email, UserId
from notes_service.domain.notes.label import LabelId
from notes_service.domain.notes.relationship import RelationshipType
from notes_service.domain.notes.value_objects import PermissionLevel
from notes_service.infrastructure.db.models import OrganizationRow
from notes_service.infrastructure.db.showcase_content import SHOWCASE_USERS, showcase_note_id
from notes_service.infrastructure.db.showcase_note_context import (
    ANCHOR_KEY,
    seed_showcase_note_context,
)
from notes_service.infrastructure.db.showcase_organization import (
    ORGANIZATION_ID,
    seed_showcase_organization,
)
from notes_service.infrastructure.db.showcase_seed import seed_showcase_data

_REFERENCE = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
_IDS = {spec.key: spec.id for spec in SHOWCASE_USERS}


def _principal(key: str) -> Principal:
    user_id = UserId(_IDS[key])
    return Principal(
        user_id=user_id,
        email=Email(f"{key}@example.com"),
        display_name=key,
        provider="demo",
        subject=str(user_id),
    )


@pytest.fixture
def showcase(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        seed_showcase_data(session, now=_REFERENCE)
        session.commit()
    seed_showcase_organization(session_factory, now=_REFERENCE)
    seed_showcase_note_context(session_factory, now=_REFERENCE)


@pytest.fixture
def container(engine: object, showcase: None) -> Container:
    settings = Settings(
        **{  # type: ignore[arg-type]
            "_env_file": None,
            "environment": Environment.TESTING,
            "database_provider": DatabaseProvider.SQLITE,
            "database_url": "sqlite://",
            "auth_demo_enabled": True,
            "rate_limit_enabled": False,
            "log_json": False,
            "log_level": "WARNING",
        }
    )
    return build_container(settings, engine=engine)


def test_link_notes_refuses_a_target_whose_owner_shares_no_tenant(container: Container) -> None:
    alex = _principal("alex")
    james = _principal("james")
    anchor = container.create_note().run(alex, title="Anchor", content="<p>anchor</p>")
    foreign = container.create_note().run(james, title="Outside", content="<p>elsewhere</p>")
    # James is a showcase user but not a member of the showcase organization.
    container.share_note().run(
        james,
        note_id=foreign.id,
        target_user_id=alex.user_id,
        level=PermissionLevel.READ,
    )

    with pytest.raises(InvariantViolation):
        container.organize_note_context().link_notes(
            alex,
            from_note_id=anchor.id,
            to_note_id=foreign.id,
            relationship_type=RelationshipType.REFERENCES,
        )


def test_attach_project_refuses_a_project_from_another_tenant(container: Container) -> None:
    alex = _principal("alex")
    james = _principal("james")
    anchor = container.create_note().run(alex, title="Anchor", content="<p>anchor</p>")
    other_org = container.create_organization().run(james, name="Other Tenant", slug="other-tenant")
    project = container.organize_note_context().create_project(
        james,
        organization_id=other_org.organization.id,
        name="Other Project",
    )

    with pytest.raises(InvariantViolation):
        container.organize_note_context().attach_project(
            alex, note_id=anchor.id, project_id=project.id
        )


def test_suspended_organization_is_not_a_context_tenant(
    container: Container, session_factory: sessionmaker[Session]
) -> None:
    """An active membership row is not enough if the tenant itself is suspended."""
    with session_factory() as session:
        organization = session.get(OrganizationRow, uuid.UUID(ORGANIZATION_ID))
        assert organization is not None
        organization.status = "suspended"
        session.commit()

    view = container.get_note_context().run(
        _principal("alex"), note_id=showcase_note_id(ANCHOR_KEY)
    )

    assert view.projects == ()
    assert view.teams == ()
    assert view.labels == ()


def test_organize_is_owner_only_for_a_shared_note(container: Container) -> None:
    alex = _principal("alex")
    james = _principal("james")
    anchor = container.create_note().run(alex, title="Anchor", content="<p>anchor</p>")
    container.share_note().run(
        alex,
        note_id=anchor.id,
        target_user_id=james.user_id,
        level=PermissionLevel.WRITE,
    )

    # A WRITE collaborator can read the note, so the refusal is 403-like
    # (AccessDenied), not a 404 that hides the note's existence.
    with pytest.raises(AccessDenied):
        container.organize_note_context().attach_label(
            james, note_id=anchor.id, label_id=LabelId(str(uuid.uuid4()))
        )
