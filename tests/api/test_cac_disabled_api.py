"""CAC must be invisible when it is not enabled.

The default test app has no CAC configuration. These tests pin that a
deployment which never opted in does not advertise a login button, a login
endpoint, or an association endpoint -- even if a caller sends the headers.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import ALICE, BOB, auth_headers


def test_methods_reports_cac_disabled(client: TestClient) -> None:
    response = client.get("/api/v1/auth/methods")
    assert response.status_code == 200
    assert response.json() == {
        "cac_enabled": False,
        "oidc_login_enabled": False,
        "demo_enabled": True,
    }


def test_cac_login_endpoint_is_absent(client: TestClient) -> None:
    response = client.get(
        "/api/v1/auth/cac/login",
        headers={
            "X-CAC-Ingress-Auth": "s" * 40,
            "X-Client-Certificate": "not-a-certificate",
            "X-Client-Cert-Verified": "SUCCESS",
        },
        follow_redirects=False,
    )
    assert response.status_code == 404


def test_cac_association_endpoint_is_absent(client: TestClient) -> None:
    org = client.post(
        "/api/v1/organizations",
        headers=auth_headers(ALICE),
        json={"name": "No CAC", "slug": "no-cac"},
    ).json()
    client.post(
        f"/api/v1/organizations/{org['id']}/members",
        headers=auth_headers(ALICE),
        json={"user_id": BOB, "role": "org_member"},
    )
    response = client.post(
        f"/api/v1/organizations/{org['id']}/members/{BOB}/cac-identity",
        headers=auth_headers(ALICE),
        json={"edipi": "1234567890"},
    )
    assert response.status_code == 404


def test_generic_identity_link_still_refuses_the_reserved_cac_provider(
    client: TestClient,
) -> None:
    org = client.post(
        "/api/v1/organizations",
        headers=auth_headers(ALICE),
        json={"name": "Reserved", "slug": "reserved"},
    ).json()
    client.post(
        f"/api/v1/organizations/{org['id']}/members",
        headers=auth_headers(ALICE),
        json={"user_id": BOB, "role": "org_member"},
    )
    response = client.post(
        f"/api/v1/organizations/{org['id']}/members/{BOB}/identities",
        headers=auth_headers(ALICE),
        json={"provider": "cac", "subject": "anything"},
    )
    assert response.status_code == 422
