"""The multi-note demo over HTTP: associations, related notes, and Jev's context.

The tests run against the real container, the real authorization provider, and
the seeded showcase organization. They are deliberately negative-first: the
private ``cicd-improvements`` note and the readable-but-not-disclosable security
review must not appear in the judgment, whatever else the response says.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from notes_service.bootstrap.config import DatabaseProvider, Environment, Settings
from notes_service.infrastructure.db.models import (
    NoteLabelRow,
    NotePermissionRow,
    NoteProjectRow,
    NoteRelationshipRow,
    NoteTeamRow,
)
from notes_service.infrastructure.db.showcase_content import SHOWCASE_USERS, showcase_note_id
from notes_service.infrastructure.db.showcase_note_context import (
    ANCHOR_KEY,
    seed_showcase_note_context,
)
from notes_service.infrastructure.db.showcase_organization import seed_showcase_organization
from notes_service.infrastructure.db.showcase_seed import seed_showcase_data
from tests.conftest import auth_headers

_REFERENCE = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
_IDS = {spec.key: spec.id for spec in SHOWCASE_USERS}
_ANCHOR = str(showcase_note_id(ANCHOR_KEY))


def _settings(**overrides: object) -> Settings:
    base = {
        "_env_file": None,
        "environment": Environment.TESTING,
        "database_provider": DatabaseProvider.SQLITE,
        "database_url": "sqlite://",
        "auth_demo_enabled": True,
        "rate_limit_enabled": False,
        "log_json": False,
        "log_level": "WARNING",
        "decisioning_enabled": True,
        "decisioning_min_confidence": 0.5,
        "multi_note_context_enabled": True,
        "ask_judgment_scope": "excerpts",
    }
    base.update(overrides)
    return Settings(**base)  # type: ignore[arg-type]


@pytest.fixture
def showcase(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        seed_showcase_data(session, now=_REFERENCE)
        session.commit()
    seed_showcase_organization(session_factory, now=_REFERENCE)
    seed_showcase_note_context(session_factory, now=_REFERENCE)


@pytest.fixture
def make_client(
    engine: object,
    showcase: None,
    monkeypatch: pytest.MonkeyPatch,
):
    from notes_service.bootstrap import app as app_module
    from notes_service.bootstrap.container import build_container as real_build

    def _make(**overrides: object) -> TestClient:
        effective = _settings(**overrides)
        monkeypatch.setattr(
            app_module,
            "build_container",
            lambda _settings: real_build(effective, engine=engine),
        )
        return TestClient(app_module.create_app(effective))

    return _make


def _as(key: str) -> dict[str, str]:
    return auth_headers(_IDS[key])


def test_context_lists_projects_teams_labels_and_typed_relationships(
    make_client: object,
) -> None:
    with make_client() as client:  # type: ignore[operator]
        response = client.get(f"/api/v1/notes/{_ANCHOR}/context", headers=_as("alex"))
        assert response.status_code == 200, response.text
        body = response.json()

    assert [project["slug"] for project in body["projects"]] == ["atlas-platform"]
    assert {team["name"] for team in body["teams"]} == {
        "Platform Engineering",
        "Architecture & Infrastructure",
    }
    assert {label["slug"] for label in body["labels"]} == {"architecture", "decision"}

    by_title = {item["title"]: item for item in body["related"]}
    assert by_title["Q4 Engineering Strategy"]["relationship"] == "updates"
    assert by_title["Q4 Engineering Strategy"]["historical"] is True
    assert by_title["Q4 Engineering Strategy"]["direction"] == "outgoing"
    assert body["is_historical"] is False

    # Emily's note is readable by Alex (READ share) and related, but Alex does not
    # own it: it belongs in the note context and not in Jev's disclosure.
    security = by_title["Security Review — Authentication"]
    assert security["caller_permission"] == "read"


def test_context_hides_a_relationship_the_caller_cannot_read(make_client: object) -> None:
    """A private note's title must not leak through a relationship edge."""
    with make_client() as client:  # type: ignore[operator]
        response = client.get(f"/api/v1/notes/{_ANCHOR}/context", headers=_as("alex"))
        assert response.status_code == 200, response.text
        titles = {item["title"] for item in response.json()["related"]}
    assert "CI/CD Improvements" not in titles


