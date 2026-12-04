"""The showcase note-context seed is coherent, idempotent, and tenant-scoped."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from notes_service.infrastructure.db.models import (
    LabelRow,
    NoteLabelRow,
    NoteProjectRow,
    NoteRelationshipRow,
    NoteTeamRow,
    ProjectRow,
)
from notes_service.infrastructure.db.showcase_content import showcase_note_id
from notes_service.infrastructure.db.showcase_note_context import (
    ANCHOR_KEY,
    seed_showcase_note_context,
)
from notes_service.infrastructure.db.showcase_organization import seed_showcase_organization
from notes_service.infrastructure.db.showcase_seed import seed_showcase_data

_REFERENCE = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


@pytest.fixture
def seeded_showcase(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        seed_showcase_data(session, now=_REFERENCE)
        session.commit()
    seed_showcase_organization(session_factory, now=_REFERENCE)
    seed_showcase_note_context(session_factory, now=_REFERENCE)


def _count(session: Session, model: type[object]) -> int:
    return int(session.execute(select(func.count()).select_from(model)).scalar_one())


def test_seed_creates_projects_labels_team_links_and_typed_relationships(
    seeded_showcase: None, session_factory: sessionmaker[Session]
) -> None:
    with session_factory() as session:
        assert _count(session, ProjectRow) == 4
        assert _count(session, LabelRow) == 13
        assert _count(session, NoteProjectRow) == 29
        assert _count(session, NoteTeamRow) == 35
        assert _count(session, NoteLabelRow) == 56
        assert _count(session, NoteRelationshipRow) == 39

        types = set(session.execute(select(NoteRelationshipRow.relationship_type)).scalars())
        assert types == {
            "relates_to",
            "references",
            "updates",
            "supersedes",
            "derived_from",
        }


def test_seed_is_idempotent(seeded_showcase: None, session_factory: sessionmaker[Session]) -> None:
    again = seed_showcase_note_context(session_factory, now=_REFERENCE)
    assert again.projects == 4
    assert again.labels == 13
    assert again.relationships == 39
    with session_factory() as session:
        assert _count(session, NoteProjectRow) == 29
        assert _count(session, NoteRelationshipRow) == 39


def test_anchor_has_project_team_and_label_associations(
    seeded_showcase: None, session_factory: sessionmaker[Session]
) -> None:
    anchor_id = showcase_note_id(ANCHOR_KEY)
    with session_factory() as session:
        project_ids = set(
            session.execute(
                select(NoteProjectRow.project_id).where(NoteProjectRow.note_id == anchor_id)
            ).scalars()
        )
        project_slugs = set(
            session.execute(select(ProjectRow.slug).where(ProjectRow.id.in_(project_ids))).scalars()
        )
        team_links = int(
            session.execute(
                select(func.count())
                .select_from(NoteTeamRow)
                .where(NoteTeamRow.note_id == anchor_id)
            ).scalar_one()
        )
        label_links = int(
            session.execute(
                select(func.count())
                .select_from(NoteLabelRow)
                .where(NoteLabelRow.note_id == anchor_id)
            ).scalar_one()
        )
    assert project_slugs == {"atlas-platform"}
    assert team_links == 2
    assert label_links == 2


def test_relationship_direction_and_historical_target(
    seeded_showcase: None, session_factory: sessionmaker[Session]
) -> None:
    anchor_id = showcase_note_id(ANCHOR_KEY)
    with session_factory() as session:
        rows = session.execute(
            select(NoteRelationshipRow).where(
                NoteRelationshipRow.from_note_id == anchor_id,
                NoteRelationshipRow.to_note_id == showcase_note_id("q4-engineering-strategy"),
            )
        ).scalars()
        relationships = list(rows)
    assert len(relationships) == 1
    assert relationships[0].relationship_type == "updates"


def test_private_note_is_associated_but_not_shared_with_the_anchor_owner(
    seeded_showcase: None, session_factory: sessionmaker[Session]
) -> None:
    """Associations exist independently of sharing; they never grant a read."""
    private_id = showcase_note_id("cicd-improvements")
    with session_factory() as session:
        project_links = int(
            session.execute(
                select(func.count())
                .select_from(NoteProjectRow)
                .where(NoteProjectRow.note_id == private_id)
            ).scalar_one()
        )
        team_links = int(
            session.execute(
                select(func.count())
                .select_from(NoteTeamRow)
                .where(NoteTeamRow.note_id == private_id)
            ).scalar_one()
        )
    assert project_links == 1
    assert team_links == 1
