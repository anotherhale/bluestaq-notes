"""HTTP tests for the organization audit viewer (NEX-124).

These exercise ``GET /api/v1/organizations/{id}/audit-events`` end to end through
the real app, real persistence and the real ``view_audit`` policy. They pin the
contract the admin console's audit tab relies on:

* an administrative mutation made over HTTP is visible in the trail, attributed
  to the caller;
* the audit read is gated on ``view_audit`` — a plain member is refused (403) and
  a non-member cannot tell the tenant exists (404);
* filters and paging are applied server-side, and ``meta.total`` counts the
  filtered set rather than the page.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import ALICE, BOB, CAROL, auth_headers


def create_org(client: TestClient, owner: str, slug: str) -> dict:
    response = client.post(
        "/api/v1/organizations",
        headers=auth_headers(owner),
        json={"name": slug.title(), "slug": slug},
    )
    assert response.status_code == 201, response.text
    return response.json()


def invite(client: TestClient, actor: str, org_id: str, user_id: str, role: str) -> None:
    response = client.post(
        f"/api/v1/organizations/{org_id}/members",
        headers=auth_headers(actor),
        json={"user_id": user_id, "role": role},
    )
    assert response.status_code == 201, response.text


def create_unit(client: TestClient, actor: str, org_id: str, slug: str) -> dict:
    response = client.post(
        f"/api/v1/organizations/{org_id}/units",
        headers=auth_headers(actor),
        json={"name": slug.title(), "slug": slug},
    )
    assert response.status_code == 201, response.text
    return response.json()


def audit(client: TestClient, actor: str, org_id: str, **params: object) -> dict:
    response = client.get(
        f"/api/v1/organizations/{org_id}/audit-events",
        headers=auth_headers(actor),
        params=params,
    )
    assert response.status_code == 200, response.text
    return response.json()


class TestAuditTrail:
    def test_creation_is_recorded_and_attributed(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "acme")

        body = audit(client, ALICE, org["id"])

        assert body["meta"]["total"] == 1
        event = body["items"][0]
        assert event["action"] == "organization.created"
        assert event["actor_user_id"] == ALICE
        assert event["resource_type"] == "organization"
        assert event["resource_id"] == org["id"]
        assert event["result"] == "success"

    def test_admin_mutations_appear_in_order(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "acme")
        create_unit(client, ALICE, org["id"], "eng")

        body = audit(client, ALICE, org["id"])

        actions = [e["action"] for e in body["items"]]
        # Newest first: the unit was created after the organization.
        assert actions[0] == "unit.created"
        assert actions[1] == "organization.created"

    def test_filter_by_action(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "acme")
        create_unit(client, ALICE, org["id"], "eng")
        create_unit(client, ALICE, org["id"], "ops")

        body = audit(client, ALICE, org["id"], action="unit.created")

        assert body["meta"]["total"] == 2
        assert {e["action"] for e in body["items"]} == {"unit.created"}

    def test_paging_bounds_items_but_counts_all(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "acme")
        for slug in ("a", "b", "c"):
            create_unit(client, ALICE, org["id"], slug)

        body = audit(client, ALICE, org["id"], limit=2, offset=0)

        assert len(body["items"]) == 2
        assert body["meta"]["total"] == 4  # 1 org + 3 units
        assert body["meta"]["limit"] == 2

    def test_correlation_id_is_echoed(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "acme")
        # A second unit carrying a correlation id, via the same request path the
        # console uses; the header is accepted on the write, not the read.
        response = client.post(
            f"/api/v1/organizations/{org['id']}/units",
            headers={**auth_headers(ALICE), "X-Correlation-ID": "batch-7"},
            json={"name": "Eng", "slug": "eng"},
        )
        assert response.status_code == 201, response.text

        body = audit(client, ALICE, org["id"], correlation_id="batch-7")
        assert body["meta"]["total"] == 1
        assert body["items"][0]["correlation_id"] == "batch-7"


class TestAuditAccessControl:
    def test_auditor_may_read(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "acme")
        invite(client, ALICE, org["id"], CAROL, "org_auditor")

        body = audit(client, CAROL, org["id"])

        assert body["meta"]["total"] >= 1

    def test_plain_member_is_forbidden(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "acme")
        invite(client, ALICE, org["id"], BOB, "org_member")

        response = client.get(
            f"/api/v1/organizations/{org['id']}/audit-events",
            headers=auth_headers(BOB),
        )

        # Bob is a known member, so the refusal is a 403, not a 404.
        assert response.status_code == 403

    def test_non_member_gets_not_found(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "acme")

        response = client.get(
            f"/api/v1/organizations/{org['id']}/audit-events",
            headers=auth_headers(BOB),
        )

        # 404, not 403: Bob must not be able to confirm the tenant exists.
        assert response.status_code == 404
        assert "acme" not in response.text

    def test_invalid_action_filter_is_rejected(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "acme")

        response = client.get(
            f"/api/v1/organizations/{org['id']}/audit-events",
            headers=auth_headers(ALICE),
            params={"action": "not.an.action"},
        )

        assert response.status_code == 422