def test_revoked_permission_is_respected_at_assembly_time(
    make_client: object, session_factory: sessionmaker[Session]
) -> None:
    security_id = uuid.UUID(str(showcase_note_id("security-review-authentication")))
    with session_factory() as session:
        session.query(NotePermissionRow).filter(
            NotePermissionRow.note_id == security_id,
            NotePermissionRow.user_id == uuid.UUID(_IDS["alex"]),
        ).delete()
        session.commit()

    with make_client() as client:  # type: ignore[operator]
        context = client.get(f"/api/v1/notes/{_ANCHOR}/context", headers=_as("alex"))
        review = client.post(
            f"/api/v1/decisioning/notes/{_ANCHOR}/review?question=sharing_risk_category",
            headers=_as("alex"),
        )
        assert context.status_code == 200, context.text
        assert review.status_code == 200, review.text

    assert "Security Review — Authentication" not in {
        item["title"] for item in context.json()["related"]
    }
    assert "Security Review — Authentication" not in {
        source["title"] for source in review.json()["sources"]
    }


def test_incoming_private_supersede_does_not_mark_the_anchor_historical(
    make_client: object, session_factory: sessionmaker[Session]
) -> None:
    """An inaccessible note's edge must not leak its existence through a flag."""
    private_id = uuid.UUID(str(showcase_note_id("cicd-improvements")))
    with session_factory() as session:
        session.add(
            NoteRelationshipRow(
                id=uuid.uuid4(),
                from_note_id=private_id,
                to_note_id=uuid.UUID(_ANCHOR),
                relationship_type="supersedes",
                created_by=uuid.UUID(_IDS["sarah"]),
                created_at=_REFERENCE,
            )
        )
        session.commit()

    with make_client() as client:  # type: ignore[operator]
        context = client.get(f"/api/v1/notes/{_ANCHOR}/context", headers=_as("alex"))
        review = client.post(
            f"/api/v1/decisioning/notes/{_ANCHOR}/review?question=sharing_risk_category",
            headers=_as("alex"),
        )
        assert context.status_code == 200, context.text
        assert review.status_code == 200, review.text

    assert context.json()["is_historical"] is False
    assert review.json()["anchor"]["historical"] is False
    assert "CI/CD Improvements" not in context.text
    assert "CI/CD Improvements" not in review.text


def test_project_team_label_and_relationship_associations_do_not_grant_read(
    make_client: object, session_factory: sessionmaker[Session]
) -> None:
    """Discovery metadata is never a read grant, even when all four point at a note."""
    private_id = uuid.UUID(str(showcase_note_id("cicd-improvements")))
    with session_factory() as session:
        for model in (NoteProjectRow, NoteTeamRow, NoteLabelRow):
            assert (
                session.execute(select(model).where(model.note_id == private_id)).first()
                is not None
            )
        assert (
            session.execute(
                select(NoteRelationshipRow).where(NoteRelationshipRow.from_note_id == private_id)
            ).first()
            is not None
        )

    with make_client() as client:  # type: ignore[operator]
        direct = client.get(f"/api/v1/notes/{private_id}", headers=_as("alex"))
        context = client.get(f"/api/v1/notes/{_ANCHOR}/context", headers=_as("alex"))

    assert direct.status_code == 404
    assert "CI/CD Improvements" not in context.text


