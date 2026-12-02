"""CAC identity provider.

The browser presents a client certificate during the TLS handshake. A trusted
ingress validates it, then forwards the certificate and a shared secret to this
service over a protected internal channel. This adapter is the only code that
turns that assertion into a :class:`Principal`.

Security properties:

* The assertion is accepted only from a configured ingress address **and** with
  the configured shared secret. A client-supplied identity header on its own
  never authenticates, and a forged one fails closed rather than falling through
  to demo authentication (the routing provider treats any CAC header as
  authoritative).
* The forwarded certificate is re-validated (chain, validity, purpose,
  revocation). Trusting the ingress's assertion without checking it would make a
  proxy misconfiguration an authentication bypass.
* The certificate identity (EDIPI) is hashed with a deployment pepper before it
  is looked up. It is never stored raw, returned in a response, or logged.
* There is no auto-provisioning. A verified certificate that is not already
  associated with an existing user is denied, exactly as an unlinked OIDC
  subject is.
* The associated user must still be active and hold tenant access, the same rule
  every other authentication path applies.
"""

from __future__ import annotations

import hmac
from collections.abc import Callable
from ipaddress import ip_address, ip_network
from urllib.parse import unquote

from notes_service.application.errors import AuthenticationError
from notes_service.application.ports.identity import AuthenticationContext
from notes_service.application.ports.repositories import UnitOfWork
from notes_service.application.use_cases.tenant_access import ensure_tenant_access
from notes_service.domain.identity.assurance import AuthenticationAssurance
from notes_service.domain.identity.principal import Principal
from notes_service.domain.identity.value_objects import ProviderSubject
from notes_service.infrastructure.identity.cac.certificate import (
    CacCertificateError,
    CacCertificateValidator,
)
from notes_service.infrastructure.identity.cac.subject import CacIdentityHasher


class CacIdentityProvider:
    """Authenticate a request from a verified CAC client certificate."""

    def __init__(
        self,
        *,
        uow_factory: Callable[[], UnitOfWork],
        validator: CacCertificateValidator,
        hasher: CacIdentityHasher,
        provider_name: str = "cac",
        trusted_ingress_addresses: list[str],
        ingress_shared_secret: str,
        ingress_secret_header: str,
        certificate_header: str,
        certificate_verified_header: str,
        enabled: bool = True,
    ) -> None:
        if enabled and not trusted_ingress_addresses:
            raise ValueError("CAC provider requires at least one trusted ingress address")
        if enabled and not ingress_shared_secret:
            raise ValueError("CAC provider requires an ingress shared secret")
        self._uow_factory = uow_factory
        self._validator = validator
        self._hasher = hasher
        self._provider_name = provider_name
        self._trusted_ingress_addresses = tuple(
            entry.strip() for entry in trusted_ingress_addresses if entry.strip()
        )
        self._ingress_shared_secret = ingress_shared_secret.encode("utf-8")
        self._secret_header = ingress_secret_header.lower()
        self._certificate_header = certificate_header.lower()
        self._verified_header = certificate_verified_header.lower()
        self._enabled = enabled

    @property
    def name(self) -> str:
        return self._provider_name

    def authenticate(self, context: AuthenticationContext) -> Principal:
        if not self._enabled:
            raise AuthenticationError("CAC authentication is disabled")

        self._assert_trusted_ingress(context)

        verified = context.headers.get(self._verified_header)
        if verified is not None and verified.strip().upper() != "SUCCESS":
            # The ingress rejected the certificate (expired, untrusted, ...).
            # Never fall through to another mechanism.
            raise AuthenticationError("the ingress did not verify the client certificate")

        raw_certificate = context.headers.get(self._certificate_header)
        if not raw_certificate:
            raise AuthenticationError("no client certificate was presented")

        try:
            certificate = self._validator.validate(unquote(raw_certificate))
        except CacCertificateError as exc:
            # The reason is deliberately coarse and contains no certificate
            # data; the presentation layer reports a generic 401.
            raise AuthenticationError(str(exc)) from exc

        subject = self._hasher.opaque_subject(certificate.identity_reference)

        with self._uow_factory() as uow:
            identity = uow.external_identities.find_by_provider_subject(
                ProviderSubject(provider=self._provider_name, subject=subject)
            )
            if identity is None:
                # No auto-provisioning: a valid CAC is not an entitlement to an
                # account. An administrator must associate it first.
                raise AuthenticationError(
                    "no local account is associated with this certificate identity"
                )
            user = uow.users.get(identity.user_id)
            if user is None or not user.is_active:
                raise AuthenticationError("associated account is missing or inactive")
            # The association is not an entitlement to a tenant either.
            ensure_tenant_access(uow, user_id=str(user.id))

            return Principal(
                user_id=user.id,
                email=user.email,
                display_name=user.display_name,
                provider=self._provider_name,
                subject=subject,
                claims={"mechanism": "cac"},
                assurance=AuthenticationAssurance.MULTI_FACTOR,
            )

    def _assert_trusted_ingress(self, context: AuthenticationContext) -> None:
        address = context.client_address
        if not address or not self._address_is_trusted(address):
            raise AuthenticationError(
                "CAC certificate assertions are only accepted from the trusted ingress"
            )

        presented = context.headers.get(self._secret_header, "")
        if not presented or not hmac.compare_digest(
            presented.encode("utf-8"), self._ingress_shared_secret
        ):
            raise AuthenticationError("CAC certificate assertion did not carry the ingress secret")

    def _address_is_trusted(self, address: str) -> bool:
        if address in self._trusted_ingress_addresses:
            # A literal name (the ASGI test client uses "testclient").
            return True
        try:
            candidate = ip_address(address)
        except ValueError:
            return False
        for entry in self._trusted_ingress_addresses:
            try:
                if candidate in ip_network(entry, strict=False):
                    return True
            except ValueError:
                continue
        return False


__all__ = ["CacIdentityProvider"]
