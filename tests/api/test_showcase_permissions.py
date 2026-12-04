"""The seeded showcase graph, exercised through the real routes.

A dataset test can prove the *data* is consistent. It cannot prove the routes
enforce it, and the demo's whole point is that the permission story is real. So
these tests seed the showcase data into the test database and then act as the
personas over HTTP:

* the owner reads and writes their own note, and sees their own star;
* a READ collaborator reads it, cannot update it (403, not 404 -- they can see
  it exists), and cannot manage its sharing;
* a WRITE collaborator can update it, but still cannot manage sharing or move
  it into a folder;
* an unrelated user gets 404 for a note shared with somebody else;
* a private note is invisible to everybody but its owner;
* a star set by a collaborator is theirs alone: the owner does not see it;
* revoking a grant removes access immediately.

Every identity here comes from the showcase roster, so a demo failure and a
regression fail the same test.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from notes_service.infrastructure.db.showcase_content import SHOWCASE_USERS
from notes_service.infrastructure.db.showcase_seed import seed_showcase_data
from tests.conftest import auth_headers

_REFERENCE = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

IDS = {spec.key: spec.id for spec in SHOWCASE_USERS}
NAMES = {spec.key: spec.display_name for spec in SHOWCASE_USERS}


def _note_id(title: str, session_factory: sessionmaker[Session]) -> str:
    from sqlalchemy import select

    from notes_service.infrastructure.db.models import NoteRow

    with session_factory() as session:
        row = session.execute(select(NoteRow).where(NoteRow.title == title)).scalar_one()
        return str(row.id)


@pytest.fixture
def showcase(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        seed_showcase_data(session, now=_REFERENCE)
        session.commit()


def _as(key: str) -> dict[str, str]:
    return auth_headers(IDS[key])


class TestOwner:
    def test_owner_reads_their_note(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        note_id = _note_id("Platform Architecture Overview", session_factory)
        response = client.get(f"/api/v1/notes/{note_id}", headers=_as("alex"))
        assert response.status_code == 200
        body = response.json()
        assert body["title"] == "Platform Architecture Overview"
        assert body["caller_permission"] == "write"
        assert body["is_starred"] is True
        assert body["folder_id"] is not None

    def test_owner_can_manage_sharing(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        note_id = _note_id("Platform Architecture Overview", session_factory)
        response = client.get(f"/api/v1/notes/{note_id}/permissions", headers=_as("alex"))
        assert response.status_code == 200
        granted = {item["user_id"] for item in response.json()["items"]}
        assert granted == {IDS["sarah"], IDS["david"], IDS["emily"]}


class TestReadCollaborator:
    def test_reads_the_shared_note(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        note_id = _note_id("Platform Architecture Overview", session_factory)
        response = client.get(f"/api/v1/notes/{note_id}", headers=_as("david"))
        assert response.status_code == 200
        assert response.json()["caller_permission"] == "read"

    def test_cannot_update_it(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        note_id = _note_id("Platform Architecture Overview", session_factory)
        current = client.get(f"/api/v1/notes/{note_id}", headers=_as("david")).json()
        response = client.put(
            f"/api/v1/notes/{note_id}",
            headers=_as("david"),
            json={"title": "hijacked", "content": "<p>x</p>", "version": current["version"]},
        )
        assert response.status_code == 403
        # The refusal is a refusal, not a silent write.
        after = client.get(f"/api/v1/notes/{note_id}", headers=_as("alex")).json()
        assert after["title"] == "Platform Architecture Overview"

    def test_cannot_manage_sharing(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        note_id = _note_id("Platform Architecture Overview", session_factory)
        response = client.post(
            f"/api/v1/notes/{note_id}/permissions",
            headers=_as("david"),
            json={"user_id": IDS["james"], "permission": "write"},
        )
        assert response.status_code == 403

    def test_cannot_move_it_into_a_folder(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        note_id = _note_id("Platform Architecture Overview", session_factory)
        response = client.patch(
            f"/api/v1/notes/{note_id}/folder",
            headers=_as("david"),
            json={"folder_id": None},
        )
        assert response.status_code == 403


class TestWriteCollaborator:
    def test_can_update_the_note(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        note_id = _note_id("Sprint 24 Planning", session_factory)
        current = client.get(f"/api/v1/notes/{note_id}", headers=_as("david")).json()
        response = client.put(
            f"/api/v1/notes/{note_id}",
            headers=_as("david"),
            json={
                "title": "Sprint 24 Planning",
                "content": "<p>Updated by a WRITE collaborator.</p>",
                "version": current["version"],
            },
        )
        assert response.status_code == 200
        assert response.json()["version"] == current["version"] + 1
        assert response.json()["caller_permission"] == "write"
        owner_view = client.get(f"/api/v1/notes/{note_id}", headers=_as("marcus")).json()
        assert "Updated by a WRITE collaborator" in owner_view["content"]

    def test_still_cannot_manage_sharing(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        note_id = _note_id("Sprint 24 Planning", session_factory)
        response = client.delete(
            f"/api/v1/notes/{note_id}/permissions/{IDS['sarah']}", headers=_as("david")
        )
        assert response.status_code == 403

    def test_still_cannot_delete_the_note(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        note_id = _note_id("Sprint 24 Planning", session_factory)
        response = client.delete(f"/api/v1/notes/{note_id}", headers=_as("david"))
        assert response.status_code == 403
        assert client.get(f"/api/v1/notes/{note_id}", headers=_as("marcus")).status_code == 200


class TestOutsider:
    def test_unshared_note_is_absent_not_forbidden(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        # Sarah shares API Versioning Strategy with Olivia and David, not Marcus.
        note_id = _note_id("API Versioning Strategy", session_factory)
        response = client.get(f"/api/v1/notes/{note_id}", headers=_as("marcus"))
        assert response.status_code == 404

    def test_private_note_is_absent_to_everybody_else(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        note_id = _note_id("Quarterly Goals", session_factory)
        assert client.get(f"/api/v1/notes/{note_id}", headers=_as("alex")).status_code == 200
        for key in ("sarah", "marcus", "emily", "david", "olivia", "james"):
            assert client.get(f"/api/v1/notes/{note_id}", headers=_as(key)).status_code == 404


class TestPersonalStars:
    def test_a_collaborators_star_is_their_own(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        # David starred the shared architecture overview; Alex owns it and did too.
        note_id = _note_id("Platform Architecture Overview", session_factory)
        assert client.get(f"/api/v1/notes/{note_id}", headers=_as("david")).json()["is_starred"]
        # Sarah holds WRITE and never starred it.
        assert not client.get(f"/api/v1/notes/{note_id}", headers=_as("sarah")).json()["is_starred"]

    def test_the_starred_view_uses_the_callers_own_star(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        # Sarah starred Alex's "System Reliability Goals"; Alex did not. This is
        # the case the sibling test above cannot see: it uses a note starred by
        # *both* people, where a caller-scoped and an any-star implementation
        # agree. The starred *view* is a separate code path (a SQL filter), so
        # this pins that one too.
        note_id = _note_id("System Reliability Goals", session_factory)
        assert client.get(f"/api/v1/notes/{note_id}", headers=_as("sarah")).json()["is_starred"]
        assert not client.get(f"/api/v1/notes/{note_id}", headers=_as("alex")).json()["is_starred"]
        owner_starred = client.get(
            "/api/v1/notes?starred=true&limit=50", headers=_as("alex")
        ).json()
        assert "System Reliability Goals" not in {item["title"] for item in owner_starred["items"]}

    def test_starred_view_contains_a_note_the_caller_does_not_own(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        response = client.get("/api/v1/notes?starred=true&limit=50", headers=_as("james"))
        assert response.status_code == 200
        titles = {item["title"] for item in response.json()["items"]}
        assert "Production Release Checklist" in titles
        assert "Weekly Status — External Delivery" in titles


class TestViewsAndFolders:
    def test_owned_view_excludes_shared_notes(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        response = client.get("/api/v1/notes?view=owned&limit=50", headers=_as("james"))
        titles = {item["title"] for item in response.json()["items"]}
        assert titles == {
            "OAuth Integration Notes — Partner",
            "Weekly Status — External Delivery",
        }

    def test_shared_view_is_not_empty_for_an_external_collaborator(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        response = client.get("/api/v1/notes?view=shared&limit=50", headers=_as("james"))
        assert response.status_code == 200
        titles = {item["title"] for item in response.json()["items"]}
        assert titles == {
            "Production Release Checklist",
            "Developer Onboarding",
            "Deployment Validation Checklist",
        }

    def test_folder_contents_match_the_dataset(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        folders = client.get("/api/v1/folders", headers=_as("alex")).json()["items"]
        architecture = next(item for item in folders if item["name"] == "Architecture")
        response = client.get(
            f"/api/v1/notes?folder_id={architecture['id']}&limit=50", headers=_as("alex")
        )
        titles = {item["title"] for item in response.json()["items"]}
        assert titles == {"Platform Architecture Overview", "Observability Strategy"}

    def test_search_finds_content_across_the_dataset(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        response = client.get("/api/v1/notes?q=Kubernetes&limit=50", headers=_as("sarah"))
        assert response.status_code == 200
        assert "Kubernetes Deployment Runbook" in {
            item["title"] for item in response.json()["items"]
        }


class TestRevocation:
    def test_revoking_a_grant_removes_access_immediately(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        note_id = _note_id("Platform Architecture Overview", session_factory)
        assert client.get(f"/api/v1/notes/{note_id}", headers=_as("emily")).status_code == 200
        revoke = client.delete(
            f"/api/v1/notes/{note_id}/permissions/{IDS['emily']}", headers=_as("alex")
        )
        assert revoke.status_code in (200, 204)
        assert client.get(f"/api/v1/notes/{note_id}", headers=_as("emily")).status_code == 404


class TestAtlasEvidenceGrants:
    """READ/WRITE semantics on the release-readiness corpus, through the routes."""

    def test_write_grant_allows_content_but_not_delete_move_or_sharing(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        note_id = _note_id("Checksum Job Results", session_factory)
        current = client.get(f"/api/v1/notes/{note_id}", headers=_as("priya")).json()
        assert current["caller_permission"] == "write"

        update = client.put(
            f"/api/v1/notes/{note_id}",
            headers=_as("priya"),
            json={
                "title": "Checksum Job Results",
                "content": "<p>Updated by the WRITE collaborator.</p>",
                "version": current["version"],
            },
        )
        assert update.status_code == 200
        assert update.json()["version"] == current["version"] + 1
        owner_view = client.get(f"/api/v1/notes/{note_id}", headers=_as("david")).json()
        assert "Updated by the WRITE collaborator" in owner_view["content"]

        assert client.delete(f"/api/v1/notes/{note_id}", headers=_as("priya")).status_code == 403
        assert (
            client.post(
                f"/api/v1/notes/{note_id}/permissions",
                headers=_as("priya"),
                json={"user_id": IDS["james"], "permission": "read"},
            ).status_code
            == 403
        )
        assert (
            client.patch(
                f"/api/v1/notes/{note_id}/folder",
                headers=_as("priya"),
                json={"folder_id": None},
            ).status_code
            == 403
        )

    def test_read_grant_allows_reading_but_not_updating(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        note_id = _note_id("Write Performance Test Results", session_factory)
        for persona in ("david", "priya"):
            current = client.get(f"/api/v1/notes/{note_id}", headers=_as(persona)).json()
            assert current["caller_permission"] == "read"
            response = client.put(
                f"/api/v1/notes/{note_id}",
                headers=_as(persona),
                json={
                    "title": "hijacked",
                    "content": "<p>x</p>",
                    "version": current["version"],
                },
            )
            assert response.status_code == 403, persona
        owner_view = client.get(f"/api/v1/notes/{note_id}", headers=_as("sarah")).json()
        assert owner_view["title"] == "Write Performance Test Results"


class TestDemoDiscovery:
    def test_identities_endpoint_lists_the_eight_personas(
        self, client: TestClient, showcase: None
    ) -> None:
        response = client.get("/api/v1/demo/identities")
        assert response.status_code == 200
        names = {item["display_name"] for item in response.json()["items"]}
        # The four legacy demo users are seeded by the app fixture; the showcase
        # roster must be a superset of it, not a replacement of the mechanism.
        assert set(NAMES.values()) <= names

    def test_unknown_identity_is_rejected(self, client: TestClient, showcase: None) -> None:
        response = client.get("/api/v1/notes", headers=auth_headers(str(uuid.uuid4())))
        assert response.status_code == 401
