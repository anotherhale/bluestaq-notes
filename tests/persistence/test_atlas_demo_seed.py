"""The Atlas Platform release-readiness corpus: the story's data invariants.

These assertions are deliberately about *authorization-relevant* data, not
prose: who owns each note, who was explicitly granted access, which team the
note is merely associated with, and which relationship makes an older note
historical. The API suites prove the routes enforce this; this suite proves the
seed itself cannot quietly grant access through an association.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from notes_service.infrastructure.db.models import (
    LabelRow,
    NoteLabelRow,
    NotePermissionRow,
    NoteProjectRow,
    NoteRelationshipRow,
    NoteRow,
    NoteTeamRow,
    ProjectRow,
    TeamMembershipRow,
    TeamRow,
)
from notes_service.infrastructure.db.showcase_content import showcase_note_id
from notes_service.infrastructure.db.showcase_note_context import seed_showcase_note_context
from notes_service.infrastructure.db.showcase_organization import seed_showcase_organization
from notes_service.infrastructure.db.showcase_seed import seed_showcase_data

_REFERENCE = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

ATLAS_NOTES: dict[str, tuple[str, str]] = {
    "atlas-project-charter": ("Atlas Platform — Project Charter", "alex"),
    "q4-release-readiness-review": ("Q4 Release Readiness Review", "alex"),
    "write-performance-test-results": ("Write Performance Test Results", "sarah"),
    "notes-list-performance-baseline": ("Notes List Performance Baseline", "david"),
    "legacy-store-migration-plan": ("Legacy Store Migration Plan", "priya"),
    "attachment-scope-verification": ("Attachment Scope Verification", "priya"),
    "checksum-job-results": ("Checksum Job Results", "david"),
    "thirty-day-read-only-signoff": ("30-Day Read-Only Sign-off", "emily"),
    "legacy-store-decommission-runbook": ("Legacy Store Decommission Runbook", "priya"),
    "observability-gap-assessment": ("Observability Gap Assessment", "david"),
    "security-control-assessment": ("Security Control Assessment", "emily"),
    "data-retention-decision": ("Data Retention Decision", "emily"),
    "customer-impact-brief": ("Customer Impact Brief", "marcus"),
    "atlas-architecture-decision-record": ("Atlas Architecture Decision Record", "sarah"),
    "migration-rehearsal-retrospective": ("Migration Rehearsal Retrospective", "priya"),
    "historical-release-review": ("Historical Release Review", "alex"),
    "release-open-questions": ("Release Open Questions", "olivia"),
    "identity-control-evidence": ("Identity Control Evidence", "emily"),
}


@pytest.fixture
def seeded(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        seed_showcase_data(session, now=_REFERENCE)
        session.commit()
    seed_showcase_organization(session_factory, now=_REFERENCE)
    seed_showcase_note_context(session_factory, now=_REFERENCE)


def _note(session: Session, key: str) -> NoteRow:
    return session.execute(
        select(NoteRow).where(NoteRow.id == uuid.UUID(str(showcase_note_id(key))))
    ).scalar_one()


def _permissions(session: Session, key: str) -> dict[str, str]:
    note_id = uuid.UUID(str(showcase_note_id(key)))
    rows = session.execute(
        select(NotePermissionRow).where(NotePermissionRow.note_id == note_id)
    ).scalars()
    return {str(row.user_id): str(row.permission) for row in rows}


def _projects(session: Session, key: str) -> set[str]:
    note_id = uuid.UUID(str(showcase_note_id(key)))
    return set(
        session.execute(
            select(ProjectRow.slug)
            .join(NoteProjectRow, NoteProjectRow.project_id == ProjectRow.id)
            .where(NoteProjectRow.note_id == note_id)
        ).scalars()
    )


def _teams(session: Session, key: str) -> set[str]:
    note_id = uuid.UUID(str(showcase_note_id(key)))
    return set(
        session.execute(
            select(TeamRow.slug)
            .join(NoteTeamRow, NoteTeamRow.team_id == TeamRow.id)
            .where(NoteTeamRow.note_id == note_id)
        ).scalars()
    )


def _labels(session: Session, key: str) -> set[str]:
    note_id = uuid.UUID(str(showcase_note_id(key)))
    return set(
        session.execute(
            select(LabelRow.slug)
            .join(NoteLabelRow, NoteLabelRow.label_id == LabelRow.id)
            .where(NoteLabelRow.note_id == note_id)
        ).scalars()
    )


def _edges(session: Session, from_key: str, edge: str, to_key: str) -> int:
    return int(
        session.execute(
            select(func.count())
            .select_from(NoteRelationshipRow)
            .where(
                NoteRelationshipRow.from_note_id == uuid.UUID(str(showcase_note_id(from_key))),
                NoteRelationshipRow.to_note_id == uuid.UUID(str(showcase_note_id(to_key))),
                NoteRelationshipRow.relationship_type == edge,
            )
        ).scalar_one()
    )


class TestAtlasCorpus:
    def test_every_note_has_the_documented_title_and_owner(
        self, seeded: None, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session:
            for key, (title, owner_key) in ATLAS_NOTES.items():
                note = _note(session, key)
                assert str(note.title) == title
                assert (
                    str(note.owner_id)
                    == {
                        "alex": "a1111111-1111-4111-8111-111111111111",
                        "sarah": "a2222222-2222-4222-8222-222222222222",
                        "marcus": "a3333333-3333-4333-8333-333333333333",
                        "emily": "a4444444-4444-4444-8444-444444444444",
                        "david": "a5555555-5555-4555-8555-555555555555",
                        "olivia": "a6666666-6666-4666-8666-666666666666",
                        "priya": "a8888888-8888-4888-8888-888888888888",
                    }[owner_key]
                )

    def test_shares_are_explicit_and_private_notes_have_none(
        self, seeded: None, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session:
            q4 = _permissions(session, "q4-release-readiness-review")
            assert q4 == {
                "a2222222-2222-4222-8222-222222222222": "read",
                "a3333333-3333-4333-8333-333333333333": "read",
                "a4444444-4444-4444-8444-444444444444": "read",
                "a6666666-6666-4666-8666-666666666666": "read",
                "a8888888-8888-4888-8888-888888888888": "read",
            }
            # Security's working notes are private even though the notes are
            # associated with the security team.
            assert _permissions(session, "security-control-assessment") == {}
            assert _permissions(session, "identity-control-evidence") == {}
            # Readable by the chair, but not owned by him: the Jev disclosure
            # test relies on this exact grant.
            assert _permissions(session, "data-retention-decision") == {
                "a1111111-1111-4111-8111-111111111111": "read"
            }
            # The two WRITE grants the acceptance walkthrough exercises.
            assert (
                _permissions(session, "checksum-job-results")[
                    "a8888888-8888-4888-8888-888888888888"
                ]
                == "write"
            )
            assert (
                _permissions(session, "notes-list-performance-baseline")[
                    "a2222222-2222-4222-8222-222222222222"
                ]
                == "write"
            )

    def test_notes_are_associated_with_the_story_graph(
        self, seeded: None, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session:
            assert _projects(session, "q4-release-readiness-review") == {"atlas-platform"}
            assert _teams(session, "q4-release-readiness-review") == {
                "executive-leadership",
                "platform-engineering",
                "product-management",
                "security-compliance",
                "operations",
            }
            assert _labels(session, "q4-release-readiness-review") == {"release", "risk"}

            assert _projects(session, "attachment-scope-verification") == {"legacy-data-migration"}
            assert _teams(session, "attachment-scope-verification") == {"operations"}
            assert _labels(session, "attachment-scope-verification") == {
                "migration",
                "risk",
            }

            assert _teams(session, "security-control-assessment") == {"security-compliance"}
            assert _labels(session, "security-control-assessment") == {"security", "risk"}
            assert _labels(session, "customer-impact-brief") == {"customer", "release"}

    def test_relationships_preserve_history_and_provenance(
        self, seeded: None, session_factory: sessionmaker[Session]
    ) -> None:
        with session_factory() as session:
            assert (
                _edges(
                    session,
                    "q4-release-readiness-review",
                    "supersedes",
                    "historical-release-review",
                )
                == 1
            )
            for target in (
                "write-performance-test-results",
                "legacy-store-migration-plan",
                "attachment-scope-verification",
                "checksum-job-results",
                "observability-gap-assessment",
                "data-retention-decision",
                "customer-impact-brief",
                "atlas-architecture-decision-record",
                "release-open-questions",
            ):
                assert _edges(session, "q4-release-readiness-review", "references", target) == 1, (
                    target
                )
            assert (
                _edges(
                    session,
                    "write-performance-test-results",
                    "updates",
                    "performance-testing-results",
                )
                == 1
            )
            assert (
                _edges(
                    session,
                    "legacy-store-migration-plan",
                    "references",
                    "attachment-scope-verification",
                )
                == 1
            )
            assert (
                _edges(
                    session,
                    "legacy-store-decommission-runbook",
                    "derived_from",
                    "legacy-store-migration-plan",
                )
                == 1
            )
            assert (
                _edges(
                    session,
                    "migration-rehearsal-retrospective",
                    "derived_from",
                    "legacy-store-decommission-runbook",
                )
                == 1
            )
            assert (
                _edges(
                    session,
                    "security-control-assessment",
                    "references",
                    "q4-release-readiness-review",
                )
                == 1
            )
            assert (
                _edges(
                    session,
                    "data-retention-decision",
                    "supersedes",
                    "data-retention-policy",
                )
                == 1
            )

    def test_team_membership_and_association_do_not_create_a_permission(
        self, seeded: None, session_factory: sessionmaker[Session]
    ) -> None:
        """The probe the audit needs: discovery exists, authorization does not."""
        security_team = uuid.UUID("d0000000-0000-4000-8000-000000000004")
        operations_team = uuid.UUID("d0000000-0000-4000-8000-000000000008")
        sarah = uuid.UUID("a2222222-2222-4222-8222-222222222222")
        david = uuid.UUID("a5555555-5555-4555-8555-555555555555")

        with session_factory() as session:
            assert (
                session.execute(
                    select(TeamMembershipRow).where(
                        TeamMembershipRow.team_id == security_team,
                        TeamMembershipRow.user_id == sarah,
                    )
                ).scalar_one_or_none()
                is not None
            )
            assert (
                session.execute(
                    select(TeamMembershipRow).where(
                        TeamMembershipRow.team_id == operations_team,
                        TeamMembershipRow.user_id == david,
                    )
                ).scalar_one_or_none()
                is not None
            )
            assert _teams(session, "security-control-assessment") == {"security-compliance"}
            assert _teams(session, "attachment-scope-verification") == {"operations"}
            assert sarah not in {
                uuid.UUID(value) for value in _permissions(session, "security-control-assessment")
            }
            assert david not in {
                uuid.UUID(value) for value in _permissions(session, "attachment-scope-verification")
            }

    def test_the_corpus_is_idempotent_and_keeps_the_q4_timestamp(
        self, seeded: None, session_factory: sessionmaker[Session]
    ) -> None:
        q4 = uuid.UUID(str(showcase_note_id("q4-release-readiness-review")))
        with session_factory() as session:
            before = session.execute(
                select(NoteRow.updated_at).where(NoteRow.id == q4)
            ).scalar_one()
            counts_before = {
                "notes": int(
                    session.execute(select(func.count()).select_from(NoteRow)).scalar_one()
                ),
                "relationships": int(
                    session.execute(
                        select(func.count()).select_from(NoteRelationshipRow)
                    ).scalar_one()
                ),
            }

        with session_factory() as session:
            seed_showcase_data(session, now=_REFERENCE)
            session.commit()
        seed_showcase_organization(session_factory, now=_REFERENCE)
        seed_showcase_note_context(session_factory, now=_REFERENCE)

        with session_factory() as session:
            assert (
                session.execute(select(NoteRow.updated_at).where(NoteRow.id == q4)).scalar_one()
                == before
            )
            assert (
                int(session.execute(select(func.count()).select_from(NoteRow)).scalar_one())
                == counts_before["notes"]
            )
            assert (
                int(
                    session.execute(
                        select(func.count()).select_from(NoteRelationshipRow)
                    ).scalar_one()
                )
                == counts_before["relationships"]
            )