def test_context_does_not_leak_organization_metadata_across_tenants(
    make_client: object, session_factory: sessionmaker[Session]
) -> None:
    """A collaborator who can read the note is not thereby in its tenant."""
    with session_factory() as session:
        session.add(
            NotePermissionRow(
                id=uuid.uuid4(),
                note_id=uuid.UUID(_ANCHOR),
                user_id=uuid.UUID(_IDS["james"]),
                permission="read",
                granted_by=uuid.UUID(_IDS["alex"]),
                created_at=_REFERENCE,
            )
        )
        session.commit()

    with make_client() as client:  # type: ignore[operator]
        response = client.get(f"/api/v1/notes/{_ANCHOR}/context", headers=_as("james"))
        assert response.status_code == 200, response.text
        body = response.json()

    assert body["projects"] == []
    assert body["teams"] == []
    assert body["labels"] == []


def test_context_is_404_for_an_unreadable_note(make_client: object) -> None:
    with make_client() as client:  # type: ignore[operator]
        response = client.get(f"/api/v1/notes/{_ANCHOR}/context", headers=_as("james"))
        assert response.status_code == 404


def test_jev_includes_multiple_authorized_sources_and_excludes_private_notes(
    make_client: object,
) -> None:
    with make_client() as client:  # type: ignore[operator]
        response = client.post(
            f"/api/v1/decisioning/notes/{_ANCHOR}/review?question=sharing_risk_category",
            headers=_as("alex"),
        )
        assert response.status_code == 200, response.text
        body = response.json()

    assert body["advisory_only"] is True
    assert body["multi_note"] is True
    assert body["provider_mode"] == "stub"
    assert body["provider_name"] == "stub"
    assert body["scope"] == "excerpts"
    assert body["anchor"]["note_id"] == _ANCHOR

    titles = {source["title"] for source in body["sources"]}
    assert len(titles) >= 2
    assert "Q4 Engineering Strategy" in titles
    assert "System Reliability Goals" in titles
    # Private (no share) and readable-but-not-disclosed must both be absent.
    assert "CI/CD Improvements" not in titles
    assert "Security Review — Authentication" not in titles

    # Every included source states at least one reason and a timestamp. The
    # aggregate budget shortens the last source's excerpt rather than dropping
    # it whole; under the old behavior the last source would be excluded.
    assert all(source["excerpt_included"] for source in body["sources"])
    last = body["sources"][-1]
    assert last["excerpt_included"] is True
    assert last["excerpt_truncated"] is True
    for source in body["sources"]:
        assert source["reasons"]
        assert source["updated_at"]
    assert body["context_truncated"] is True

    assert "CI/CD Improvements" not in body["state"]
    assert "Security Review — Authentication" not in body["state"]


def test_metadata_only_scope_sends_no_excerpt(make_client: object) -> None:
    with make_client(ask_judgment_scope="none") as client:  # type: ignore[operator]
        response = client.post(
            f"/api/v1/decisioning/notes/{_ANCHOR}/review?question=sharing_risk_category",
            headers=_as("alex"),
        )
        assert response.status_code == 200, response.text
        body = response.json()

    assert body["scope"] == "none"
    assert all(source["excerpt_included"] is False for source in body["sources"])
    assert "content_excerpt" not in body["state_fields"]
    assert not any(field.endswith("_excerpt") for field in body["state_fields"])


def test_disabled_multi_note_context_keeps_the_single_note_contract(
    make_client: object,
) -> None:
    with make_client(multi_note_context_enabled=False) as client:  # type: ignore[operator]
        response = client.post(
            f"/api/v1/decisioning/notes/{_ANCHOR}/review?question=sharing_risk_category",
            headers=_as("alex"),
        )
        assert response.status_code == 200, response.text
        body = response.json()

    assert body["multi_note"] is False
    assert body["anchor"] is None
    assert body["sources"] == []
    assert body["context_truncated"] is False


# -- the NEX-81 demo scenarios ----------------------------------------------

_SQUADRON_RUNBOOK_V2 = str(showcase_note_id("incident-response-runbook-v2"))


