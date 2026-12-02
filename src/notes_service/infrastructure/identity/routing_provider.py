"""Composite identity provider that routes between OIDC, CAC, session and demo.

Routing rule (important for security):

* If an ``Authorization: Bearer`` header is present, the request is treated as
  an OIDC request. A failure there is final — the request is **never** retried
  against demo authentication. This prevents a caller from downgrading a
  rejected token into a demo identity.
* A presented session cookie is authoritative: if it is invalid the request is
  rejected, never downgraded to the demo header or to a CAC assertion.
* If any CAC assertion header is present, the CAC provider handles the request.
  A failure there is final for the same reason: a forged certificate header must
  not become a demo identity.
* Only when none of the above is present does the provider consult the demo
  provider (if enabled), keyed off ``X-Demo-User-ID``.
* If neither mechanism can authenticate the request, it is rejected.
"""

from __future__ import annotations

from collections.abc import Sequence

from notes_service.application.errors import AuthenticationError
from notes_service.application.ports.identity import AuthenticationContext, IdentityProvider
from notes_service.domain.identity.principal import Principal


class RoutingIdentityProvider:
    """Selects a concrete identity provider per request."""

    def __init__(
        self,
        *,
        oidc_provider: IdentityProvider | None,
        demo_provider: IdentityProvider | None,
        session_provider: IdentityProvider | None = None,
        cac_provider: IdentityProvider | None = None,
        cac_header_names: Sequence[str] = (),
    ) -> None:
        if (
            oidc_provider is None
            and demo_provider is None
            and session_provider is None
            and cac_provider is None
        ):
            raise ValueError("at least one identity provider must be configured")
        self._oidc = oidc_provider
        self._demo = demo_provider
        self._session = session_provider
        self._cac = cac_provider
        self._cac_headers = tuple(name.lower() for name in cac_header_names)

    @property
    def name(self) -> str:
        parts = [
            p.name for p in (self._oidc, self._session, self._cac, self._demo) if p is not None
        ]
        return "routing(" + ",".join(parts) + ")"

    def authenticate(self, context: AuthenticationContext) -> Principal:
        has_bearer = bool(context.authorization_header and context.authorization_header.strip())

        if has_bearer:
            if self._oidc is None:
                # A bearer token was supplied but no OIDC provider is enabled:
                # reject outright rather than silently falling back to demo.
                raise AuthenticationError("bearer authentication is not enabled")
            # Do not fall back to demo if the token is invalid.
            return self._oidc.authenticate(context)

        # A presented session cookie is authoritative: if it is invalid the
        # request is rejected, never downgraded to the demo header. Otherwise a
        # stale or forged cookie would silently become a demo identity.
        if self._session is not None and context.session_cookie:
            return self._session.authenticate(context)

        if self._has_cac_assertion(context):
            if self._cac is None:
                raise AuthenticationError("CAC authentication is not enabled")
            # A rejected certificate is final; it never becomes a demo identity.
            return self._cac.authenticate(context)

        if self._demo is not None:
            return self._demo.authenticate(context)

        raise AuthenticationError("authentication required")

    def _has_cac_assertion(self, context: AuthenticationContext) -> bool:
        headers = context.headers
        return any(header in headers for header in self._cac_headers)
