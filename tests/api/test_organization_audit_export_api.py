"""HTTP tests for the organization audit CSV export (NEX-127).

Pins the contract ``GET /api/v1/organizations/{id}/audit-events/export`` must
honour, all through the real app, real persistence and the real capability
policy:

* the export is gated on ``export_audit``, which is *not* implied by
  ``view_audit`` -- an auditor may read the trail but not export it (403), and a
  non-member cannot tell the tenant exists (404);
* exporting is itself audited: an ``audit.exported`` event appears in the trail,
  attributed to the exporter and carrying the filter that was exported;
* the filters narrow the exported set server-side, exactly as the viewer's do;
* the body is valid RFC 4180 CSV a caller can parse back, delivered as a
  ``text/csv`` attachment.
"""

from __future__ import annotations

import csv
import io

from fastapi.testclient import TestClient

from tests.conftest import ALICE, BOB, CAROL, auth_headers

EXPORT = "/api/v1/organizations/{org_id}/audit-events/export"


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


def export(client: TestClient, actor: str, org_id: str, **params: object):
    return client.get(EXPORT.format(org_id=org_id), headers=auth_headers(actor), params=params)


def parse_csv(response) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(response.text))
    return list(reader)


class TestExportAccessControl:
    def test_owner_may_export_and_gets_csv(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "acme")
        response = export(client, ALICE, org["id"])
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/csv")
        assert "attachment" in response.headers["content-disposition"]
        assert "audit-events-" in response.headers["content-disposition"]
        assert response.headers["x-audit-export-truncated"] == "false"

    def test_org_admin_may_export_but_owner_is_not_required(self, client: TestClient) -> None:
        """``EXPORT_AUDIT`` is held by admin as well as owner.

        The domain test pins the capability matrix; this proves the *wiring*
        honours it end-to-end -- an admin, who is not the owner, is allowed. It
        is the admin half that a grant-only-to-owner regression would break
        without touching any owner-path test.
        """
        org = create_org(client, ALICE, "acme")
        invite(client, ALICE, org["id"], BOB, "org_admin")
        response = export(client, BOB, org["id"])
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/csv")

    def test_plain_member_is_forbidden(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "acme")
        invite(client, ALICE, org["id"], BOB, "org_member")
        response = export(client, BOB, org["id"])
        assert response.status_code == 403, response.text

    def test_auditor_may_view_but_not_export(self, client: TestClient) -> None:
        """``export_audit`` is deliberately stronger than ``view_audit``.

        The auditor reads the trail on screen (the viewer endpoint) but is
        refused the bulk extract. This is the separation of duties the spec asks
        for between ``audit.read`` and ``audit.export``.
        """
        org = create_org(client, ALICE, "acme")
        invite(client, ALICE, org["id"], BOB, "org_auditor")
        view = client.get(
            f"/api/v1/organizations/{org['id']}/audit-events", headers=auth_headers(BOB)
        )
        assert view.status_code == 200, "auditor should still read the trail"
        response = export(client, BOB, org["id"])
        assert response.status_code == 403, response.text

    def test_non_member_gets_not_found(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "acme")
        response = export(client, CAROL, org["id"])
        assert response.status_code == 404, response.text


class TestExportIsAudited:
    def test_export_records_an_audit_exported_event(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "acme")
        assert export(client, ALICE, org["id"]).status_code == 200

        trail = client.get(
            f"/api/v1/organizations/{org['id']}/audit-events",
            headers=auth_headers(ALICE),
            params={"action": "audit.exported"},
        ).json()
        assert trail["meta"]["total"] == 1, "the export must appear in the trail it exported"
        event = trail["items"][0]
        assert event["action"] == "audit.exported"
        assert event["actor_user_id"] == ALICE

    def test_exported_event_records_the_filter_and_row_count(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "acme")
        create_unit(client, ALICE, org["id"], "eng")
        assert export(client, ALICE, org["id"], action="unit.created").status_code == 200

        trail = client.get(
            f"/api/v1/organizations/{org['id']}/audit-events",
            headers=auth_headers(ALICE),
            params={"action": "audit.exported"},
        ).json()
        metadata = trail["items"][0]["metadata"]
        assert metadata["filter_action"] == "unit.created"
        assert metadata["row_count"] == "1"

    def test_export_does_not_record_itself_in_its_own_body(self, client: TestClient) -> None:
        """The trail the caller receives must not already contain its own
        ``audit.exported`` row: the event is written after the read."""
        org = create_org(client, ALICE, "acme")
        response = export(client, ALICE, org["id"])
        actions = [row["action"] for row in parse_csv(response)]
        assert "audit.exported" not in actions


class TestExportFiltering:
    def test_filter_narrows_the_exported_rows(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "acme")
        create_unit(client, ALICE, org["id"], "eng")

        everything = parse_csv(export(client, ALICE, org["id"]))
        assert len(everything) >= 2

        only_units = parse_csv(export(client, ALICE, org["id"], action="unit.created"))
        assert [row["action"] for row in only_units] == ["unit.created"]

    def test_csv_body_parses_back_with_expected_columns(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "acme")
        response = export(client, ALICE, org["id"])
        reader = csv.DictReader(io.StringIO(response.text))
        assert reader.fieldnames == [
            "occurred_at",
            "action",
            "result",
            "actor_user_id",
            "resource_type",
            "resource_id",
            "correlation_id",
            "metadata",
        ]
        rows = list(reader)
        assert rows[0]["action"] == "organization.created"
        assert rows[0]["actor_user_id"] == ALICE

    def test_empty_org_still_yields_a_header_only_csv(self, client: TestClient) -> None:
        """Even a fresh org has a creation event, so filter it out to get zero
        rows and prove the header is still emitted."""
        org = create_org(client, ALICE, "acme")
        response = export(client, ALICE, org["id"], action="member.invited")
        rows = parse_csv(response)
        assert rows == []
        assert response.text.strip() == (
            "occurred_at,action,result,actor_user_id,resource_type,"
            "resource_id,correlation_id,metadata"
        )

    def test_since_and_until_bracket_the_window(self, client: TestClient) -> None:
        """``since``/``until`` must reach the query, not be dropped by the route.

        Both bounds are checked with values that exclude everything: a ``since``
        in the future and an ``until`` in the past each yield zero rows. A route
        that forgot to forward either parameter would ignore it and return the
        full trail, so a non-empty body here is the failure. (The window logic
        itself is the repository's, already covered by the viewer; this pins the
        *wiring* the export duplicated.)
        """
        org = create_org(client, ALICE, "acme")
        create_unit(client, ALICE, org["id"], "eng")

        future = export(client, ALICE, org["id"], since="2999-01-01T00:00:00Z")
        assert future.status_code == 200, future.text
        assert parse_csv(future) == [], "a future `since` must exclude every event"

        past = export(client, ALICE, org["id"], until="1999-01-01T00:00:00Z")
        assert past.status_code == 200, past.text
        assert parse_csv(past) == [], "a past `until` must exclude every event"

        # Sanity: without the bounds the same org does have rows, so the zeros
        # above prove the filter, not an empty trail.
        assert len(parse_csv(export(client, ALICE, org["id"]))) >= 2