def test_the_architecture_anchor_related_set_is_pinned(make_client: object) -> None:
    with make_client() as client:  # type: ignore[operator]
        response = client.get(f"/api/v1/notes/{_ANCHOR}/context", headers=_as("alex"))
    assert response.status_code == 200, response.text
    related = {item["title"]: item for item in response.json()["related"]}
    assert set(related) == {
        "Production Release Checklist",
        "Weekly Leadership Sync",
        "Security Review — Authentication",
        "Observability Strategy",
        "Q4 Engineering Strategy",
        "Data Retention Policy",
        "System Reliability Goals",
        "Quarterly Goals",
    }
    assert related["Q4 Engineering Strategy"]["historical"] is True
    assert related["Security Review — Authentication"]["caller_permission"] == "read"
    assert "CI/CD Improvements" not in related


def test_the_squadron_runbook_context_shows_supersedes_and_derived_from(
    make_client: object,
) -> None:
    with make_client() as client:  # type: ignore[operator]
        response = client.get(f"/api/v1/notes/{_SQUADRON_RUNBOOK_V2}/context", headers=_as("sarah"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert {item["name"] for item in body["projects"]} == {"Squadron Operations"}
    assert {item["name"] for item in body["teams"]} == {"Squadron Operations"}
    assert {item["name"] for item in body["labels"]} == {"Incident", "Runbook"}
    related = {item["title"]: item for item in body["related"]}
    assert related["Incident Response Runbook — v1"]["relationship"] == "supersedes"
    assert related["Incident Response Runbook — v1"]["historical"] is True
    assert related["Incident Response Retrospective"]["relationship"] == "derived_from"
    assert related["Incident Response Retrospective"]["historical"] is False


def test_the_squadron_runbook_jev_includes_both_related_notes(
    make_client: object,
) -> None:
    with make_client() as client:  # type: ignore[operator]
        response = client.post(
            f"/api/v1/decisioning/notes/{_SQUADRON_RUNBOOK_V2}/review"
            "?question=sharing_risk_category",
            headers=_as("sarah"),
        )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["multi_note"] is True
    assert body["provider_mode"] == "stub"
    sources = {item["title"]: item for item in body["sources"]}
    assert set(sources) == {
        "Incident Response Runbook — v1",
        "Incident Response Retrospective",
    }
    assert sources["Incident Response Runbook — v1"]["historical"] is True
    assert sources["Incident Response Runbook — v1"]["excerpt_included"] is True
    assert sources["Incident Response Retrospective"]["excerpt_included"] is True


# -- the Atlas Platform release-readiness context ---------------------------

_ATLAS_ANCHOR = str(showcase_note_id("q4-release-readiness-review"))
_SECURITY_ASSESSMENT = str(showcase_note_id("security-control-assessment"))
_ATTACHMENT_SCOPE = str(showcase_note_id("attachment-scope-verification"))


def _related_by_title(client: TestClient, note_id: str, persona: str) -> dict[str, dict]:
    response = client.get(f"/api/v1/notes/{note_id}/context", headers=_as(persona))
    assert response.status_code == 200, response.text
    return {item["title"]: item for item in response.json()["related"]}


def test_atlas_q4_context_is_scoped_to_each_personas_authorized_relationships(
    make_client: object,
) -> None:
    with make_client() as client:  # type: ignore[operator]
        alex = _related_by_title(client, _ATLAS_ANCHOR, "alex")
        sarah = _related_by_title(client, _ATLAS_ANCHOR, "sarah")
        emily = _related_by_title(client, _ATLAS_ANCHOR, "emily")
        marcus = _related_by_title(client, _ATLAS_ANCHOR, "marcus")
        priya = _related_by_title(client, _ATLAS_ANCHOR, "priya")

    # The historical review is visible to Alex and marked historical, not current.
    assert alex["Historical Release Review"]["historical"] is True
    assert alex["Historical Release Review"]["relationship"] == "supersedes"
    assert alex["Historical Release Review"]["direction"] == "outgoing"
    assert alex["Data Retention Decision"]["caller_permission"] == "read"
    assert "Security Control Assessment" not in alex

    # Sarah owns the write result but is not on the security assessment's share
    # list, even though she is a member of the security team.
    assert sarah["Write Performance Test Results"]["caller_permission"] == "write"
    assert "Security Control Assessment" not in sarah
    assert "Identity Control Evidence" not in sarah
    assert "Data Retention Decision" not in sarah
    assert "Customer Impact Brief" not in sarah

    # Emily owns the security evidence and the retention decision; she cannot see
    # the write result or the customer brief.
    assert emily["Security Control Assessment"]["caller_permission"] == "write"
    assert emily["Data Retention Decision"]["caller_permission"] == "write"
    assert "Write Performance Test Results" not in emily
    assert "Customer Impact Brief" not in emily

    # Product sees the customer brief and the historical comparison.
    assert marcus["Customer Impact Brief"]["caller_permission"] == "write"
    assert marcus["Historical Release Review"]["historical"] is True
    assert "Security Control Assessment" not in marcus
    assert "Data Retention Decision" not in marcus
    assert "Write Performance Test Results" not in marcus

    # Operations owns the migration evidence and has an explicit READ on the
    # write result and the customer brief.
    assert priya["Legacy Store Migration Plan"]["caller_permission"] == "write"
    assert priya["Checksum Job Results"]["caller_permission"] == "write"
    assert priya["Write Performance Test Results"]["caller_permission"] == "read"
    assert priya["Customer Impact Brief"]["caller_permission"] == "read"
    assert "Security Control Assessment" not in priya
    assert "Data Retention Decision" not in priya


def test_atlas_jev_excludes_readable_but_not_disclosable_evidence(
    make_client: object,
) -> None:
    with make_client() as client:  # type: ignore[operator]
        response = client.post(
            f"/api/v1/decisioning/notes/{_ATLAS_ANCHOR}/review?question=sharing_risk_category",
            headers=_as("alex"),
        )
        assert response.status_code == 200, response.text
        body = response.json()

    assert body["multi_note"] is True
    titles = {source["title"] for source in body["sources"]}
    # Alex owns the anchor and the charter; those may be disclosed.
    assert "Atlas Platform — Project Charter" in titles
    # Readable but not owned: visible in context, absent from Jev's disclosure.
    assert "Data Retention Decision" not in titles
    assert "Write Performance Test Results" not in titles
    assert "Customer Impact Brief" not in titles
    # Unreadable: absent from both.
    assert "Security Control Assessment" not in titles
    assert "Identity Control Evidence" not in titles
    assert "Data Retention Decision" not in body["state"]
    assert "Security Control Assessment" not in body["state"]


def test_a_team_associated_private_note_is_not_readable_or_contextual(
    make_client: object,
) -> None:
    """Association discovers a candidate; the note-read policy still decides."""
    with make_client() as client:  # type: ignore[operator]
        sarah_read = client.get(f"/api/v1/notes/{_SECURITY_ASSESSMENT}", headers=_as("sarah"))
        sarah_context = client.get(
            f"/api/v1/notes/{_SECURITY_ASSESSMENT}/context", headers=_as("sarah")
        )
        emily_read = client.get(f"/api/v1/notes/{_SECURITY_ASSESSMENT}", headers=_as("emily"))

        david_read = client.get(f"/api/v1/notes/{_ATTACHMENT_SCOPE}", headers=_as("david"))
        david_context = client.get(
            f"/api/v1/notes/{_ATTACHMENT_SCOPE}/context", headers=_as("david")
        )
        priya_read = client.get(f"/api/v1/notes/{_ATTACHMENT_SCOPE}", headers=_as("priya"))

    assert sarah_read.status_code == 404
    assert sarah_context.status_code == 404
    assert emily_read.status_code == 200
    assert david_read.status_code == 404
    assert david_context.status_code == 404
    assert priya_read.status_code == 200
