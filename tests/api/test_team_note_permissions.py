"""End-to-end tests for explicit team note sharing and live authorization."""

from __future__ import annotations

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from notes_service.infrastructure.db.models import NoteRow
from tests.conftest import ALICE, BOB, CAROL, auth_headers


def create_note(client: TestClient, owner: str = ALICE) -> str:
    response = client.post(
        "/api/v1/notes",
        headers=auth_headers(owner),
        json={"title": "Team-only evidence", "content": "confidential body"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def create_team(client: TestClient, *, member: str = BOB, role: str = "team_member") -> dict:
    org_response = client.post(
        "/api/v1/organizations",
        headers=auth_headers(ALICE),
        json={"name": "Acme", "slug": "acme"},
    )
    assert org_response.status_code == 201, org_response.text
    organization_id = org_response.json()["id"]

    unit_response = client.post(
        f"/api/v1/organizations/{organization_id}/units",
        headers=auth_headers(ALICE),
        json={"name": "Engineering", "slug": "engineering"},
    )
    assert unit_response.status_code == 201, unit_response.text
    unit_id = unit_response.json()["id"]

    team_response = client.post(
        f"/api/v1/organizations/{organization_id}/teams",
        headers=auth_headers(ALICE),
        json={"unit_id": unit_id, "name": "Platform", "slug": "platform"},
    )
    assert team_response.status_code == 201, team_response.text
    team_id = team_response.json()["id"]

    invited = client.post(
        f"/api/v1/organizations/{organization_id}/members",
        headers=auth_headers(ALICE),
        json={"user_id": member, "role": "org_member"},
    )
    assert invited.status_code == 201, invited.text
    organization_membership_id = invited.json()["id"]

    members_path = f"/api/v1/organizations/{organization_id}/teams/{team_id}/members"
    joined = client.post(
        members_path,
        headers=auth_headers(ALICE),
        json={"user_id": member, "role": role},
    )
    assert joined.status_code == 201, joined.text

    return {
        "organization_id": organization_id,
        "team_id": team_id,
        "organization_membership_id": organization_membership_id,
        "team_members_path": members_path,
    }


def grant_team(client: TestClient, note_id: str, team_id: str, permission: str = "read") -> dict:
    response = client.post(
        f"/api/v1/notes/{note_id}/permissions/teams",
        headers=auth_headers(ALICE),
        json={"team_id": team_id, "permission": permission},
    )
    assert response.status_code == 201, response.text
    return response.json()


def agent_token(client: TestClient, owner: str, runtime_identity: str) -> str:
    """Register an agent for ``owner`` and mint a tool-gateway token for ``read_note``."""
    registered = client.post(
        "/api/v1/agents",
        headers=auth_headers(owner),
        json={
            "display_name": "Team reader",
            "runtime_identity": runtime_identity,
            "capabilities": ["read_note"],
        },
    )
    assert registered.status_code == 201, registered.text
    delegation = client.post(
        f"/api/v1/agents/{registered.json()['id']}/delegations",
        headers=auth_headers(owner),
        json={"capabilities": ["read_note"]},
    )
    assert delegation.status_code == 201, delegation.text
    token = client.post(
        f"/api/v1/agents/delegations/{delegation.json()['id']}/tokens",
        headers=auth_headers(owner),
        json={
            "capabilities": ["read_note"],
            "audience": "tool-gateway",
            "ttl_seconds": 300,
        },
    )
    assert token.status_code == 201, token.text
    secret: str = token.json()["secret"]
    return secret


class TestTeamNoteSharing:
    def test_active_team_member_can_read_explicitly_shared_note(self, client: TestClient) -> None:
        team = create_team(client)
        note_id = create_note(client)
        grant_team(client, note_id, team["team_id"], "read")

        response = client.get(f"/api/v1/notes/{note_id}", headers=auth_headers(BOB))

        assert response.status_code == 200, response.text
        assert response.json()["title"] == "Team-only evidence"

        listing = client.get("/api/v1/notes", headers=auth_headers(BOB))
        assert listing.status_code == 200
        assert note_id in {item["id"] for item in listing.json()["items"]}
        assert listing.json()["meta"]["total"] == 1

    def test_team_membership_alone_does_not_grant_note_access(self, client: TestClient) -> None:
        team = create_team(client, role="team_lead")
        note_id = create_note(client)

        response = client.get(f"/api/v1/notes/{note_id}", headers=auth_headers(BOB))

        assert response.status_code == 404
        listing = client.get("/api/v1/notes", headers=auth_headers(BOB))
        assert note_id not in {item["id"] for item in listing.json()["items"]}
        assert team["team_id"]

    def test_team_read_does_not_allow_content_update(self, client: TestClient) -> None:
        team = create_team(client)
        note_id = create_note(client)
        grant_team(client, note_id, team["team_id"], "read")

        response = client.put(
            f"/api/v1/notes/{note_id}",
            headers=auth_headers(BOB),
            json={"title": "unauthorized", "content": "changed", "version": 1},
        )

        assert response.status_code == 403

    def test_team_write_allows_update_but_not_delete_or_share_management(
        self, client: TestClient
    ) -> None:
        team = create_team(client)
        note_id = create_note(client)
        grant_team(client, note_id, team["team_id"], "write")

        update = client.put(
            f"/api/v1/notes/{note_id}",
            headers=auth_headers(BOB),
            json={"title": "edited by team", "content": "updated", "version": 1},
        )
        assert update.status_code == 200, update.text

        delete = client.delete(f"/api/v1/notes/{note_id}", headers=auth_headers(BOB))
        assert delete.status_code == 403

        share = client.post(
            f"/api/v1/notes/{note_id}/permissions/teams",
            headers=auth_headers(BOB),
            json={"team_id": team["team_id"], "permission": "read"},
        )
        assert share.status_code == 403

    def test_removing_member_revokes_team_access_on_next_request(self, client: TestClient) -> None:
        team = create_team(client)
        note_id = create_note(client)
        grant_team(client, note_id, team["team_id"], "read")
        assert client.get(f"/api/v1/notes/{note_id}", headers=auth_headers(BOB)).status_code == 200

        removed = client.delete(f"{team['team_members_path']}/{BOB}", headers=auth_headers(ALICE))
        assert removed.status_code == 204, removed.text

        assert client.get(f"/api/v1/notes/{note_id}", headers=auth_headers(BOB)).status_code == 404
        listing = client.get("/api/v1/notes", headers=auth_headers(BOB))
        assert note_id not in {item["id"] for item in listing.json()["items"]}

    def test_suspending_org_membership_revokes_team_access(self, client: TestClient) -> None:
        team = create_team(client)
        note_id = create_note(client)
        grant_team(client, note_id, team["team_id"], "read")

        suspended = client.post(
            f"/api/v1/organizations/{team['organization_id']}/members/"
            f"{team['organization_membership_id']}/suspend",
            headers=auth_headers(ALICE),
        )
        assert suspended.status_code == 200, suspended.text
        denied = client.get(f"/api/v1/notes/{note_id}", headers=auth_headers(BOB))
        # With no other active tenant, authentication itself may reject the
        # suspended account (401); otherwise note authorization hides it (404).
        assert denied.status_code in (401, 404)

    def test_note_cannot_be_shared_with_teams_across_tenants(self, client: TestClient) -> None:
        first = create_team(client, member=BOB)
        note_id = create_note(client)
        grant_team(client, note_id, first["team_id"], "read")

        second = client.post(
            "/api/v1/organizations",
            headers=auth_headers(ALICE),
            json={"name": "Other", "slug": "other"},
        ).json()
        unit = client.post(
            f"/api/v1/organizations/{second['id']}/units",
            headers=auth_headers(ALICE),
            json={"name": "Operations", "slug": "operations"},
        ).json()
        foreign_team = client.post(
            f"/api/v1/organizations/{second['id']}/teams",
            headers=auth_headers(ALICE),
            json={"unit_id": unit["id"], "name": "Ops", "slug": "ops"},
        ).json()

        response = client.post(
            f"/api/v1/notes/{note_id}/permissions/teams",
            headers=auth_headers(ALICE),
            json={"team_id": foreign_team["id"], "permission": "read"},
        )

        assert response.status_code == 422, response.text

    def test_owner_can_list_upgrade_and_revoke_team_grant(self, client: TestClient) -> None:
        team = create_team(client)
        note_id = create_note(client)
        grant_team(client, note_id, team["team_id"], "read")

        listed = client.get(
            f"/api/v1/notes/{note_id}/permissions/teams", headers=auth_headers(ALICE)
        )
        assert listed.status_code == 200, listed.text
        assert listed.json()["meta"] == {"total": 1, "limit": 1, "offset": 0}
        assert [(item["team_id"], item["permission"]) for item in listed.json()["items"]] == [
            (team["team_id"], "read")
        ]

        upgraded = grant_team(client, note_id, team["team_id"], "write")
        assert upgraded["permission"] == "write"
        listed_again = client.get(
            f"/api/v1/notes/{note_id}/permissions/teams", headers=auth_headers(ALICE)
        )
        assert listed_again.json()["meta"]["total"] == 1
        assert len(listed_again.json()["items"]) == 1
        assert listed_again.json()["items"][0]["permission"] == "write"

        downgraded = grant_team(client, note_id, team["team_id"], "read")
        assert downgraded["permission"] == "read"
        assert (
            client.get(
                f"/api/v1/notes/{note_id}/permissions/teams", headers=auth_headers(ALICE)
            ).json()["items"][0]["permission"]
            == "read"
        )

        revoked = client.delete(
            f"/api/v1/notes/{note_id}/permissions/teams/{team['team_id']}",
            headers=auth_headers(ALICE),
        )
        assert revoked.status_code == 204, revoked.text
        empty_listing = client.get(
            f"/api/v1/notes/{note_id}/permissions/teams", headers=auth_headers(ALICE)
        )
        assert empty_listing.status_code == 200, empty_listing.text
        assert empty_listing.json() == {
            "items": [],
            "meta": {"total": 0, "limit": 0, "offset": 0},
        }
        assert client.get(f"/api/v1/notes/{note_id}", headers=auth_headers(BOB)).status_code == 404

    def test_note_owner_must_be_an_active_member_of_target_tenant(self, client: TestClient) -> None:
        team = create_team(client, member=CAROL)
        other_tenant = client.post(
            "/api/v1/organizations",
            headers=auth_headers(BOB),
            json={"name": "Bob Tenant", "slug": "bob-tenant"},
        )
        assert other_tenant.status_code == 201, other_tenant.text
        note_id = create_note(client, owner=BOB)

        response = client.post(
            f"/api/v1/notes/{note_id}/permissions/teams",
            headers=auth_headers(BOB),
            json={"team_id": team["team_id"], "permission": "read"},
        )

        assert response.status_code == 422, response.text

    def test_tenant_mismatched_grant_grants_no_access_and_is_not_counted(
        self, client: TestClient, session_factory: sessionmaker[Session]
    ) -> None:
        """A team grant only widens visibility inside the note's tenant.

        Grant creation already rejects a cross-tenant team, so this simulates a
        corrupted binding (a note whose ``organization_id`` no longer matches
        the granted team). The read, the listing, and the pagination total must
        all agree that the note is inaccessible: if ``count_accessible`` forgot
        the tenant guard it would report a total the listing withholds, leaking
        both existence and a wrong page count.
        """
        team = create_team(client)
        note_id = create_note(client)
        grant_team(client, note_id, team["team_id"], "read")

        with session_factory() as session:
            session.execute(
                update(NoteRow).where(NoteRow.id == uuid.UUID(note_id)).values(organization_id=None)
            )
            session.commit()

        assert client.get(f"/api/v1/notes/{note_id}", headers=auth_headers(BOB)).status_code == 404

        listing = client.get("/api/v1/notes", headers=auth_headers(BOB))
        assert listing.status_code == 200
        body = listing.json()
        assert note_id not in {item["id"] for item in body["items"]}
        assert body["meta"]["total"] == len(body["items"])

    def test_delegated_agent_reads_only_what_its_delegator_can(self, client: TestClient) -> None:
        """Jev/agent retrieval inherits the delegator's authority, never more."""
        team = create_team(client)
        note_id = create_note(client)
        grant_team(client, note_id, team["team_id"], "read")

        member_secret = agent_token(client, BOB, "svc-team-member")
        member = client.post(
            "/api/v1/agents/tools/invoke",
            headers={"Authorization": f"Bearer {member_secret}"},
            json={
                "tool": "read_note",
                "arguments": {"note_id": note_id},
                "idempotency_key": "member-read",
            },
        )
        assert member.status_code == 200, member.text
        assert member.json()["status"] == "succeeded"
        assert member.json()["output"]["note"]["title"] == "Team-only evidence"

        outsider_secret = agent_token(client, CAROL, "svc-team-outsider")
        outsider = client.post(
            "/api/v1/agents/tools/invoke",
            headers={"Authorization": f"Bearer {outsider_secret}"},
            json={
                "tool": "read_note",
                "arguments": {"note_id": note_id},
                "idempotency_key": "outsider-read",
            },
        )
        assert outsider.status_code == 404, outsider.text
        assert outsider.json()["error"]["code"] == "not_found"
        assert "Team-only evidence" not in outsider.text
        assert "confidential body" not in outsider.text
