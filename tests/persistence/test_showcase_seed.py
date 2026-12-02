"""Tests for the showcase dataset and its reset/seed path.

The showcase data is a *demo artifact*, so the properties worth testing are the
ones that would make a demo lie or a rebuild fail:

* it is deterministic for a given reference time, so a screenshot is
  reproducible;
* seeding twice adds nothing, and reset-then-seed restores exactly the same
  rows, so "run it again" is safe;
* every authored body survives the domain's HTML sanitiser unchanged, so what a
  demo viewer sees is what was written -- not a silently stripped version;
* the sharing graph is internally consistent: no owner holds a grant on their
  own note, every share target exists, and nobody stars a note they cannot read.

The authorization behaviour of the seeded graph is asserted over HTTP in
``tests/api/test_showcase_permissions.py``, because a domain-level check would
not prove the routes enforce it.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from notes_service.domain.notes.rich_text import sanitize_html
from notes_service.domain.notes.value_objects import PermissionLevel
from notes_service.infrastructure.db.models import (
    ExternalIdentityRow,
    FolderRow,
    NotePermissionRow,
    NoteRow,
    NoteStarRow,
    UserRow,
)
from notes_service.infrastructure.db.showcase_content import (
    SHOWCASE_FOLDERS,
    SHOWCASE_NOTES,
    SHOWCASE_USERS,
    build_showcase_dataset,
)
from notes_service.infrastructure.db.showcase_seed import (
    count_rows,
    reset_demo_data,
    row_delta,
    seed_showcase_data,
)

_REFERENCE = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
_LATER = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
#: The tables the showcase seed owns; what its report names.
_SHOWCASE_TABLES = ("users", "folders", "notes", "note_permissions", "note_stars")


def _count(session: Session, model: type) -> int:
    return session.execute(select(func.count()).select_from(model)).scalar_one()


class TestDataset:
    def test_roster_is_the_seven_personas(self) -> None:
        assert len(SHOWCASE_USERS) == 7
        assert [spec.display_name for spec in SHOWCASE_USERS] == [
            "Alex Morgan",
            "Sarah Chen",
            "Marcus Johnson",
            "Emily Rodriguez",
            "David Kim",
            "Olivia Parker",
            "James Wilson",
        ]
        # Stable ids are documented for curl examples; a change breaks the docs.
        assert SHOWCASE_USERS[0].id == "a1111111-1111-4111-8111-111111111111"
        assert len({spec.id for spec in SHOWCASE_USERS}) == 7
        assert len({spec.email for spec in SHOWCASE_USERS}) == 7

    def test_shape_is_the_documented_one(self) -> None:
        dataset = build_showcase_dataset(now=_REFERENCE)
        assert len(dataset.folders) == len(SHOWCASE_FOLDERS) == 26
        assert len(dataset.notes) == 36
        assert len(dataset.users) == 7
        # Seven notes are shared with nobody: the privacy rule is visible in the
        # demo rather than only documented.
        assert sum(1 for spec in SHOWCASE_NOTES if not spec.shares) == 7

    def test_a_naive_reference_time_is_read_as_utc(self) -> None:
        # `--now` takes whatever ISO-8601 string the operator types. A naive one
        # must not reach the database naive: the columns are timezone-aware, so
        # the session timezone would silently decide what "12:00" means.
        naive = datetime(2026, 12, 1, 12, 0)
        dataset = build_showcase_dataset(now=naive)
        assert all(note.created_at.tzinfo is not None for note in dataset.notes)
        assert all(note.updated_at.tzinfo is not None for note in dataset.notes)
        assert dataset.notes[0].created_at.utcoffset() == timedelta(0)
        # Same instants as the explicit-UTC reference, not shifted.
        explicit = build_showcase_dataset(now=_REFERENCE)
        assert [note.created_at for note in dataset.notes] == [
            note.created_at for note in explicit.notes
        ]

    def test_alex_owns_the_full_folder_structure(self) -> None:
        alex = next(spec for spec in SHOWCASE_USERS if spec.key == "alex")
        alex_folders = {name for owner, name in SHOWCASE_FOLDERS if owner == "alex"}
        assert alex_folders == {
            "Executive & Strategy",
            "Engineering",
            "Architecture",
            "Product Planning",
            "Security & Compliance",
            "Meeting Notes",
            "Research",
            "Personal Notes",
        }
        dataset = build_showcase_dataset(now=_REFERENCE)
        assert {str(f.name) for f in dataset.folders if str(f.owner_id) == alex.id} == alex_folders

    def test_build_is_deterministic(self) -> None:
        first = build_showcase_dataset(now=_REFERENCE)
        second = build_showcase_dataset(now=_REFERENCE)
        assert [str(n.id) for n in first.notes] == [str(n.id) for n in second.notes]
        assert [str(n.title) for n in first.notes] == [str(n.title) for n in second.notes]
        assert [str(n.content) for n in first.notes] == [str(n.content) for n in second.notes]
        assert [n.updated_at for n in first.notes] == [n.updated_at for n in second.notes]
        assert [str(p.id) for p in first.permissions] == [str(p.id) for p in second.permissions]

    def test_a_different_reference_shifts_timestamps_not_content(self) -> None:
        first = build_showcase_dataset(now=_REFERENCE)
        later = build_showcase_dataset(now=_LATER)
        assert [str(n.content) for n in first.notes] == [str(n.content) for n in later.notes]
        assert [n.created_at for n in first.notes] != [n.created_at for n in later.notes]

    def test_every_body_survives_sanitisation_unchanged(self) -> None:
        """A body the sanitiser rewrites is a body the demo does not show as written."""
        dataset = build_showcase_dataset(now=_REFERENCE)
        rewritten = [
            str(note.title)
            for note in dataset.notes
            if sanitize_html(str(note.content)) != str(note.content)
        ]
        assert rewritten == []

    def test_bodies_are_substantial(self) -> None:
        dataset = build_showcase_dataset(now=_REFERENCE)
        assert all(len(str(note.content)) >= 800 for note in dataset.notes)
        assert all("<h1>" in str(note.content) for note in dataset.notes)

    def test_ids_are_unique(self) -> None:
        dataset = build_showcase_dataset(now=_REFERENCE)
        assert len({str(n.id) for n in dataset.notes}) == len(dataset.notes)
        assert len({str(f.id) for f in dataset.folders}) == len(dataset.folders)
        pairs = [(str(p.note_id), str(p.user_id)) for p in dataset.permissions]
        assert len(pairs) == len(set(pairs))

    def test_sharing_graph_is_consistent(self) -> None:
        dataset = build_showcase_dataset(now=_REFERENCE)
        owners = {str(note.id): str(note.owner_id) for note in dataset.notes}
        user_ids = {str(user.id) for user in dataset.users}
        for permission in dataset.permissions:
            assert permission.user_id != owners[str(permission.note_id)]
            assert str(permission.user_id) in user_ids
            assert permission.level in (PermissionLevel.READ, PermissionLevel.WRITE)

    def test_nobody_stars_a_note_they_cannot_read(self) -> None:
        dataset = build_showcase_dataset(now=_REFERENCE)
        owners = {str(note.id): str(note.owner_id) for note in dataset.notes}
        readers: dict[str, set[str]] = {note_id: {owner} for note_id, owner in owners.items()}
        for permission in dataset.permissions:
            readers[str(permission.note_id)].add(str(permission.user_id))
        for star in dataset.stars:
            assert str(star.user_id) in readers[str(star.note_id)]

    def test_a_star_exists_on_a_note_the_starrer_does_not_own(self) -> None:
        """Personal stars across a share are the interesting case for the UI."""
        dataset = build_showcase_dataset(now=_REFERENCE)
        owners = {str(note.id): str(note.owner_id) for note in dataset.notes}
        assert any(owners[str(star.note_id)] != str(star.user_id) for star in dataset.stars)

    def test_notes_live_only_in_their_owners_folders(self) -> None:
        dataset = build_showcase_dataset(now=_REFERENCE)
        folder_owner = {str(folder.id): str(folder.owner_id) for folder in dataset.folders}
        for note in dataset.notes:
            if note.folder_id is not None:
                assert folder_owner[str(note.folder_id)] == str(note.owner_id)

    def test_timeline_spans_two_months_and_has_recent_activity(self) -> None:
        dataset = build_showcase_dataset(now=_REFERENCE)
        created = [note.created_at for note in dataset.notes]
        updated = [note.updated_at for note in dataset.notes]
        assert max(created) - min(created) >= timedelta(days=60)
        assert all(
            created_at <= updated_at <= _REFERENCE
            for created_at, updated_at in zip(created, updated, strict=False)
        )
        assert any((_REFERENCE - when).days <= 2 for when in updated)
        # Not every row was created at once: at least a dozen distinct days.
        assert len({when.date() for when in created}) >= 12

    def test_a_note_has_three_or_more_collaborators(self) -> None:
        dataset = build_showcase_dataset(now=_REFERENCE)
        counts: dict[str, int] = {}
        for permission in dataset.permissions:
            counts[str(permission.note_id)] = counts.get(str(permission.note_id), 0) + 1
        assert max(counts.values()) >= 3


class TestSeed:
    def test_seed_creates_the_documented_rows(self, session_factory: sessionmaker[Session]) -> None:
        with session_factory() as session:
            dataset = seed_showcase_data(session, now=_REFERENCE)
            session.commit()
            assert _count(session, UserRow) == 7
            assert _count(session, ExternalIdentityRow) == 7
            assert _count(session, FolderRow) == len(dataset.folders)
            assert _count(session, NoteRow) == 36
            assert _count(session, NotePermissionRow) == len(dataset.permissions)
            assert _count(session, NoteStarRow) == len(dataset.stars)

    def test_every_user_is_discoverable_through_the_demo_provider(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session:
            seed_showcase_data(session, now=_REFERENCE)
            session.commit()
            rows = session.execute(select(ExternalIdentityRow)).scalars().all()
            assert {row.provider for row in rows} == {"demo"}
            user_ids = {str(row.user_id) for row in rows}
            assert user_ids == {spec.id for spec in SHOWCASE_USERS}

    def test_seeding_is_idempotent(self, session_factory: sessionmaker[Session]) -> None:
        with session_factory() as session:
            seed_showcase_data(session, now=_REFERENCE)
            session.commit()
            first = (
                _count(session, UserRow),
                _count(session, NoteRow),
                _count(session, NotePermissionRow),
                _count(session, NoteStarRow),
            )
        with session_factory() as session:
            seed_showcase_data(session, now=_LATER)
            session.commit()
            assert (
                _count(session, UserRow),
                _count(session, NoteRow),
                _count(session, NotePermissionRow),
                _count(session, NoteStarRow),
            ) == first

    def test_reset_clears_every_application_table(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session:
            seed_showcase_data(session, now=_REFERENCE)
            session.commit()
            deleted = reset_demo_data(session)
            session.commit()
            assert deleted["notes"] == 36
            assert deleted["users"] == 7
            for model in (UserRow, NoteRow, FolderRow, NotePermissionRow, NoteStarRow):
                assert _count(session, model) == 0

    def test_reset_then_seed_reproduces_the_same_rows(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session:
            seed_showcase_data(session, now=_REFERENCE)
            session.commit()
            before = session.execute(select(NoteRow.id).order_by(NoteRow.id)).scalars().all()
            reset_demo_data(session)
            session.commit()
            seed_showcase_data(session, now=_REFERENCE)
            session.commit()
            after = session.execute(select(NoteRow.id).order_by(NoteRow.id)).scalars().all()
            assert before == after
            assert len(after) == 36

    def test_reset_keeps_the_schema_usable(self, session_factory: sessionmaker[Session]) -> None:
        with session_factory() as session:
            reset_demo_data(session)
            session.commit()
            # A query against a dropped table would raise; this proves rows were
            # deleted, not the schema.
            assert _count(session, NoteRow) == 0
            seed_showcase_data(session, now=_REFERENCE)
            session.commit()
            assert _count(session, NoteRow) == 36

    def test_reset_reports_zero_on_an_empty_database(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session:
            deleted = reset_demo_data(session)
            session.commit()
            assert sum(deleted.values()) == 0

    def test_seeded_ids_are_the_documented_ones(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session:
            seed_showcase_data(session, now=_REFERENCE)
            session.commit()
            ids = {str(row.id) for row in session.execute(select(UserRow)).scalars().all()}
            assert ids == {spec.id for spec in SHOWCASE_USERS}
            assert uuid.UUID(SHOWCASE_USERS[0].id) in {uuid.UUID(value) for value in ids}


class TestSeedReport:
    """What the seed says it wrote must be what it wrote.

    ``notes-service showcase`` used to print the *authored* dataset
    (``len(dataset.users)`` and friends) under the heading "seeded showcase
    dataset". Seeding is idempotent, so a second run inserted nothing and still
    reported seven users, 26 folders, 36 notes, 57 shares and 50 stars.
    """

    def test_a_first_seed_reports_the_documented_rows(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        dataset = build_showcase_dataset(now=_REFERENCE)
        with session_factory() as session:
            before = count_rows(session)
            seed_showcase_data(session, now=_REFERENCE)
            session.commit()
            written = row_delta(before, count_rows(session))

        assert written["users"] == len(SHOWCASE_USERS)
        assert written["folders"] == len(dataset.folders)
        assert written["notes"] == len(dataset.notes)
        assert written["note_permissions"] == len(dataset.permissions)
        assert written["note_stars"] == len(dataset.stars)

    def test_a_second_seed_reports_nothing_written(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session:
            seed_showcase_data(session, now=_REFERENCE)
            session.commit()

        with session_factory() as session:
            before = count_rows(session)
            seed_showcase_data(session, now=_LATER)
            session.commit()
            written = row_delta(before, count_rows(session))

        assert {name: written[name] for name in _SHOWCASE_TABLES} == dict.fromkeys(
            _SHOWCASE_TABLES, 0
        )

    def test_a_partial_seed_reports_only_the_missing_rows(
        self, session_factory: sessionmaker[Session]
    ) -> None:
        dataset = build_showcase_dataset(now=_REFERENCE)
        with session_factory() as session:
            seed_showcase_data(session, now=_REFERENCE)
            session.commit()
            session.execute(delete(NoteRow).where(NoteRow.id == dataset.notes[0].id))
            session.commit()

        with session_factory() as session:
            before = count_rows(session)
            seed_showcase_data(session, now=_LATER)
            session.commit()
            written = row_delta(before, count_rows(session))

        assert written["notes"] == 1
        assert written["users"] == 0
        assert written["folders"] == 0

    def test_the_delta_survives_a_table_missing_from_one_snapshot(self) -> None:
        assert row_delta({"notes": 3}, {"notes": 5, "users": 2}) == {
            "notes": 2,
            "users": 2,
        }
