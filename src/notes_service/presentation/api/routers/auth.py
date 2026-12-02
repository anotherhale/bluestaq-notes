"""Browser login endpoints: OIDC (authorization-code + PKCE) and CAC.

Routes under ``/api/v1/auth``:

``GET /auth/methods``
    Unauthenticated capability discovery: which login mechanisms this deployment
    offers. It returns booleans only, never configuration detail.
``GET /auth/login``
    Mints a single-use login transaction and redirects the browser to the IdP.
``GET /auth/callback``
    Receives the IdP redirect, exchanges the code, and sets the session cookie.
``GET /auth/cac/login``
    Completes a CAC login from the certificate assertion a trusted ingress
    forwarded, then sets the same session cookie.
``POST /auth/logout``
    Revokes the caller's session and clears the cookie.

Every login route returns ``404`` when its mechanism is not enabled, so a
deployment without an IdP or CAC does not advertise a login surface. The
security rules live in the use cases and identity adapters; these handlers only
translate between HTTP and plain data.

The callback and CAC login are unauthenticated by necessity (they *are* the
authentication step), so they are rate limited by client address. They never
echo the authorization code, the certificate, or why a login failed beyond a
generic message.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import RedirectResponse

from notes_service.application.errors import AuthenticationError, InvalidInput, ResourceNotFound
from notes_service.bootstrap.container import Container
from notes_service.infrastructure.identity.context import HeaderAuthenticationContext
from notes_service.presentation.dependencies import (
    AnonymousRateLimitDep,
    ContainerDep,
)

router = APIRouter(prefix="/auth", tags=["authentication"])

#: Where the browser lands after a completed login. Relative, so it is resolved
#: against the same origin the callback was served from.
_POST_LOGIN_REDIRECT = "/"


def _require_login_enabled(container: Container) -> None:
    """Fail closed with ``404`` when OIDC browser login is not configured."""
    if (
        not container.settings.auth_oidc_login_enabled
        or container.relying_party is None
        or container.begin_login is None
        or container.complete_login is None
        or container.end_session is None
    ):
        raise ResourceNotFound("not found")


def _require_session_enabled(container: Container) -> None:
    """Fail closed when no browser session mechanism (OIDC or CAC) exists."""
    if container.end_session is None:
        raise ResourceNotFound("not found")


def _set_session_cookie(response: Response, container: Container, token: str) -> None:
    settings = container.settings
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=settings.session_absolute_ttl_seconds,
        httponly=True,
        secure=settings.session_cookie_secure,
        samesite=settings.session_cookie_samesite,
        path="/",
    )


@router.get(
    "/methods",
    summary="Which login mechanisms this deployment offers",
    dependencies=[AnonymousRateLimitDep],
)
def login_methods(container: ContainerDep) -> dict[str, bool]:
    """Unauthenticated capability discovery for the login screen.

    The login page has to know whether to render a CAC button, an SSO button, or
    the development identity selector before it has authenticated. Only the
    booleans are exposed; no endpoint, issuer, CA or ingress detail leaks.
    """
    settings = container.settings
    return {
        "cac_enabled": bool(settings.auth_cac_enabled and container.cac_provider is not None),
        "oidc_login_enabled": bool(
            settings.auth_oidc_login_enabled and container.begin_login is not None
        ),
        "demo_enabled": bool(settings.auth_demo_enabled),
    }


@router.get(
    "/login",
    summary="Begin browser login (redirects to the identity provider)",
    dependencies=[AnonymousRateLimitDep],
    status_code=307,
)
def begin_login(
    container: ContainerDep,
    login_hint: Annotated[str | None, Query()] = None,
) -> RedirectResponse:
    _require_login_enabled(container)
    begin = container.begin_login
    if begin is None:  # pragma: no cover - narrowed by _require_login_enabled
        raise ResourceNotFound("not found")

    request = begin().run(login_hint=login_hint)
    # The transaction is persisted before this redirect, so a callback carrying
    # an unknown state can never be accepted.
    return RedirectResponse(url=request.authorization_url, status_code=307)


@router.get(
    "/callback",
    summary="Complete browser login (identity provider redirect target)",
    dependencies=[AnonymousRateLimitDep],
    status_code=303,
)
def complete_login(
    container: ContainerDep,
    state: Annotated[str | None, Query()] = None,
    code: Annotated[str | None, Query()] = None,
    error: Annotated[str | None, Query()] = None,
) -> RedirectResponse:
    _require_login_enabled(container)
    if error:
        # The IdP declined the request; never surface its detail.
        raise AuthenticationError("login was not completed")
    if not state or not code:
        raise InvalidInput("missing authorization response parameters")

    complete = container.complete_login
    if complete is None:  # pragma: no cover - narrowed by _require_login_enabled
        raise ResourceNotFound("not found")

    established = complete().run(state=state, code=code)

    response = RedirectResponse(url=_POST_LOGIN_REDIRECT, status_code=303)
    _set_session_cookie(response, container, established.session_token)
    return response


@router.get(
    "/cac/login",
    summary="Complete a CAC login (trusted ingress redirect target)",
    dependencies=[AnonymousRateLimitDep],
    status_code=303,
)
def cac_login(container: ContainerDep, request: Request) -> RedirectResponse:
    """Authenticate a request a trusted ingress has certified.

    The ingress terminates TLS, requests the client certificate, validates it
    against the trusted CAs, and forwards the certificate plus a shared secret
    over the protected internal channel. This handler asks the CAC identity
    provider to re-validate that assertion and resolve it to an existing account;
    a failure is a generic ``401`` and never falls through to another mechanism.

    It is a full-page navigation, not a fetch, because the browser's certificate
    selection and PIN entry happen during the TLS handshake.
    """
    if not container.settings.auth_cac_enabled or container.cac_provider is None:
        raise ResourceNotFound("not found")
    establish = container.establish_session
    if establish is None:  # pragma: no cover - narrowed by the CAC check above
        raise ResourceNotFound("not found")

    context = HeaderAuthenticationContext.from_headers(
        dict(request.headers),
        cookie_name=container.settings.session_cookie_name,
        client_address=request.client.host if request.client else None,
    )
    principal = container.cac_provider.authenticate(context)
    established = establish().run(principal)

    response = RedirectResponse(url=_POST_LOGIN_REDIRECT, status_code=303)
    _set_session_cookie(response, container, established.session_token)
    return response


@router.post(
    "/logout",
    summary="Revoke the current session and clear the cookie",
    dependencies=[AnonymousRateLimitDep],
    status_code=204,
)
def logout(container: ContainerDep, request: Request) -> Response:
    _require_session_enabled(container)
    settings = container.settings
    token = request.cookies.get(settings.session_cookie_name)

    end_session = container.end_session
    if token and end_session is not None:
        # Revocation is idempotent and silent for an unknown token, so logout
        # never reveals whether a session existed.
        end_session().run(session_token=token)

    response = Response(status_code=204)
    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite=settings.session_cookie_samesite,
    )
    return response


__all__ = ["router"]
