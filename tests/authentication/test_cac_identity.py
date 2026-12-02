"""CAC certificate validation and identity-mapping tests.

These cover the security cases the mission names: valid, expired, revoked,
untrusted issuer, invalid purpose, missing certificate, forged ingress headers,
unknown identity, inactive user, and the no-auto-provisioning rule.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.x509.oid import ExtendedKeyUsageOID

from notes_service.application.errors import AuthenticationError
from notes_service.domain.identity.assurance import AuthenticationAssurance
from notes_service.domain.identity.entities import ExternalIdentity
from notes_service.infrastructure.db.uow import SqlAlchemyUnitOfWork
from notes_service.infrastructure.identity.cac.certificate import (
    CacCertificateError,
    CacCertificateValidator,
)
from notes_service.infrastructure.identity.cac.provider import CacIdentityProvider
from notes_service.infrastructure.identity.cac.subject import CacIdentityHasher
from notes_service.infrastructure.identity.context import HeaderAuthenticationContext
from tests.authentication.cac_fixtures import TestCA, write_bundle, write_text
from tests.conftest import ALICE, DAVE

EDIPI = "1234567890"
PEPPER = "p" * 40
INGRESS_SECRET = "s" * 40


@pytest.fixture
def ca() -> TestCA:
    return TestCA()


@pytest.fixture
def other_ca() -> TestCA:
    return TestCA("Untrusted Test CA")


@pytest.fixture
def bundle(ca: TestCA, tmp_path) -> str:  # type: ignore[no-untyped-def]
    return write_bundle(str(tmp_path / "trusted-cas.pem"), ca)


@pytest.fixture
def hasher() -> CacIdentityHasher:
    return CacIdentityHasher(pepper=PEPPER)


def make_validator(
    bundle: str,
    *,
    revocation_mode: str = "none",
    revocation_failure_mode: str = "fail_closed",
    crl_path: str | None = None,
    revoked_serials: list[str] | None = None,
    identity_source: str = "subject_cn",
    require_client_auth_eku: bool = True,
) -> CacCertificateValidator:
    return CacCertificateValidator(
        trusted_ca_bundle_path=bundle,
        identity_source=identity_source,  # type: ignore[arg-type]
        edipi_pattern=r"(\d{10})",
        revocation_mode=revocation_mode,  # type: ignore[arg-type]
        revocation_failure_mode=revocation_failure_mode,  # type: ignore[arg-type]
        crl_path=crl_path,
        revoked_serials=revoked_serials,
        require_client_auth_eku=require_client_auth_eku,
    )


def issue_valid(ca: TestCA, *, edipi: str = EDIPI) -> str:
    return ca.issue(common_name=f"DOE.JOHN.{edipi}").pem


class TestCertificateValidation:
    def test_valid_trusted_certificate_yields_the_stable_identity(
        self, ca: TestCA, bundle: str
    ) -> None:
        validator = make_validator(bundle)
        result = validator.validate(issue_valid(ca))
        assert result.identity_reference == EDIPI
        assert result.serial_number > 0
        assert len(result.fingerprint_sha256) == 64

    def test_expired_certificate_is_rejected(self, ca: TestCA, bundle: str) -> None:
        now = datetime.now(UTC)
        expired = ca.issue(
            common_name=f"DOE.JOHN.{EDIPI}",
            not_before=now - timedelta(days=2),
            not_after=now - timedelta(days=1),
        ).pem
        with pytest.raises(CacCertificateError, match="expired"):
            make_validator(bundle).validate(expired)

    def test_not_yet_valid_certificate_is_rejected(self, ca: TestCA, bundle: str) -> None:
        now = datetime.now(UTC)
        future = ca.issue(
            common_name=f"DOE.JOHN.{EDIPI}",
            not_before=now + timedelta(days=1),
            not_after=now + timedelta(days=2),
        ).pem
        with pytest.raises(CacCertificateError, match="not yet valid"):
            make_validator(bundle).validate(future)

    def test_untrusted_issuer_is_rejected(self, other_ca: TestCA, bundle: str) -> None:
        untrusted = other_ca.issue(common_name=f"DOE.JOHN.{EDIPI}").pem
        with pytest.raises(CacCertificateError, match="not trusted"):
            make_validator(bundle).validate(untrusted)

    def test_invalid_purpose_is_rejected(self, ca: TestCA, bundle: str) -> None:
        server_only = ca.issue(
            common_name=f"DOE.JOHN.{EDIPI}",
            eku=[ExtendedKeyUsageOID.SERVER_AUTH],
        ).pem
        with pytest.raises(CacCertificateError, match="client authentication purpose"):
            make_validator(bundle).validate(server_only)

    def test_missing_certificate_is_rejected(self, bundle: str) -> None:
        with pytest.raises(CacCertificateError, match="no client certificate"):
            make_validator(bundle).validate("")

    def test_malformed_certificate_is_rejected(self, bundle: str) -> None:
        with pytest.raises(CacCertificateError, match="could not be parsed"):
            make_validator(bundle).validate("-----BEGIN CERTIFICATE-----\nnope\n")

    def test_statically_revoked_serial_is_rejected(self, ca: TestCA, bundle: str) -> None:
        issued = ca.issue(common_name=f"DOE.JOHN.{EDIPI}")
        validator = make_validator(bundle, revoked_serials=[hex(issued.serial_number)])
        with pytest.raises(CacCertificateError, match="revoked"):
            validator.validate(issued.pem)

    def test_crl_revoked_certificate_is_rejected(self, ca: TestCA, bundle: str, tmp_path) -> None:  # type: ignore[no-untyped-def]
        issued = ca.issue(common_name=f"DOE.JOHN.{EDIPI}")
        crl_path = write_text(str(tmp_path / "revocations.crl"), ca.crl([issued.serial_number]))
        validator = make_validator(bundle, revocation_mode="crl", crl_path=crl_path)
        with pytest.raises(CacCertificateError, match="revoked"):
            validator.validate(issued.pem)

    def test_crl_from_another_issuer_does_not_cover_the_certificate(
        self, ca: TestCA, other_ca: TestCA, bundle: str, tmp_path
    ) -> None:  # type: ignore[no-untyped-def]
        issued = ca.issue(common_name=f"DOE.JOHN.{EDIPI}")
        crl_path = write_text(
            str(tmp_path / "other-issuer.crl"), other_ca.crl([issued.serial_number])
        )
        validator = make_validator(bundle, revocation_mode="crl", crl_path=crl_path)
        # A serial collision in another authority's CRL must not revoke this
        # certificate, and must not be read as proof that it is still valid.
        with pytest.raises(CacCertificateError, match="does not cover"):
            validator.validate(issued.pem)

    def test_crl_with_an_invalid_signature_is_refused(
        self, ca: TestCA, other_ca: TestCA, bundle: str, tmp_path
    ) -> None:  # type: ignore[no-untyped-def]
        issued = ca.issue(common_name=f"DOE.JOHN.{EDIPI}")
        # Right issuer name, wrong key: a replaced file must not be accepted as
        # revocation data for this CA.
        crl_path = write_text(str(tmp_path / "forged.crl"), ca.crl([], signer=other_ca))
        validator = make_validator(bundle, revocation_mode="crl", crl_path=crl_path)
        with pytest.raises(CacCertificateError, match="not signed"):
            validator.validate(issued.pem)

    def test_stale_crl_fails_closed(self, ca: TestCA, bundle: str, tmp_path) -> None:  # type: ignore[no-untyped-def]
        issued = ca.issue(common_name=f"DOE.JOHN.{EDIPI}")
        crl_path = write_text(
            str(tmp_path / "stale.crl"),
            ca.crl([], next_update_in_days=-1, last_update_days_ago=10),
        )
        validator = make_validator(bundle, revocation_mode="crl", crl_path=crl_path)
        with pytest.raises(CacCertificateError, match="stale"):
            validator.validate(issued.pem)

    def test_stale_crl_fails_open_when_configured(self, ca: TestCA, bundle: str, tmp_path) -> None:  # type: ignore[no-untyped-def]
        issued = ca.issue(common_name=f"DOE.JOHN.{EDIPI}")
        crl_path = write_text(
            str(tmp_path / "stale.crl"),
            ca.crl([], next_update_in_days=-1, last_update_days_ago=10),
        )
        validator = make_validator(
            bundle,
            revocation_mode="crl",
            revocation_failure_mode="fail_open",
            crl_path=crl_path,
        )
        assert validator.validate(issued.pem).identity_reference == EDIPI

    def test_identity_can_be_read_from_the_san_upn(self, ca: TestCA, bundle: str) -> None:
        issued = ca.issue(
            common_name="DOE.JOHN",
            san_other_name=f"doe.john.{EDIPI}@mil",
        )
        validator = make_validator(bundle, identity_source="san_upn")
        assert validator.validate(issued.pem).identity_reference == EDIPI

    def test_certificate_without_a_usable_identity_is_rejected(
        self, ca: TestCA, bundle: str
    ) -> None:
        issued = ca.issue(common_name="DOE.JOHN.NO-EDIPI")
        with pytest.raises(CacCertificateError, match="no usable identity"):
            make_validator(bundle).validate(issued.pem)

    def test_self_signed_development_certificate_is_refused_without_the_flag(
        self, tmp_path
    ) -> None:  # type: ignore[no-untyped-def]
        dev_ca = TestCA("Development")
        issued = dev_ca.issue(common_name=f"DOE.JOHN.{EDIPI}", self_signed=True)
        # The bundle trusts the development CA, but this certificate is signed by
        # its own key, so it is not part of that chain.
        bundle_path = write_bundle(str(tmp_path / "dev-ca.pem"), dev_ca)
        validator = make_validator(bundle_path)
        with pytest.raises(CacCertificateError, match="not trusted"):
            validator.validate(issued.pem)

    def test_self_signed_development_certificate_is_allowed_with_the_flag(self, tmp_path) -> None:  # type: ignore[no-untyped-def]
        dev_ca = TestCA("Development")
        issued = dev_ca.issue(common_name=f"DOE.JOHN.{EDIPI}", self_signed=True)
        validator = CacCertificateValidator(
            trusted_ca_bundle_path=None,
            identity_source="subject_cn",
            edipi_pattern=r"(\d{10})",
            allow_development_certificate=True,
        )
        assert validator.validate(issued.pem).identity_reference == EDIPI

    def test_missing_ca_bundle_is_refused_without_development_mode(self) -> None:
        with pytest.raises(ValueError, match="trusted CA bundle"):
            CacCertificateValidator(
                trusted_ca_bundle_path=None,
                identity_source="subject_cn",
                edipi_pattern=r"(\d{10})",
            )


class TestIdentityHasher:
    def test_subject_is_stable_and_does_not_contain_the_edipi(
        self, hasher: CacIdentityHasher
    ) -> None:
        first = hasher.opaque_subject(EDIPI)
        assert first == hasher.opaque_subject(EDIPI)
        assert EDIPI not in first
        assert first.startswith("cac:v1:")

    def test_different_peppers_produce_different_subjects(self) -> None:
        one = CacIdentityHasher(pepper="a" * 40).opaque_subject(EDIPI)
        two = CacIdentityHasher(pepper="b" * 40).opaque_subject(EDIPI)
        assert one != two

    def test_short_pepper_is_refused(self) -> None:
        with pytest.raises(ValueError):
            CacIdentityHasher(pepper="short")


def make_provider(
    *,
    ca: TestCA,
    bundle: str,
    hasher: CacIdentityHasher,
    uow_factory,
    trusted_addresses: list[str] | None = None,
    secret: str = INGRESS_SECRET,
) -> CacIdentityProvider:
    validator = CacCertificateValidator(
        trusted_ca_bundle_path=bundle,
        identity_source="subject_cn",
        edipi_pattern=r"(\d{10})",
    )
    return CacIdentityProvider(
        uow_factory=uow_factory,
        validator=validator,
        hasher=hasher,
        trusted_ingress_addresses=trusted_addresses or ["testclient"],
        ingress_shared_secret=secret,
        ingress_secret_header="X-CAC-Ingress-Auth",
        certificate_header="X-Client-Certificate",
        certificate_verified_header="X-Client-Cert-Verified",
    )


def link_cac(uow_factory, *, user_id: str, hasher: CacIdentityHasher, edipi: str = EDIPI) -> None:
    with uow_factory() as uow:
        uow.external_identities.add(
            ExternalIdentity.link(
                user_id=_user_id(user_id),
                provider="cac",
                subject=hasher.opaque_subject(edipi),
            )
        )
        uow.commit()


def _user_id(value: str):  # type: ignore[no-untyped-def]
    from notes_service.domain.identity.value_objects import UserId

    return UserId(value)


def context_for(
    issued_pem: str,
    *,
    address: str = "testclient",
    secret: str = INGRESS_SECRET,
    verified: str | None = "SUCCESS",
) -> HeaderAuthenticationContext:
    from urllib.parse import quote

    headers = {
        "x-cac-ingress-auth": secret,
        "x-client-certificate": quote(issued_pem, safe=""),
    }
    if verified is not None:
        headers["x-client-cert-verified"] = verified
    return HeaderAuthenticationContext(client_address=address, headers=headers)


class TestCacIdentityProvider:
    def test_valid_certificate_authenticates_as_the_associated_user(
        self, ca: TestCA, bundle: str, hasher: CacIdentityHasher, session_factory, seeded
    ) -> None:  # type: ignore[no-untyped-def]
        uow_factory = lambda: SqlAlchemyUnitOfWork(session_factory)  # noqa: E731
        link_cac(uow_factory, user_id=ALICE, hasher=hasher)
        provider = make_provider(ca=ca, bundle=bundle, hasher=hasher, uow_factory=uow_factory)

        principal = provider.authenticate(context_for(issue_valid(ca)))

        assert str(principal.user_id) == ALICE
        assert principal.provider == "cac"
        assert principal.assurance is AuthenticationAssurance.MULTI_FACTOR
        assert EDIPI not in principal.subject

    def test_unassociated_certificate_is_denied_and_creates_no_user(
        self, ca: TestCA, bundle: str, hasher: CacIdentityHasher, session_factory, seeded
    ) -> None:  # type: ignore[no-untyped-def]
        uow_factory = lambda: SqlAlchemyUnitOfWork(session_factory)  # noqa: E731
        provider = make_provider(ca=ca, bundle=bundle, hasher=hasher, uow_factory=uow_factory)

        with pytest.raises(AuthenticationError, match="no local account"):
            provider.authenticate(context_for(issue_valid(ca)))

        with uow_factory() as uow:
            assert (
                uow.external_identities.find_by_provider_subject(_provider_subject(hasher)) is None
            )

    def test_inactive_user_is_denied(
        self, ca: TestCA, bundle: str, hasher: CacIdentityHasher, session_factory, seeded
    ) -> None:  # type: ignore[no-untyped-def]
        uow_factory = lambda: SqlAlchemyUnitOfWork(session_factory)  # noqa: E731
        link_cac(uow_factory, user_id=DAVE, hasher=hasher)  # Dave is suspended
        provider = make_provider(ca=ca, bundle=bundle, hasher=hasher, uow_factory=uow_factory)

        with pytest.raises(AuthenticationError, match="inactive"):
            provider.authenticate(context_for(issue_valid(ca)))

    def test_wrong_ingress_secret_is_rejected(
        self, ca: TestCA, bundle: str, hasher: CacIdentityHasher, session_factory, seeded
    ) -> None:  # type: ignore[no-untyped-def]
        uow_factory = lambda: SqlAlchemyUnitOfWork(session_factory)  # noqa: E731
        link_cac(uow_factory, user_id=ALICE, hasher=hasher)
        provider = make_provider(ca=ca, bundle=bundle, hasher=hasher, uow_factory=uow_factory)

        with pytest.raises(AuthenticationError, match="ingress secret"):
            provider.authenticate(context_for(issue_valid(ca), secret="wrong"))

    def test_untrusted_source_address_is_rejected(
        self, ca: TestCA, bundle: str, hasher: CacIdentityHasher, session_factory, seeded
    ) -> None:  # type: ignore[no-untyped-def]
        uow_factory = lambda: SqlAlchemyUnitOfWork(session_factory)  # noqa: E731
        link_cac(uow_factory, user_id=ALICE, hasher=hasher)
        provider = make_provider(ca=ca, bundle=bundle, hasher=hasher, uow_factory=uow_factory)

        with pytest.raises(AuthenticationError, match="trusted ingress"):
            provider.authenticate(context_for(issue_valid(ca), address="10.0.0.9"))

    def test_ingress_failure_assertion_is_rejected(
        self, ca: TestCA, bundle: str, hasher: CacIdentityHasher, session_factory, seeded
    ) -> None:  # type: ignore[no-untyped-def]
        uow_factory = lambda: SqlAlchemyUnitOfWork(session_factory)  # noqa: E731
        link_cac(uow_factory, user_id=ALICE, hasher=hasher)
        provider = make_provider(ca=ca, bundle=bundle, hasher=hasher, uow_factory=uow_factory)

        with pytest.raises(AuthenticationError, match="did not verify"):
            provider.authenticate(context_for(issue_valid(ca), verified="FAILED"))

    def test_missing_certificate_header_is_rejected(
        self, ca: TestCA, bundle: str, hasher: CacIdentityHasher, session_factory, seeded
    ) -> None:  # type: ignore[no-untyped-def]
        uow_factory = lambda: SqlAlchemyUnitOfWork(session_factory)  # noqa: E731
        provider = make_provider(ca=ca, bundle=bundle, hasher=hasher, uow_factory=uow_factory)
        context = HeaderAuthenticationContext(
            client_address="testclient",
            headers={"x-cac-ingress-auth": INGRESS_SECRET},
        )
        with pytest.raises(AuthenticationError, match="no client certificate"):
            provider.authenticate(context)

    def test_no_edipi_or_certificate_is_written_to_logs(
        self,
        ca: TestCA,
        bundle: str,
        hasher: CacIdentityHasher,
        session_factory,
        seeded,
        caplog,
    ) -> None:  # type: ignore[no-untyped-def]
        uow_factory = lambda: SqlAlchemyUnitOfWork(session_factory)  # noqa: E731
        link_cac(uow_factory, user_id=ALICE, hasher=hasher)
        provider = make_provider(ca=ca, bundle=bundle, hasher=hasher, uow_factory=uow_factory)
        issued = ca.issue(common_name=f"DOE.JOHN.{EDIPI}")

        with caplog.at_level(logging.DEBUG):
            provider.authenticate(context_for(issued.pem))

        assert EDIPI not in caplog.text
        assert "BEGIN CERTIFICATE" not in caplog.text


def _provider_subject(hasher: CacIdentityHasher):  # type: ignore[no-untyped-def]
    from notes_service.domain.identity.value_objects import ProviderSubject

    return ProviderSubject(provider="cac", subject=hasher.opaque_subject(EDIPI))
