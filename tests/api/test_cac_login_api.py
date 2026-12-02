"""HTTP tests for CAC login, association, sessions and fail-closed behaviour.

These exercise the full flow through the application: an administrator associates
an existing member with a CAC, a trusted ingress assertion authenticates that
member, and the resulting cookie is the *same* session the OIDC flow issues.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from notes_service.bootstrap.config import DatabaseProvider, Environment, Settings
from notes_service.domain.identity.session import hash_session_token
from notes_service.infrastructure.db.uow import SqlAlchemyUnitOfWork
from notes_service.infrastructure.identity.cac.subject import CacIdentityHasher
from tests.authentication.cac_fixtures import TestCA, write_bundle
from tests.conftest import ALICE, BOB, DAVE, auth_headers

EDIPI = "1234567890"
BOB_EDIPI = "9876543210"
DAVE_EDIPI = "5555555555"
PEPPER = "p" * 40
INGRESS_SECRET = "s" * 40


@pytest.fixture(scope="module")
def ca() -> TestCA:
    return TestCA()


@pytest.fixture(scope="module")
def bundle_path(ca: TestCA, tmp_path_factory) -> str:  # type: ignore[no-untyped-def]
    return write_bundle(str(tmp_path_factory.mktemp("cac") / "trusted-cas.pem"), ca)


@pytest.fixture(scope="module")
def revoked_certificate(ca: TestCA):  # type: ignore[no-untyped-def]
    return ca.issue(common_name=f"DOE.REVOKED.{EDIPI}")


@pytest.fixture
def settings(bundle_path: str, revoked_certificate) -> Settings:  # type: ignore[no-untyped-def]
    return Settings(
        environment=Environment.TESTING,
        database_provider=DatabaseProvider.SQLITE,
        database_url="sqlite://",
        auth_demo_enabled=True,
        rate_limit_enabled=False,
        log_json=False,
        log_level="WARNING",
        cors_allow_origins=["http://localhost:3000"],
        auth_cac_enabled=True,
        cac_trusted_ca_bundle_path=bundle_path,
        cac_trusted_ingress_addresses=["testclient"],
        cac_ingress_shared_secret=INGRESS_SECRET,
        cac_identity_pepper=PEPPER,
        cac_revoked_serials=[hex(revoked_certificate.serial_number)],
    )


def create_org(client: TestClient, owner: str, slug: str) -> dict:
    response = client.post(
        "/api/v1/organizations",
        headers=auth_headers(owner),
        json={"name": slug.title(), "slug": slug},
    )
    assert response.status_code == 201, response.text
    return response.json()


def invite(client: TestClient, org_id: str, user_id: str, role: str = "org_member") -> dict:
    response = client.post(
        f"/api/v1/organizations/{org_id}/members",
        headers=auth_headers(ALICE),
        json={"user_id": user_id, "role": role},
    )
    assert response.status_code == 201, response.text
    return response.json()


def membership_id_for(client: TestClient, org_id: str, user_id: str) -> str:
    response = client.get(
        f"/api/v1/organizations/{org_id}/members",
        headers=auth_headers(ALICE),
    )
    assert response.status_code == 200, response.text
    for item in response.json()["items"]:
        if item["user_id"] == user_id:
            return item["id"]
    raise AssertionError(f"no membership for {user_id}")


def associate(client: TestClient, org_id: str, user_id: str, edipi: str, actor: str = ALICE):
    return client.post(
        f"/api/v1/organizations/{org_id}/members/{user_id}/cac-identity",
        headers=auth_headers(actor),
        json={"edipi": edipi},
    )


def ingress_headers(
    certificate_pem: str,
    *,
    secret: str = INGRESS_SECRET,
    verified: str = "SUCCESS",
) -> dict[str, str]:
    from urllib.parse import quote

    return {
        "X-CAC-Ingress-Auth": secret,
        "X-Client-Certificate": quote(certificate_pem, safe=""),
        "X-Client-Cert-Verified": verified,
    }


def cac_login(client: TestClient, certificate_pem: str, **kwargs: str):  # type: ignore[no-untyped-def]
    return client.get(
        "/api/v1/auth/cac/login",
        headers=ingress_headers(certificate_pem, **kwargs),
        follow_redirects=False,
    )


def session_cookie(response) -> str:  # type: ignore[no-untyped-def]
    token = response.cookies.get("notes_session")
    assert token, f"expected a session cookie, got {response.status_code}: {response.text}"
    return token


class TestCacLoginFlow:
    def test_methods_reports_cac_available(self, client: TestClient) -> None:
        response = client.get("/api/v1/auth/methods")
        assert response.status_code == 200
        assert response.json() == {
            "cac_enabled": True,
            "oidc_login_enabled": False,
            "demo_enabled": True,
        }

    def test_valid_cac_authenticates_the_existing_account_and_preserves_data(
        self, client: TestClient, ca: TestCA, session_factory
    ) -> None:  # type: ignore[no-untyped-def]
        org = create_org(client, ALICE, "cac-flow")
        created = client.post(
            "/api/v1/notes",
            headers=auth_headers(ALICE),
            json={"title": "Existing note", "content": "<p>before CAC</p>"},
        )
        assert created.status_code == 201, created.text
        note_id = created.json()["id"]

        linked = associate(client, org["id"], ALICE, EDIPI)
        assert linked.status_code == 201, linked.text
        # The stored subject is opaque; the EDIPI is not echoed back.
        assert EDIPI not in linked.text
        assert linked.json()["provider"] == "cac"

        issued = ca.issue(common_name=f"DOE.ALICE.{EDIPI}")
        login = cac_login(client, issued.pem)
        assert login.status_code == 303, login.text
        token = session_cookie(login)

        me = client.get("/api/v1/me", headers={"Cookie": f"notes_session={token}"})
        assert me.status_code == 200, me.text
        assert me.json()["id"] == ALICE
        assert me.json()["email"] == "alice@example.com"

        listed = client.get("/api/v1/notes", headers={"Cookie": f"notes_session={token}"})
        assert listed.status_code == 200, listed.text
        assert note_id in [item["id"] for item in listed.json()["items"]]

        note = client.get(f"/api/v1/notes/{note_id}", headers={"Cookie": f"notes_session={token}"})
        assert note.status_code == 200, note.text
        assert note.json()["content"] == "<p>before CAC</p>"

    def test_demo_authentication_still_works_in_a_cac_deployment(self, client: TestClient) -> None:
        response = client.get("/api/v1/me", headers=auth_headers(ALICE))
        assert response.status_code == 200
        assert response.json()["id"] == ALICE

    def test_unassociated_cac_is_denied_and_creates_no_user(
        self, client: TestClient, ca: TestCA, session_factory
    ) -> None:  # type: ignore[no-untyped-def]
        with SqlAlchemyUnitOfWork(session_factory) as uow:
            before = uow.users.count()

        issued = ca.issue(common_name=f"DOE.UNKNOWN.{EDIPI}")
        login = cac_login(client, issued.pem)
        assert login.status_code == 401
        assert login.json()["error"]["code"] == "unauthenticated"

        with SqlAlchemyUnitOfWork(session_factory) as uow:
            assert uow.users.count() == before

    def test_expired_certificate_fails_closed(self, client: TestClient, ca: TestCA) -> None:
        now = datetime.now(UTC)
        issued = ca.issue(
            common_name=f"DOE.ALICE.{EDIPI}",
            not_before=now - timedelta(days=2),
            not_after=now - timedelta(days=1),
        )
        assert cac_login(client, issued.pem).status_code == 401

    def test_revoked_certificate_fails_closed(
        self, client: TestClient, revoked_certificate
    ) -> None:  # type: ignore[no-untyped-def]
        assert cac_login(client, revoked_certificate.pem).status_code == 401

    def test_untrusted_issuer_fails_closed(self, client: TestClient, ca: TestCA) -> None:
        rogue = TestCA("Rogue CA")
        issued = rogue.issue(common_name=f"DOE.ALICE.{EDIPI}")
        assert cac_login(client, issued.pem).status_code == 401

    def test_invalid_purpose_fails_closed(self, client: TestClient, ca: TestCA) -> None:
        from cryptography.x509.oid import ExtendedKeyUsageOID

        issued = ca.issue(
            common_name=f"DOE.ALICE.{EDIPI}",
            eku=[ExtendedKeyUsageOID.SERVER_AUTH],
        )
        assert cac_login(client, issued.pem).status_code == 401

    def test_missing_certificate_fails_closed(self, client: TestClient) -> None:
        response = client.get(
            "/api/v1/auth/cac/login",
            headers={"X-CAC-Ingress-Auth": INGRESS_SECRET},
            follow_redirects=False,
        )
        assert response.status_code == 401

    def test_forged_certificate_header_without_the_ingress_secret_is_rejected(
        self, client: TestClient, ca: TestCA
    ) -> None:
        issued = ca.issue(common_name=f"DOE.ALICE.{EDIPI}")
        response = client.get(
            "/api/v1/auth/cac/login",
            headers={
                "X-Client-Certificate": ingress_headers(issued.pem)["X-Client-Certificate"],
                "X-Client-Cert-Verified": "SUCCESS",
            },
            follow_redirects=False,
        )
        assert response.status_code == 401

    def test_forged_cac_header_does_not_downgrade_to_demo(
        self, client: TestClient, ca: TestCA
    ) -> None:
        issued = ca.issue(common_name=f"DOE.ALICE.{EDIPI}")
        response = client.get(
            "/api/v1/me",
            headers={
                "X-Client-Certificate": ingress_headers(issued.pem)["X-Client-Certificate"],
                "X-Demo-User-ID": ALICE,
            },
        )
        # A presented CAC assertion is authoritative and invalid here, so the
        # request must not silently become Alice through the demo header.
        assert response.status_code == 401

    def test_ingress_failure_assertion_is_rejected(self, client: TestClient, ca: TestCA) -> None:
        issued = ca.issue(common_name=f"DOE.ALICE.{EDIPI}")
        assert cac_login(client, issued.pem, verified="FAILED").status_code == 401

    def test_inactive_existing_user_is_denied(self, client: TestClient, ca: TestCA) -> None:
        org = create_org(client, ALICE, "inactive-cac")
        invite(client, org["id"], DAVE)
        linked = associate(client, org["id"], DAVE, DAVE_EDIPI)
        assert linked.status_code == 201, linked.text

        issued = ca.issue(common_name=f"DOE.DAVE.{DAVE_EDIPI}")
        assert cac_login(client, issued.pem).status_code == 401

    def test_suspended_membership_is_denied(self, client: TestClient, ca: TestCA) -> None:
        org = create_org(client, ALICE, "suspended-cac")
        invite(client, org["id"], BOB)
        linked = associate(client, org["id"], BOB, BOB_EDIPI)
        assert linked.status_code == 201, linked.text

        membership_id = membership_id_for(client, org["id"], BOB)
        suspended = client.post(
            f"/api/v1/organizations/{org['id']}/members/{membership_id}/suspend",
            headers=auth_headers(ALICE),
        )
        assert suspended.status_code == 200, suspended.text

        issued = ca.issue(common_name=f"DOE.BOB.{BOB_EDIPI}")
        assert cac_login(client, issued.pem).status_code == 401

    def test_logout_revokes_the_session(self, client: TestClient, ca: TestCA) -> None:
        org = create_org(client, ALICE, "logout-cac")
        assert associate(client, org["id"], ALICE, EDIPI).status_code == 201

        issued = ca.issue(common_name=f"DOE.ALICE.{EDIPI}")
        token = session_cookie(cac_login(client, issued.pem))
        headers = {"Cookie": f"notes_session={token}"}
        assert client.get("/api/v1/me", headers=headers).status_code == 200

        assert (
            client.post(
                "/api/v1/auth/logout",
                headers={**headers, "Origin": "http://testserver"},
            ).status_code
            == 204
        )
        assert client.get("/api/v1/me", headers=headers).status_code == 401

    def test_expired_session_is_denied(
        self, client: TestClient, ca: TestCA, session_factory
    ) -> None:  # type: ignore[no-untyped-def]
        org = create_org(client, ALICE, "expiry-cac")
        assert associate(client, org["id"], ALICE, EDIPI).status_code == 201

        issued = ca.issue(common_name=f"DOE.ALICE.{EDIPI}")
        token = session_cookie(cac_login(client, issued.pem))

        # Expire the stored session on the idle clock, the same way time would.
        with SqlAlchemyUnitOfWork(session_factory) as uow:
            session = uow.sessions.get_by_token_hash(hash_session_token(token))
            assert session is not None
            session.idle_expires_at = datetime.now(UTC) - timedelta(minutes=1)
            uow.sessions.save(session)
            uow.commit()

        response = client.get("/api/v1/me", headers={"Cookie": f"notes_session={token}"})
        assert response.status_code == 401


class TestCacAssociation:
    def test_association_requires_manage_memberships(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "cac-perms")
        invite(client, org["id"], BOB)
        response = associate(client, org["id"], BOB, BOB_EDIPI, actor=BOB)
        assert response.status_code == 403

    def test_generic_identity_endpoint_refuses_the_cac_provider(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "cac-generic")
        invite(client, org["id"], BOB)
        response = client.post(
            f"/api/v1/organizations/{org['id']}/members/{BOB}/identities",
            headers=auth_headers(ALICE),
            json={"provider": "cac", "subject": "anything"},
        )
        assert response.status_code == 422

    def test_invalid_edipi_is_rejected_without_echoing_it(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "cac-invalid")
        invite(client, org["id"], BOB)
        response = associate(client, org["id"], BOB, "not-an-edipi")
        assert response.status_code == 422
        assert "not-an-edipi" not in response.text

    def test_association_is_idempotent(self, client: TestClient) -> None:
        org = create_org(client, ALICE, "cac-idempotent")
        invite(client, org["id"], BOB)
        first = associate(client, org["id"], BOB, BOB_EDIPI)
        second = associate(client, org["id"], BOB, BOB_EDIPI)
        assert first.status_code == 201
        assert second.status_code == 201
        assert first.json()["id"] == second.json()["id"]

    def test_association_stores_only_the_opaque_subject(
        self, client: TestClient, session_factory
    ) -> None:  # type: ignore[no-untyped-def]
        org = create_org(client, ALICE, "cac-opaque")
        invite(client, org["id"], BOB)
        assert associate(client, org["id"], BOB, BOB_EDIPI).status_code == 201

        expected = CacIdentityHasher(pepper=PEPPER).opaque_subject(BOB_EDIPI)
        with SqlAlchemyUnitOfWork(session_factory) as uow:
            from notes_service.domain.identity.value_objects import ProviderSubject

            identity = uow.external_identities.find_by_provider_subject(
                ProviderSubject(provider="cac", subject=expected)
            )
            assert identity is not None
            assert identity.subject == expected
            assert BOB_EDIPI not in identity.subject
