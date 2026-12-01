"""A rename must reach storage, not merely the unit of work's in-memory entity.

The API-level rename tests cannot prove this: the test database is one
``StaticPool`` connection shared by every session, so an uncommitted change is
visible to the next request's session — inside the same transaction. This test
gives the rename its own file-backed database and then reads the row through a
*second, independent engine*, which can only see committed data.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from notes_service.application.use_cases.authorization_policy import DefaultAuthorizationProvider
from notes_service.application.use_cases.organization import (
    CreateOrganization,
    CreateOrganizationUnit,
    CreateTeam,
    RenameOrganizationUnit,
    RenameTeam,
)
from notes_service.application.use_cases.organization_policy import (
    DefaultOrganizationAuthorizationProvider,
)
from notes_service.domain.identity.principal import Principal
from notes_service.domain.identity.value_objects import Email, UserId
from notes_service.infrastructure.db.base import Base
from notes_service.infrastructure.db.seed import DEMO_USERS, seed_demo_users
from notes_service.infrastructure.db.uow import SqlAlchemyUnitOfWork
from notes_service.infrastructure.security.clock import SystemClock

ALICE = UserId(DEMO_USERS[0].id)


@pytest.fixture
def file_database(tmp_path: Path) -> Iterator[tuple[Engine, str]]:
    """A file-backed SQLite database, so a second engine can read it."""
    url = f"sqlite:///{tmp_path / 'rename.db'}"
    engine = create_engine(url, future=True)
    Base.metadata.create_all(engine)
    with sessionmaker(bind=engine, expire_on_commit=False, future=True)() as session:
        seed_demo_users(session)
        session.commit()
    yield engine, url
    engine.dispose()


def principal() -> Principal:
    return Principal(
        user_id=ALICE,
        email=Email("alice@example.com"),
        display_name="Alice",
        provider="demo",
        subject=str(ALICE),
    )


def make(cls, session_factory: sessionmaker[Session]):  # type: ignore[no-untyped-def]
    return cls(
        uow_factory=lambda: SqlAlchemyUnitOfWork(session_factory),
        authorization=DefaultAuthorizationProvider(),
        organization_authorization=DefaultOrganizationAuthorizationProvider(),
        clock=SystemClock(),
    )


def read_name(url: str, table: str, slug: str) -> str:
    """Read one name through a brand-new engine: only committed rows are visible.

    Looked up by slug, which a rename must not touch, so the same row is found
    before and after and the name is the only value that can differ.
    """
    reader = create_engine(url, future=True)
    try:
        with reader.connect() as connection:
            row = connection.execute(
                text(f"SELECT name FROM {table} WHERE slug = :slug"), {"slug": slug}
            ).one_or_none()
    finally:
        reader.dispose()
    assert row is not None
    return str(row[0])


def test_unit_rename_is_committed(
    file_database: tuple[Engine, str],
) -> None:
    engine, url = file_database
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    org_id = (
        make(CreateOrganization, factory).run(principal(), name="Acme", slug="acme").organization.id
    )
    unit = make(CreateOrganizationUnit, factory).run(
        principal(), organization_id=org_id, name="Engineering", slug="engineering"
    )

    make(RenameOrganizationUnit, factory).run(
        principal(), organization_id=org_id, unit_id=unit.id, name="Product Engineering"
    )

    assert read_name(url, "organization_units", "engineering") == "Product Engineering"


def test_team_rename_is_committed(
    file_database: tuple[Engine, str],
) -> None:
    engine, url = file_database
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    org_id = (
        make(CreateOrganization, factory).run(principal(), name="Acme", slug="acme").organization.id
    )
    unit = make(CreateOrganizationUnit, factory).run(
        principal(), organization_id=org_id, name="Engineering", slug="engineering"
    )
    team = make(CreateTeam, factory).run(
        principal(), organization_id=org_id, unit_id=unit.id, name="Core", slug="core"
    )

    make(RenameTeam, factory).run(
        principal(), organization_id=org_id, team_id=team.id, name="Platform Core"
    )

    assert read_name(url, "teams", "core") == "Platform Core"
