"""The seeded showcase organization, exercised through the real routes.

A dataset test can prove the rows are right. It cannot prove the admin console's
endpoints are wired to the same policy, and the demo's point is that the roles
are *real*. So these tests seed the showcase data, then act as the personas over
HTTP:

* the owner sees the tenant with every capability, and the roster, structure and
  trail read back as the dataset says;
* an org admin can reshape the structure, and the mutation lands in the audit
  trail attributed to them;
* a plain member can read the organization but cannot manage it (403) and
  cannot read the trail (403);
* the security administrator is read-only in this build: they may read the
  trail and may not create a team;
* an auditor may read the trail and may not export it (``export_audit`` is a
  separate capability on purpose);
* the external collaborator has no organizational standing at all (404), and
  cannot be added to a team without joining the organization first;
* an administrative role grants no note content: the org admin still gets 404
  for somebody else's private note.

Every identity is a showcase persona, so a demo failure and a regression fail
the same test.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from notes_service.infrastructure.db.models import NoteRow
from notes_service.infrastructure.db.showcase_content import SHOWCASE_USERS
from notes_service.infrastructure.db.showcase_organization import (
    ORGANIZATION_ID,
    seed_showcase_organization,
)
from notes_service.infrastructure.db.showcase_seed import seed_showcase_data
from tests.conftest import auth_headers

_REFERENCE = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)

IDS = {spec.key: spec.id for spec in SHOWCASE_USERS}
ORG = ORGANIZATION_ID


@pytest.fixture
def showcase(session_factory: sessionmaker[Session]) -> None:
    with session_factory() as session:
        seed_showcase_data(session, now=_REFERENCE)
        session.commit()
    seed_showcase_organization(session_factory, now=_REFERENCE)


def _as(key: str) -> dict[str, str]:
    return auth_headers(IDS[key])


def _team_id(client: TestClient, slug: str) -> str:
    response = client.get(f"/api/v1/organizations/{ORG}/teams", headers=_as("alex"))
    assert response.status_code == 200, response.text
    return next(t["id"] for t in response.json()["items"] if t["slug"] == slug)


def _unit_id(client: TestClient, slug: str) -> str:
    response = client.get(f"/api/v1/organizations/{ORG}/units", headers=_as("alex"))
    assert response.status_code == 200, response.text
    return next(u["id"] for u in response.json()["items"] if u["slug"] == slug)


class TestReads:
    def test_the_owner_sees_the_tenant_with_every_capability(
        self, client: TestClient, showcase: None
    ) -> None:
        response = client.get("/api/v1/organizations", headers=_as("alex"))
        assert response.status_code == 200, response.text
        items = response.json()["items"]
        assert len(items) == 1
        org = items[0]
        assert org["slug"] == "bluestaq-technologies"
        assert org["name"] == "Bluestaq Technologies"
        assert org["caller_role"] == "org_owner"
        assert set(org["caller_capabilities"]) == {
            "view_organization",
            "manage_organization",
            "manage_units",
            "manage_teams",
            "manage_memberships",
            "manage_roles",
            "view_audit",
            "export_audit",
            "approve_agent_action",
        }

    def test_the_roster_reads_back_with_roles_and_titles(
        self, client: TestClient, showcase: None
    ) -> None:
        response = client.get(f"/api/v1/organizations/{ORG}/members?limit=50", headers=_as("alex"))
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["meta"]["total"] == 7
        by_user = {m["user_id"]: m for m in body["items"]}
        assert by_user[IDS["alex"]]["role"] == "org_owner"
        assert by_user[IDS["sarah"]]["role"] == "org_admin"
        assert by_user[IDS["emily"]]["role"] == "org_security_admin"
        assert by_user[IDS["olivia"]]["role"] == "org_auditor"
        assert by_user[IDS["marcus"]]["role"] == "org_member"
        assert by_user[IDS["priya"]]["role"] == "org_member"
        assert by_user[IDS["priya"]]["title"] == "Operations Lead"
        assert by_user[IDS["alex"]]["title"] == "VP Engineering"
        # The reporting line has a second level.
        assert by_user[IDS["david"]]["manager_user_id"] == IDS["sarah"]
        assert IDS["james"] not in by_user

    def test_the_structure_reads_back(self, client: TestClient, showcase: None) -> None:
        units = client.get(f"/api/v1/organizations/{ORG}/units?limit=50", headers=_as("alex"))
        assert units.status_code == 200, units.text
        units_by_slug = {u["slug"]: u for u in units.json()["items"]}
        assert set(units_by_slug) == {
            "engineering",
            "platform",
            "architecture",
            "product",
            "security",
            "executive",
            "squadron",
            "design",
            "operations",
        }
        assert units_by_slug["engineering"]["unit_type"] == "division"
        assert units_by_slug["platform"]["parent_id"] == units_by_slug["engineering"]["id"]
        assert units_by_slug["squadron"]["unit_type"] == "branch"

        teams = client.get(f"/api/v1/organizations/{ORG}/teams?limit=50", headers=_as("alex"))
        assert teams.status_code == 200, teams.text
        teams_by_slug = {t["slug"]: t for t in teams.json()["items"]}
        assert set(teams_by_slug) == {
            "platform-engineering",
            "architecture-infrastructure",
            "product-management",
            "security-compliance",
            "executive-leadership",
            "squadron-operations",
            "design",
            "operations",
        }
        assert teams_by_slug["platform-engineering"]["unit_id"] == units_by_slug["platform"]["id"]
        assert teams_by_slug["security-compliance"]["unit_id"] == units_by_slug["security"]["id"]
        assert teams_by_slug["squadron-operations"]["unit_id"] == units_by_slug["squadron"]["id"]

    def test_a_team_roster_reads_back(self, client: TestClient, showcase: None) -> None:
        team_id = _team_id(client, "platform-engineering")
        response = client.get(
            f"/api/v1/organizations/{ORG}/teams/{team_id}/members", headers=_as("marcus")
        )
        assert response.status_code == 200, response.text
        roster = {m["user_id"]: m["role"] for m in response.json()["items"]}
        assert roster == {IDS["sarah"]: "team_lead", IDS["david"]: "team_member"}

    def test_the_audit_trail_reads_back(self, client: TestClient, showcase: None) -> None:
        response = client.get(
            f"/api/v1/organizations/{ORG}/audit-events?limit=100", headers=_as("alex")
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["meta"]["total"] == 40
        actions = [e["action"] for e in body["items"]]
        assert actions.count("organization.created") == 1
        assert actions.count("team.created") == 8
        assert actions.count("member.invited") == 6
        assert actions.count("team_member.added") == 16
        assert {e["actor_user_id"] for e in body["items"]} == {IDS["alex"]}


class TestAdministration:
    def test_an_admin_can_reshape_the_structure_and_the_change_is_audited(
        self, client: TestClient, showcase: None
    ) -> None:
        unit_id = _unit_id(client, "platform")
        created = client.post(
            f"/api/v1/organizations/{ORG}/teams",
            headers=_as("sarah"),
            json={
                "unit_id": unit_id,
                "name": "Developer Experience",
                "slug": "developer-experience",
            },
        )
        assert created.status_code == 201, created.text

        trail = client.get(
            f"/api/v1/organizations/{ORG}/audit-events?limit=100", headers=_as("alex")
        ).json()
        newest = trail["items"][0]
        assert newest["action"] == "team.created"
        # Attributed to the admin who did it, not to the seed.
        assert newest["actor_user_id"] == IDS["sarah"]

    def test_a_plain_member_cannot_create_a_team(self, client: TestClient, showcase: None) -> None:
        unit_id = _unit_id(client, "product")
        response = client.post(
            f"/api/v1/organizations/{ORG}/teams",
            headers=_as("marcus"),
            json={"unit_id": unit_id, "name": "Shadow Team", "slug": "shadow-team"},
        )
        # Known but insufficient: 403, not 404 (ADR-008).
        assert response.status_code == 403, response.text

    def test_a_plain_member_cannot_read_the_audit_trail(
        self, client: TestClient, showcase: None
    ) -> None:
        response = client.get(f"/api/v1/organizations/{ORG}/audit-events", headers=_as("marcus"))
        assert response.status_code == 403, response.text

    def test_the_security_administrator_is_read_only(
        self, client: TestClient, showcase: None
    ) -> None:
        """Read the trail: yes. Reshape the organization: no.

        This is the product's real separation of duties in this build, and the
        demo documentation states it rather than implying a wider role.
        """
        trail = client.get(f"/api/v1/organizations/{ORG}/audit-events", headers=_as("emily"))
        assert trail.status_code == 200, trail.text

        unit_id = _unit_id(client, "security")
        attempt = client.post(
            f"/api/v1/organizations/{ORG}/teams",
            headers=_as("emily"),
            json={"unit_id": unit_id, "name": "Purple Team", "slug": "purple-team"},
        )
        assert attempt.status_code == 403, attempt.text

    def test_an_auditor_reads_the_trail_but_cannot_export_it(
        self, client: TestClient, showcase: None
    ) -> None:
        assert (
            client.get(
                f"/api/v1/organizations/{ORG}/audit-events", headers=_as("olivia")
            ).status_code
            == 200
        )
        export = client.get(
            f"/api/v1/organizations/{ORG}/audit-events/export", headers=_as("olivia")
        )
        assert export.status_code == 403, export.text

    def test_an_admin_can_export_the_trail(self, client: TestClient, showcase: None) -> None:
        export = client.get(
            f"/api/v1/organizations/{ORG}/audit-events/export", headers=_as("sarah")
        )
        assert export.status_code == 200, export.text
        assert "organization.created" in export.text


class TestBoundaries:
    def test_the_external_collaborator_has_no_standing(
        self, client: TestClient, showcase: None
    ) -> None:
        """404 everywhere, so a stranger cannot probe for the tenant."""
        for path in (
            f"/api/v1/organizations/{ORG}",
            f"/api/v1/organizations/{ORG}/members",
            f"/api/v1/organizations/{ORG}/audit-events",
        ):
            response = client.get(path, headers=_as("james"))
            assert response.status_code == 404, (path, response.text)
        assert client.get("/api/v1/organizations", headers=_as("james")).json()["items"] == []

    def test_team_membership_is_not_a_way_into_the_organization(
        self, client: TestClient, showcase: None
    ) -> None:
        team_id = _team_id(client, "security-compliance")
        response = client.post(
            f"/api/v1/organizations/{ORG}/teams/{team_id}/members",
            headers=_as("alex"),
            json={"user_id": IDS["james"]},
        )
        assert response.status_code == 422, response.text

    def test_an_administrative_role_grants_no_note_content(
        self, client: TestClient, showcase: None, session_factory: sessionmaker[Session]
    ) -> None:
        """The invariant that keeps the demo honest, asserted over HTTP."""
        with session_factory() as session:
            note_id = session.execute(
                select(NoteRow.id).where(NoteRow.title == "Quarterly Goals")
            ).scalar_one()

        assert client.get(f"/api/v1/notes/{note_id}", headers=_as("alex")).status_code == 200
        assert client.get(f"/api/v1/notes/{note_id}", headers=_as("sarah")).status_code == 404

    def test_suspending_a_member_removes_their_administrative_authority(
        self, client: TestClient, showcase: None
    ) -> None:
        """Demonstrated live rather than parked in the seed, and reversible."""
        members = client.get(
            f"/api/v1/organizations/{ORG}/members?limit=50", headers=_as("alex")
        ).json()["items"]
        sarah = next(m for m in members if m["user_id"] == IDS["sarah"])

        suspended = client.post(
            f"/api/v1/organizations/{ORG}/members/{sarah['id']}/suspend", headers=_as("alex")
        )
        assert suspended.status_code == 200, suspended.text
        assert suspended.json()["status"] == "suspended"

        # Authority is gone while suspended. The refusal happens at the tenant
        # gate rather than the authorization policy: a suspended member is no
        # longer entitled to the tenant at all, so the request is rejected as
        # unauthenticated for this tenant (401) before any role is consulted.
        attempt = client.post(
            f"/api/v1/organizations/{ORG}/teams",
            headers=_as("sarah"),
            json={"unit_id": _unit_id(client, "platform"), "name": "X", "slug": "x-team"},
        )
        assert attempt.status_code == 401, attempt.text

        reactivated = client.post(
            f"/api/v1/organizations/{ORG}/members/{sarah['id']}/reactivate", headers=_as("alex")
        )
        assert reactivated.status_code == 200, reactivated.text
        assert reactivated.json()["status"] == "active"
