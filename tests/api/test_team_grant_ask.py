"""Team grants are evidence: Ask discovery must agree with an ordinary read.

Issue #92: ``EvidenceDiscovery.discover`` used to call ``list_accessible``
without the caller's active team ids and never hydrated ``Note.active_team_ids``,
so an authorized team member's team-shared note was never a candidate — a false
negative, not a leak. These tests drive the real ``/api/v1/ask`` route over a
database that holds an explicit team grant, and assert that discovery, the note
read, the list total and the citation agree, and that they all turn off together
when the grant is revoked or the caller is not a member.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from notes_service.domain.identity.value_objects import UserStatus
from notes_service.domain.organization.value_objects import (
    MembershipStatus,
    OrganizationStatus,
    TeamStatus,
)
from notes_service.infrastructure.db.models import (
    NoteTeamRow,
    OrganizationRow,
    TeamMembershipRow,
    TeamRow,
    UserRow,
)
from tests.conftest import ALICE, BOB, CAROL, auth_headers

QUESTION = "What are the unresolved Atlas Platform rollout risks?"


def _create_team(client: TestClient, *, member: str = BOB) -> dict[str, str]:
    organization = client.post(
        "/api/v1/organizations",
        headers=auth_headers(ALICE),
        json={"name": "Acme", "slug": "acme"},
    )
    assert organization.status_code == 201, organization.text
    organization_id = organization.json()["id"]

    unit = client.post(
        f"/api/v1/organizations/{organization_id}/units",
        headers=auth_headers(ALICE),
        json={"name": "Engineering", "slug": "engineering"},
    )
    assert unit.status_code == 201, unit.text

    team = client.post(
        f"/api/v1/organizations/{organization_id}/teams",
        headers=auth_headers(ALICE),
        json={"unit_id": unit.json()["id"], "name": "Platform", "slug": "platform"},
    )
    assert team.status_code == 201, team.text
    team_id = team.json()["id"]

    invited = client.post(
        f"/api/v1/organizations/{organization_id}/members",
        headers=auth_headers(ALICE),
        json={"user_id": member, "role": "org_member"},
    )
    assert invited.status_code == 201, invited.text

    joined = client.post(
        f"/api/v1/organizations/{organization_id}/teams/{team_id}/members",
        headers=auth_headers(ALICE),
        json={"user_id": member, "role": "team_member"},
    )
    assert joined.status_code == 201, joined.text

    return {"organization_id": organization_id, "team_id": team_id}


def _create_note(client: TestClient) -> str:
    response = client.post(
        "/api/v1/notes",
        headers=auth_headers(ALICE),
        json={
            "title": "Atlas Platform rollout risks",
            "content": (
                "<p>The Atlas Platform rollout has unresolved risks: the data "
                "migration and access-review gaps are still open.</p>"
            ),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _grant_read(client: TestClient, note_id: str, team_id: str) -> None:
    response = client.post(
        f"/api/v1/notes/{note_id}/permissions/teams",
        headers=auth_headers(ALICE),
        json={"team_id": team_id, "permission": "read"},
    )
    assert response.status_code == 201, response.text


def _ask(client: TestClient, user_id: str) -> dict:
    response = client.post(
        "/api/v1/ask",
        headers=auth_headers(user_id),
        json={"question": QUESTION},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _cited(client: TestClient, user_id: str) -> set[str]:
    return {str(source["note_id"]) for source in _ask(client, user_id)["sources"]}


def _listed_ids(client: TestClient, user_id: str) -> set[str]:
    response = client.get("/api/v1/notes", headers=auth_headers(user_id))
    assert response.status_code == 200, response.text
    return {str(item["id"]) for item in response.json()["items"]}


def test_an_active_team_member_discovers_and_is_cited_on_a_team_shared_note(
    client: TestClient,
) -> None:
    team = _create_team(client, member=BOB)
    note_id = _create_note(client)
    _grant_read(client, note_id, team["team_id"])

    # Ordinary read, list, count and Ask all resolve the same grant.
    assert client.get(f"/api/v1/notes/{note_id}", headers=auth_headers(BOB)).status_code == 200
    assert note_id in _listed_ids(client, BOB)
    body = _ask(client, BOB)
    assert note_id in {str(source["note_id"]) for source in body["sources"]}, (
        "an active team member's team-shared note was not discovered as evidence"
    )
    assert body["diagnostics"]["authorized_count"] >= 1

    # READ does not imply WRITE.
    update = client.put(
        f"/api/v1/notes/{note_id}",
        headers=auth_headers(BOB),
        json={"title": "Hijacked", "content": "nope", "version": 1},
    )
    assert update.status_code == 403

    # A non-member gets the same 404, no listing entry, and no citation.
    assert client.get(f"/api/v1/notes/{note_id}", headers=auth_headers(CAROL)).status_code == 404
    assert note_id not in _listed_ids(client, CAROL)
    assert note_id not in _cited(client, CAROL)


def test_revoking_a_team_grant_removes_evidence_on_the_next_question(client: TestClient) -> None:
    team = _create_team(client, member=BOB)
    note_id = _create_note(client)
    _grant_read(client, note_id, team["team_id"])
    assert note_id in _cited(client, BOB)

    revoked = client.delete(
        f"/api/v1/notes/{note_id}/permissions/teams/{team['team_id']}",
        headers=auth_headers(ALICE),
    )
    assert revoked.status_code == 204, revoked.text

    assert client.get(f"/api/v1/notes/{note_id}", headers=auth_headers(BOB)).status_code == 404
    assert note_id not in _listed_ids(client, BOB)
    assert note_id not in _cited(client, BOB)


def test_a_team_association_without_a_grant_is_not_evidence(
    client: TestClient, session_factory: sessionmaker[Session]
) -> None:
    """An association only *discovers* a candidate; it never grants a read."""
    team = _create_team(client, member=BOB)
    note_id = _create_note(client)
    with session_factory() as session:
        session.add(
            NoteTeamRow(
                note_id=uuid.UUID(note_id),
                team_id=uuid.UUID(team["team_id"]),
                organization_id=uuid.UUID(team["organization_id"]),
            )
        )
        session.commit()

    assert client.get(f"/api/v1/notes/{note_id}", headers=auth_headers(BOB)).status_code == 404
    assert note_id not in _listed_ids(client, BOB)
    assert note_id not in _cited(client, BOB)


@pytest.mark.parametrize(
    "mutation",
    [
        "user_suspended",
        "team_membership_suspended",
        "team_archived",
        "organization_suspended",
    ],
)
def test_an_inactive_user_team_or_organization_cannot_read_or_be_cited(
    client: TestClient,
    session_factory: sessionmaker[Session],
    mutation: str,
) -> None:
    """Every inactive dimension revokes read, list and Ask citation together."""
    team = _create_team(client, member=BOB)
    note_id = _create_note(client)
    _grant_read(client, note_id, team["team_id"])
    assert note_id in _cited(client, BOB)

    with session_factory() as session:
        if mutation == "user_suspended":
            session.execute(
                update(UserRow)
                .where(UserRow.id == uuid.UUID(BOB))
                .values(status=UserStatus.SUSPENDED.value)
            )
        elif mutation == "team_membership_suspended":
            session.execute(
                update(TeamMembershipRow)
                .where(
                    TeamMembershipRow.user_id == uuid.UUID(BOB),
                    TeamMembershipRow.team_id == uuid.UUID(team["team_id"]),
                )
                .values(status=MembershipStatus.SUSPENDED.value)
            )
        elif mutation == "team_archived":
            session.execute(
                update(TeamRow)
                .where(TeamRow.id == uuid.UUID(team["team_id"]))
                .values(status=TeamStatus.ARCHIVED.value)
            )
        else:
            session.execute(
                update(OrganizationRow)
                .where(OrganizationRow.id == uuid.UUID(team["organization_id"]))
                .values(status=OrganizationStatus.SUSPENDED.value)
            )
        session.commit()

    assert client.get(f"/api/v1/notes/{note_id}", headers=auth_headers(BOB)).status_code in (
        401,
        404,
    )
    listing = client.get("/api/v1/notes", headers=auth_headers(BOB))
    if listing.status_code == 200:
        assert note_id not in {str(item["id"]) for item in listing.json()["items"]}
    else:
        assert listing.status_code in (401, 403)

    ask = client.post(
        "/api/v1/ask",
        headers=auth_headers(BOB),
        json={"question": QUESTION},
    )
    if ask.status_code == 200:
        assert note_id not in {str(source["note_id"]) for source in ask.json()["sources"]}
    else:
        assert ask.status_code in (401, 403)
