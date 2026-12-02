"""Reset and seed the showcase demo dataset.

Two operations, deliberately separate:

* :func:`reset_demo_data` removes every row from every application table. It is
  schema-driven (``Base.metadata.sorted_tables``, reversed) rather than a
  hand-written delete list, so a table added later is covered without anybody
  remembering to add it. Schema, migrations and configuration are untouched:
  this deletes *rows*, never DDL, and never the ``alembic_version`` table (which
  is not part of the metadata).
* :func:`seed_showcase_data` writes the dataset from
  :mod:`notes_service.infrastructure.db.showcase_content` through the same
  repositories the product uses, so the sanitisation and sharing invariants
  apply exactly as they do for an API write.

Both are **idempotent**. Seeding matches rows by their deterministic ids and
skips what already exists; resetting a freshly reset database is a no-op. That
combination is what makes "run it again" safe, which is the only property that
matters for a demo that gets rebuilt.

The destructive operation is guarded at the CLI, not here: this module is also
what the tests drive, and a test wants to reset an in-memory database without
pretending to be a development environment.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import CursorResult, delete, func, select, update
from sqlalchemy.orm import Session

from notes_service.application.ports.identity import DEMO_PROVIDER_NAME
from notes_service.domain.identity.entities import ExternalIdentity
from notes_service.infrastructure.db.base import Base
from notes_service.infrastructure.db.repositories import (
    SqlAlchemyExternalIdentityRepository,
    SqlAlchemyFolderRepository,
    SqlAlchemyNotePermissionRepository,
    SqlAlchemyNoteRepository,
    SqlAlchemyNoteStarRepository,
    SqlAlchemyUserRepository,
)
from notes_service.infrastructure.db.showcase_content import (
    ShowcaseDataset,
    build_showcase_dataset,
)

DEMO_PROVIDER = DEMO_PROVIDER_NAME


def reset_demo_data(session: Session) -> dict[str, int]:
    """Delete every row in every application table; return the per-table counts.

    Tables are cleared child-first (the reverse of SQLAlchemy's dependency
    order), so foreign keys are satisfied without disabling enforcement.

    A *self*-referential table needs one more step. ``organization_units``
    (``parent_id``) and ``teams`` (``parent_team_id``) point at themselves, and
    a single ``DELETE`` over such a table can remove a parent before its child,
    which fails the constraint mid-statement. Nulling the self-reference first
    breaks the cycle, so the delete order inside the table no longer matters.
    """
    deleted: dict[str, int] = {}
    for table in reversed(Base.metadata.sorted_tables):
        for foreign_key in table.foreign_keys:
            if foreign_key.column.table is table and foreign_key.parent.nullable:
                session.execute(update(table).values({foreign_key.parent.name: None}))
        result = cast(CursorResult[Any], session.execute(delete(table)))
        deleted[table.name] = int(result.rowcount or 0)
    session.flush()
    return deleted


def seed_showcase_data(session: Session, *, now: datetime | None = None) -> ShowcaseDataset:
    """Insert the showcase users, folders, notes, shares and stars.

    Idempotent: a user is matched by id, a folder/note/permission/star by its
    deterministic key. Existing rows are left alone rather than updated, so this
    never overwrites something a demo operator created by hand.
    """
    dataset = build_showcase_dataset(now=now or datetime.now(UTC))

    users_repo = SqlAlchemyUserRepository(session)
    identity_repo = SqlAlchemyExternalIdentityRepository(session)
    for user in dataset.users:
        if users_repo.get(user.id) is None:
            users_repo.add(user)
            session.flush()
            identity_repo.add(
                ExternalIdentity.link(
                    user_id=user.id,
                    provider=DEMO_PROVIDER,
                    subject=str(user.id),
                )
            )

    folders_repo = SqlAlchemyFolderRepository(session)
    for folder in dataset.folders:
        if folders_repo.get(folder.id) is None:
            folders_repo.add(folder)

    notes_repo = SqlAlchemyNoteRepository(session)
    for note in dataset.notes:
        if notes_repo.get(note.id) is None:
            notes_repo.add(note)

    permissions_repo = SqlAlchemyNotePermissionRepository(session)
    for permission in dataset.permissions:
        permissions_repo.upsert(permission)

    # Stars carry no visible timestamp and the repository owns the row shape, so
    # they are written through it and stamped with the seed time.
    stars_repo = SqlAlchemyNoteStarRepository(session)
    for star in dataset.stars:
        stars_repo.add(star.note_id, star.user_id)

    session.flush()
    return dataset


#: The tables the showcase dataset owns, in the order its report names them.
SHOWCASE_TABLES = ("users", "folders", "notes", "note_permissions", "note_stars")


def count_rows(session: Session) -> dict[str, int]:
    """Count the rows in every application table, keyed by table name.

    The counterpart to :func:`reset_demo_data`. Diffing two snapshots with
    :func:`row_delta` reports what a seed *wrote*, rather than what its dataset
    says it would write: seeding is idempotent, so a second run inserts nothing
    while the authored dataset still describes a full one.

    The delta is only meaningful while nothing else writes: this is a
    development-only command, and a concurrent writer would land in the
    difference.
    """
    return {
        table.name: int(session.execute(select(func.count()).select_from(table)).scalar_one())
        for table in Base.metadata.sorted_tables
    }


def row_delta(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    """Rows added between two :func:`count_rows` snapshots.

    A table present in only one snapshot counts its whole total, so a caller
    cannot silently lose a table by handing in mismatched dictionaries.
    """
    return {name: after.get(name, 0) - before.get(name, 0) for name in set(before) | set(after)}


__all__ = [
    "SHOWCASE_TABLES",
    "count_rows",
    "reset_demo_data",
    "row_delta",
    "seed_showcase_data",
]
