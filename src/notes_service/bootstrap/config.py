"""Environment-driven application configuration.

All settings are validated at startup. In particular, the configuration refuses
to start when a production environment is combined with development-only
authentication, and refuses to start with an insecure secret or wildcard CORS
in production. Failing fast here is safer than failing open at runtime.
"""

from __future__ import annotations

import json
import re
import uuid
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from notes_service.domain.ask.evidence import MAX_EVIDENCE_ITEMS
from notes_service.domain.identity.value_objects import UserId

OPERATOR_WILDCARD = "*"
"""Scope token meaning "every operational view" (see ``OperatorGate``)."""


def _parse_operator_grant(entry: str) -> tuple[UserId, str]:
    """Split one ``<user-id>:<scope>`` grant, rejecting anything malformed.

    Kept a module function rather than a method so the field validator and the
    ``operator_scopes`` property cannot disagree about what a valid grant is: they
    call the same parser, so a value that validates is a value that parses.
    """
    text = entry.strip()
    user_text, separator, scope = text.partition(":")
    if not separator:
        raise ValueError(
            f"ops_operator_user_ids entry {entry!r} must be '<user-id>:<scope>' "
            f"(use {OPERATOR_WILDCARD!r} to grant every operation)"
        )
    scope = scope.strip()
    if not scope:
        raise ValueError(f"ops_operator_user_ids entry {entry!r} names no scope")
    # Parse with ``uuid`` rather than ``UserId.parse``: the domain raises a
    # ``DomainError`` for a malformed id, which pydantic would not wrap into a
    # startup ``ValidationError``, so the operator would see a domain traceback
    # instead of the offending configuration entry.
    try:
        user_id = UserId(str(uuid.UUID(user_text.strip())))
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValueError(f"ops_operator_user_ids entry {entry!r} has a non-UUID user id") from exc
    return user_id, scope


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TESTING = "testing"
    PRODUCTION = "production"

    @property
    def is_production(self) -> bool:
        return self is Environment.PRODUCTION


class DatabaseProvider(StrEnum):
    SQLITE = "sqlite"
    POSTGRESQL = "postgresql"


class Settings(BaseSettings):
    """Typed application settings loaded from the environment and ``.env``."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # -- environment ------------------------------------------------------
    environment: Environment = Environment.DEVELOPMENT
    debug: bool = False

    # -- database ---------------------------------------------------------
    database_provider: DatabaseProvider = DatabaseProvider.SQLITE
    database_url: str = "sqlite:///./notes.db"

    # -- authentication ---------------------------------------------------
    # When true, the development X-Demo-User-ID header is honoured. Forced off
    # in production by the validator below.
    auth_demo_enabled: bool = True

    # OIDC (optional; required only when auth_oidc_enabled is true).
    auth_oidc_enabled: bool = False
    oidc_issuer: str | None = None
    oidc_audience: str | None = None
    oidc_jwks_url: str | None = None
    oidc_algorithms: Annotated[list[str], NoDecode] = Field(default_factory=lambda: ["RS256"])
    oidc_leeway_seconds: int = 30

    # Browser login (authorization-code + PKCE). Separate from the bearer-token
    # settings above because a deployment may use either or both.
    auth_oidc_login_enabled: bool = False
    oidc_provider_name: str = "oidc"
    oidc_client_id: str | None = None
    oidc_client_secret: str | None = None
    oidc_authorization_endpoint: str | None = None
    oidc_token_endpoint: str | None = None
    oidc_redirect_uri: str | None = None
    oidc_scopes: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["openid", "profile", "email"]
    )

    # -- CAC / PKI authentication -----------------------------------------
    # Off by default. A deployment opts in explicitly *and* supplies every
    # dependency the adapter needs; the validator below refuses a half-configured
    # deployment at boot rather than failing open on the first login.
    #
    # The trust model: a TLS-terminating ingress (nginx, an ALB, ...) validates
    # the client certificate against the trusted CAs and forwards the *verified*
    # certificate to this service over a protected internal channel. The service
    # re-validates that certificate and only accepts the assertion when the
    # request came from a configured ingress address and carried the shared
    # ingress secret. Client-supplied identity headers alone never authenticate.
    auth_cac_enabled: bool = False
    #: Provider name recorded on the external identity and the session. Must not
    #: collide with the built-in mechanisms.
    cac_provider_name: str = "cac"
    #: PEM bundle containing the trusted root(s) and any intermediates.
    cac_trusted_ca_bundle_path: str | None = None
    #: Source addresses (IP or CIDR, or a literal test client name) allowed to
    #: assert a verified client certificate. Empty means nobody.
    cac_trusted_ingress_addresses: Annotated[list[str], NoDecode] = Field(default_factory=list)
    #: Shared secret the trusted ingress must present. A browser cannot know it,
    #: so a forged identity header from the public side fails closed.
    cac_ingress_shared_secret: str | None = Field(default=None, repr=False)
    cac_ingress_secret_header: str = "X-CAC-Ingress-Auth"
    #: Header carrying the verified client certificate (PEM, URL-encoded).
    cac_certificate_header: str = "X-Client-Certificate"
    #: Header the ingress sets to "SUCCESS" once it has validated the chain.
    cac_certificate_verified_header: str = "X-Client-Cert-Verified"
    #: Secret used to derive the opaque identity key from the certificate's
    #: EDIPI. Keeps the raw DoD identifier out of storage, logs and API responses.
    cac_identity_pepper: str | None = Field(default=None, repr=False)
    #: Where the stable person identifier (EDIPI) lives in the certificate.
    cac_identity_source: Literal["subject_cn", "san_other_name", "san_upn", "subject_dn"] = (
        "subject_cn"
    )
    #: Regex with one capture group selecting the EDIPI from the source value.
    cac_edipi_pattern: str = r"(\d{10})"
    #: Tolerance for small clock differences when checking validity.
    cac_clock_skew_seconds: int = 60
    #: Require the clientAuth extended key usage (and digitalSignature usage).
    cac_require_client_auth_eku: bool = True
    #: Revocation checking. ``none`` performs no check; ``crl`` reads a CRL PEM.
    cac_revocation_mode: Literal["none", "crl"] = "none"
    #: What to do when revocation cannot be determined (missing/stale CRL).
    cac_revocation_failure_mode: Literal["fail_open", "fail_closed"] = "fail_closed"
    cac_crl_path: str | None = None
    #: Statically revoked certificate serial numbers (hex). Useful for a demo
    #: and for tests; a CRL is the production mechanism.
    cac_revoked_serials: Annotated[list[str], NoDecode] = Field(default_factory=list)
    #: Development/demo only: permit a self-signed certificate and skip the CA
    #: bundle requirement. Refused in production.
    cac_allow_development_certificate: bool = False

    # Session cookie. ``Secure`` is forced on in production by the validator
    # below, because a session cookie sent over plain HTTP is replayable.
    session_cookie_name: str = "notes_session"
    session_cookie_secure: bool = True
    session_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    session_idle_ttl_seconds: int = 8 * 60 * 60
    session_absolute_ttl_seconds: int = 7 * 24 * 60 * 60

    # -- HTTP security ----------------------------------------------------
    cors_allow_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)
    #: Extra origins permitted to drive a cookie-authenticated unsafe request,
    #: for a split frontend/backend deployment. Same-origin requests are always
    #: accepted; this list widens that. Unrelated to CORS on purpose: CORS is a
    #: read barrier the browser enforces, not a write barrier.
    csrf_trusted_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)
    max_request_body_bytes: int = 256 * 1024
    security_headers_enabled: bool = True

    # -- rate limiting ----------------------------------------------------
    rate_limit_enabled: bool = True
    rate_limit_requests: int = 120
    rate_limit_window_seconds: int = 60

    # -- decisioning ------------------------------------------------------
    # Off by default. Judgment is an enhancement, never a precondition: with the
    # flag off every evaluation abstains and deterministic behaviour applies.
    decisioning_enabled: bool = False
    # Confidence a provider must reach before its opinion is usable at all.
    decisioning_min_confidence: float = 0.5
    # Optional external judgment service. When BOTH are unset the offline stub is
    # used, which abstains under any real threshold. Setting the endpoint is what
    # opts a deployment into a real vendor; it does not by itself enable
    # decisioning, because ``decisioning_enabled`` still gates every call.
    decisioning_http_endpoint: str | None = None
    decisioning_http_api_key: str | None = None
    # Recorded in telemetry and returned to clients, so it must be an identifier.
    # A deployment running two vendors (e.g. a canary) distinguishes them here
    # rather than by parsing the endpoint host.
    decisioning_http_provider_name: str = "http"
    decisioning_http_timeout_seconds: float = 5.0

    # Optional external judgment service reached over the Model Context Protocol
    # (Jev / System One's verifiable integration path; see
    # ``docs/JEV_MCP_INTEGRATION.md``). This is a *second* transport behind the
    # same DecisionProvider port, not a second feature: setting it selects the
    # MCP adapter instead of the HTTP one, and ``decisioning_enabled`` still gates
    # every call. When both this and ``decisioning_http_endpoint`` are unset the
    # offline stub is used.
    #
    # ``decisioning_mcp_tool_name`` is the vendor's tool name; it is required
    # when an endpoint is set, because an MCP ``tools/call`` without a tool name
    # is a guaranteed failure at request time rather than a configuration error.
    decisioning_mcp_endpoint: str | None = None
    decisioning_mcp_api_key: str | None = None
    decisioning_mcp_provider_name: str = "mcp"
    decisioning_mcp_tool_name: str | None = None
    decisioning_mcp_timeout_seconds: float = 5.0

    # Which adapter to use, named explicitly. ``None`` keeps the historical
    # endpoint-inferred selection (MCP, then HTTP, then the stub), so existing
    # deployments are unchanged. Naming one is how a deployment opts into the
    # *state-aware* System One provider, which is the only adapter shown approved
    # context facts rather than a digest — a disclosure decision that must not be
    # inferred from "an endpoint happened to be set".
    decisioning_provider: str | None = None

    # System One (OpenCode Console / TypeSafe Jev). The endpoint and model are
    # public; only the key is secret. See docs/JEV_MCP_INTEGRATION.md.
    decisioning_systemone_endpoint: str | None = None
    decisioning_systemone_model: str = "jev-1.13-free"
    decisioning_systemone_api_key: str | None = Field(default=None, repr=False)
    decisioning_systemone_provider_name: str = "systemone"
    decisioning_systemone_timeout_seconds: float = 10.0

    # -- ask ---------------------------------------------------------------
    # Ask Bluestaq: evidence-backed answers over notes the caller may read. On by
    # default because it grants nothing — every candidate is put through the same
    # authorization provider as ``GET /notes/{id}``, and an answer only ever quotes
    # notes the caller could already open.
    ask_enabled: bool = True
    #: How many of the caller's newest notes one question may examine. Bounds both
    #: the work a single request can cause and the breadth of the answer.
    ask_max_scan: int = 200
    #: How many quoted passages one answer may rest on.
    ask_evidence_limit: int = 12
    #: What a judgment service may be shown. ``none`` (the default) sends no note
    #: text: the provider is not called, because an opinion about facts it cannot
    #: see is an opinion about nothing. ``excerpts`` sends the bounded excerpt of
    #: each item, which is a disclosure decision an operator has to make explicitly.
    ask_judgment_scope: str = "none"

    # -- multi-note judgment context ---------------------------------------
    #: Feature switch. Disabled by default so the existing single-note review is
    #: unchanged. When enabled, a note review assembles a bounded set of related,
    #: independently authorized notes; the disclosure scope above still decides
    #: whether text is sent, and the external-disclosure policy still decides
    #: whether a readable note may be sent at all.
    multi_note_context_enabled: bool = False
    multi_note_max_sources: int = 5
    multi_note_max_excerpt_chars: int = 200
    multi_note_max_total_excerpt_chars: int = 1000
    multi_note_max_search_results: int = 5

    #: Which answer composer to use. ``deterministic`` (the default) is offline,
    #: makes no external call, and is also the fallback under any other choice.
    #: ``model`` sends the bounded brief — the question plus the authorized,
    #: excerpted evidence — to ``ask_composer_endpoint``. That is a disclosure
    #: decision, so it is named explicitly and never inferred from an endpoint
    #: happening to be set.
    ask_composer: str = "deterministic"
    ask_composer_endpoint: str | None = None
    ask_composer_api_key: str | None = Field(default=None, repr=False)
    ask_composer_model: str | None = None
    ask_composer_provider_name: str = "http-composer"
    #: A composition writes more text than a judgment, so it is allowed more time
    #: than the 5s judgment default — but still a bound, because the answer is
    #: being waited for. A timeout falls back to the deterministic composer.
    ask_composer_timeout_seconds: float = 20.0

    # -- operations -------------------------------------------------------
    # Who may read which process-wide operational view, as ``<user-id>:<scope>``
    # entries. EMPTY BY DEFAULT, and empty means *nobody*: every operational view
    # spans all tenants, so it must be granted explicitly rather than inherited by
    # being logged in. Anyone not granted the named operation gets 404, not 403.
    #
    # A scope is the operation a use case names (``withholding-report``,
    # ``audit-integrity``, ``operator-access-report``) or ``*`` for every
    # operation. A scope that is not named is not granted, so reading one
    # operational view never implies reading another.
    #
    # Examples: ``ops_operator_user_ids=1111...:withholding-report,2222...:*``
    ops_operator_user_ids: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # How long the durable operator access log is kept before a purge may remove
    # it (NEX-075). ``None`` (the default) leaves retention disabled: the log is
    # kept indefinitely and nothing prunes it. A number turns the purge endpoint
    # on with that window, which the domain policy then bounds on both sides — a
    # value below the 90-day floor or above the 10-year ceiling fails the boot
    # rather than silently shortening or voiding retention.
    operator_access_retention_days: int | None = None

    # -- logging ----------------------------------------------------------
    log_level: str = "INFO"
    log_json: bool = True

    # -- pagination -------------------------------------------------------
    default_page_size: int = 20
    max_page_size: int = 100

    @field_validator(
        "cors_allow_origins",
        "csrf_trusted_origins",
        "oidc_algorithms",
        "oidc_scopes",
        "ops_operator_user_ids",
        "cac_trusted_ingress_addresses",
        "cac_revoked_serials",
        mode="before",
    )
    @classmethod
    def _split_csv(cls, value: object) -> object:
        """Accept comma-separated values or a JSON array from the environment.

        ``NoDecode`` disables pydantic-settings' automatic JSON decoding for
        these fields so the friendly comma-separated form documented in
        ``.env.example`` works; a JSON array is still accepted for convenience.
        """
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return []
            if text.startswith("["):
                try:
                    parsed = json.loads(text)
                except json.JSONDecodeError as exc:
                    raise ValueError("expected a comma-separated list or JSON array") from exc
                return parsed
            return [item.strip() for item in text.split(",") if item.strip()]
        return value

    @field_validator("ops_operator_user_ids")
    @classmethod
    def _validate_operator_ids(cls, value: list[str]) -> list[str]:
        """Reject a malformed grant at startup rather than at request time.

        The gate compares ``UserId`` values and exact operation names, so a typo
        in either half would otherwise match nobody and the endpoint would look
        broken for the one operator it was meant to serve. Failing here names the
        offending value in the startup error instead.

        A bare id with no ``:`` is rejected rather than read as "all operations".
        Silently widening an unscoped legacy entry into a wildcard grant is the
        escalation this field exists to prevent.
        """
        for entry in value:
            _parse_operator_grant(entry)
        return value

    @property
    def operator_scopes(self) -> dict[UserId, frozenset[str]]:
        """The allowlist as ``user id -> permitted operations``.

        Built from the validated entries. Several entries for one user union
        their scopes, so a deployment can grant one person two views without
        repeating every operation on one line.
        """
        scopes: dict[UserId, set[str]] = {}
        for entry in self.ops_operator_user_ids:
            user_id, scope = _parse_operator_grant(entry)
            scopes.setdefault(user_id, set()).add(scope)
        return {user_id: frozenset(ops) for user_id, ops in scopes.items()}

    @field_validator("ask_judgment_scope")
    @classmethod
    def _validate_ask_judgment_scope(cls, value: str) -> str:
        """Reject an unknown scope at startup.

        The scope is a disclosure decision, so a typo must not degrade to a
        default. Failing at boot names the value; failing at request time would
        either send note text an operator did not intend to send or silently
        withhold it while the answer claimed judgment was applied.
        """
        allowed = {"none", "excerpts"}
        if value not in allowed:
            raise ValueError(f"ask_judgment_scope must be one of {sorted(allowed)}, got {value!r}")
        return value

    @field_validator("multi_note_max_sources")
    @classmethod
    def _validate_multi_note_max_sources(cls, value: int) -> int:
        """The assembler's envelope ceiling is five sources plus the anchor."""
        if not 1 <= value <= 5:
            raise ValueError("multi_note_max_sources must be between 1 and 5")
        return value

    @field_validator("multi_note_max_excerpt_chars")
    @classmethod
    def _validate_multi_note_max_excerpt_chars(cls, value: int) -> int:
        """One note's excerpt may not exceed the shared context-field bound."""
        if not 1 <= value <= 200:
            raise ValueError("multi_note_max_excerpt_chars must be between 1 and 200")
        return value

    @field_validator("multi_note_max_total_excerpt_chars")
    @classmethod
    def _validate_multi_note_max_total_excerpt_chars(cls, value: int) -> int:
        if not 1 <= value <= 10_000:
            raise ValueError("multi_note_max_total_excerpt_chars must be between 1 and 10000")
        return value

    @field_validator("multi_note_max_search_results")
    @classmethod
    def _validate_multi_note_max_search_results(cls, value: int) -> int:
        if not 1 <= value <= 20:
            raise ValueError("multi_note_max_search_results must be between 1 and 20")
        return value

    @field_validator("ask_max_scan")
    @classmethod
    def _validate_ask_max_scan(cls, value: int) -> int:
        """Keep the scan bound inside the range the discovery service accepts."""
        if not 1 <= value <= 1_000:
            raise ValueError("ask_max_scan must be between 1 and 1000")
        return value

    @field_validator("ask_evidence_limit")
    @classmethod
    def _validate_ask_evidence_limit(cls, value: int) -> int:
        """Keep the evidence bound inside the range the domain type accepts."""
        if not 1 <= value <= MAX_EVIDENCE_ITEMS:
            raise ValueError(f"ask_evidence_limit must be between 1 and {MAX_EVIDENCE_ITEMS}")
        return value

    @field_validator("ask_composer")
    @classmethod
    def _validate_ask_composer(cls, value: str) -> str:
        """Reject an unknown composer at startup, like an unknown judgment scope.

        A typo must not silently degrade to the deterministic composer: a
        deployment that believes it is composing with a model, and is not, would
        report the wrong provenance for every answer it serves.
        """
        allowed = {"deterministic", "model"}
        if value not in allowed:
            raise ValueError(f"ask_composer must be one of {sorted(allowed)}, got {value!r}")
        return value

    @field_validator("ask_composer_endpoint")
    @classmethod
    def _validate_ask_composer_endpoint(cls, value: str | None) -> str | None:
        """Refuse plaintext composition at boot rather than on the first question.

        The body carries authorized note excerpts, so sending it over anything but
        TLS is not a configuration choice this platform offers.
        """
        if value is None:
            return None
        endpoint = value.strip()
        if not endpoint:
            return None
        if not endpoint.lower().startswith("https://"):
            raise ValueError("ask_composer_endpoint must be an https:// URL")
        return endpoint

    @field_validator("ask_composer_timeout_seconds")
    @classmethod
    def _validate_ask_composer_timeout(cls, value: float) -> float:
        if not 0 < value <= 120:
            raise ValueError("ask_composer_timeout_seconds must be in (0, 120]")
        return value

    @model_validator(mode="after")
    def _validate_ask_composer_selection(self) -> Settings:
        """Make the composer choice and its configuration agree, at boot.

        Two failures are refused here: a model composer named without an endpoint
        (a guaranteed runtime failure on every question), and an endpoint
        configured but not selected — because sending note excerpts to a third
        party is a disclosure decision that must be explicit, exactly as it is for
        the state-aware judgment provider.
        """
        if self.ask_composer == "model" and self.ask_composer_endpoint is None:
            raise ValueError("ask_composer=model requires ask_composer_endpoint")
        if self.ask_composer != "model" and self.ask_composer_endpoint is not None:
            raise ValueError(
                "ask_composer_endpoint is set but ask_composer is not 'model'; the "
                "model-backed composer must be selected explicitly"
            )
        return self

    @field_validator("decisioning_http_endpoint")
    @classmethod
    def _validate_decisioning_endpoint(cls, value: str | None) -> str | None:
        """Require HTTPS at startup.

        The adapter enforces this too, but the adapter is constructed lazily per
        use case. A deployment that misconfigured the scheme should learn at boot,
        not on the first advisory a human is waiting for.
        """
        if value is None:
            return None
        text = value.strip()
        if not text:
            return None
        if not text.lower().startswith("https://"):
            raise ValueError("decisioning_http_endpoint must be an https:// URL")
        return text

    @field_validator("decisioning_http_timeout_seconds")
    @classmethod
    def _validate_decisioning_timeout(cls, value: float) -> float:
        if not 0 < value <= 60:
            raise ValueError("decisioning_http_timeout_seconds must be in (0, 60]")
        return value

    @field_validator("decisioning_mcp_endpoint")
    @classmethod
    def _validate_decisioning_mcp_endpoint(cls, value: str | None) -> str | None:
        """Require HTTPS at startup, exactly as the HTTP endpoint does.

        The adapter re-checks, but the adapter is built lazily; a scheme typo
        should fail the boot, not the first advisory a human is waiting on.
        """
        if value is None:
            return None
        text = value.strip()
        if not text:
            return None
        if not text.lower().startswith("https://"):
            raise ValueError("decisioning_mcp_endpoint must be an https:// URL")
        return text

    @field_validator("decisioning_mcp_tool_name")
    @classmethod
    def _validate_decisioning_mcp_tool_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        return text or None

    @field_validator("decisioning_mcp_timeout_seconds")
    @classmethod
    def _validate_decisioning_mcp_timeout(cls, value: float) -> float:
        if not 0 < value <= 60:
            raise ValueError("decisioning_mcp_timeout_seconds must be in (0, 60]")
        return value

    @field_validator("decisioning_provider")
    @classmethod
    def _validate_decisioning_provider(cls, value: str | None) -> str | None:
        """Refuse an unknown provider at boot rather than falling back silently.

        A typo (``system-one``, ``Jev``) that silently degraded to the stub would
        leave a deployment that believes it is asking a vendor getting an
        abstention on every request, with nothing to see but "no opinion".
        """
        if value is None:
            return None
        text = value.strip().lower()
        if not text:
            return None
        allowed = {"stub", "http", "mcp", "systemone"}
        if text not in allowed:
            raise ValueError(f"decisioning_provider must be one of {sorted(allowed)}")
        return text

    @field_validator("decisioning_systemone_endpoint")
    @classmethod
    def _validate_decisioning_systemone_endpoint(cls, value: str | None) -> str | None:
        """Require HTTPS at startup, exactly as the other endpoints do."""
        if value is None:
            return None
        text = value.strip()
        if not text:
            return None
        if not text.lower().startswith("https://"):
            raise ValueError("decisioning_systemone_endpoint must be an https:// URL")
        return text

    @field_validator("decisioning_systemone_model")
    @classmethod
    def _validate_decisioning_systemone_model(cls, value: str) -> str:
        """A model id is sent on the wire and displayed, so it is a bounded token."""
        text = value.strip()
        if not text or len(text) > 80:
            raise ValueError("decisioning_systemone_model must be 1-80 characters")
        if any(ch.isspace() or ord(ch) < 0x20 for ch in text):
            raise ValueError("decisioning_systemone_model must not contain whitespace")
        return text

    @field_validator("decisioning_systemone_provider_name")
    @classmethod
    def _validate_decisioning_systemone_provider_name(cls, value: str) -> str:
        text = value.strip().lower()
        if not text or len(text) > 80:
            raise ValueError("decisioning_systemone_provider_name must be 1-80 characters")
        if not text[0].isalnum() or not all(ch.isalnum() or ch in "._-" for ch in text):
            raise ValueError(
                "decisioning_systemone_provider_name must be a lowercase identifier of [a-z0-9._-]"
            )
        return text

    @field_validator("decisioning_systemone_timeout_seconds")
    @classmethod
    def _validate_decisioning_systemone_timeout(cls, value: float) -> float:
        if not 0 < value <= 60:
            raise ValueError("decisioning_systemone_timeout_seconds must be in (0, 60]")
        return value

    @model_validator(mode="after")
    def _validate_explicit_decision_provider(self) -> Settings:
        """Make the provider choice and its configuration agree, at boot.

        Three failures are refused here rather than at request time:

        * a provider named without the configuration it cannot run without
          (an MCP endpoint, an HTTP endpoint, a System One key) — a guaranteed
          runtime failure belongs at boot;
        * a System One endpoint configured but not selected, because selecting it
          is the decision to disclose approved facts and must be explicit;
        * an unknown provider name (handled by the field validator).
        """
        provider = self.decisioning_provider
        if provider == "mcp" and self.decisioning_mcp_endpoint is None:
            raise ValueError("decisioning_provider=mcp requires decisioning_mcp_endpoint")
        if provider == "http" and self.decisioning_http_endpoint is None:
            raise ValueError("decisioning_provider=http requires decisioning_http_endpoint")
        if provider == "systemone":
            if not self.decisioning_systemone_api_key:
                # An unauthenticated System One call is a guaranteed 401. Failing
                # here keeps the key's absence visible instead of turning every
                # advisory into an unexplained provider error.
                raise ValueError(
                    "decisioning_provider=systemone requires decisioning_systemone_api_key"
                )
        elif self.decisioning_systemone_endpoint is not None:
            raise ValueError(
                "decisioning_systemone_endpoint is set but decisioning_provider is not "
                "'systemone'; the state-aware provider must be selected explicitly"
            )
        return self

    @model_validator(mode="after")
    def _require_mcp_tool_name_with_endpoint(self) -> Settings:
        """An MCP endpoint with no tool name is a guaranteed runtime failure.

        An MCP ``tools/call`` without a tool name cannot succeed, so a deployment
        that set the endpoint but forgot the tool name would look healthy and then
        abstain on every request. That is a configuration error, and configuration
        errors belong at boot. The reverse (a tool name with no endpoint) is
        harmless and ignored, because it never selects the MCP adapter.
        """
        if self.decisioning_mcp_endpoint is not None and self.decisioning_mcp_tool_name is None:
            raise ValueError(
                "decisioning_mcp_tool_name is required when decisioning_mcp_endpoint is set"
            )
        return self

    @field_validator("log_level")
    @classmethod
    def _validate_log_level(cls, value: str) -> str:
        allowed = {"CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"}
        upper = value.upper()
        if upper not in allowed:
            raise ValueError(f"log_level must be one of {sorted(allowed)}")
        return upper

    @field_validator("database_url")
    @classmethod
    def _validate_database_url(cls, value: str) -> str:
        if not value or "://" not in value:
            raise ValueError("database_url must be a valid SQLAlchemy URL")
        return value

    @field_validator("max_request_body_bytes")
    @classmethod
    def _validate_body_limit(cls, value: int) -> int:
        if value < 1024:
            raise ValueError("max_request_body_bytes must be at least 1024")
        return value

    @field_validator("cac_edipi_pattern")
    @classmethod
    def _validate_cac_edipi_pattern(cls, value: str) -> str:
        """Require a usable regex with exactly one capture group.

        The group is what becomes the identity key; without one the extractor
        would silently fall back to the whole value or fail at login. A bad
        pattern is a boot error, not a runtime one.
        """
        try:
            compiled = re.compile(value)
        except re.error as exc:
            raise ValueError(f"cac_edipi_pattern is not a valid regex: {exc}") from exc
        if compiled.groups != 1:
            raise ValueError("cac_edipi_pattern must contain exactly one capture group")
        return value

    @field_validator(
        "cac_ingress_secret_header",
        "cac_certificate_header",
        "cac_certificate_verified_header",
    )
    @classmethod
    def _validate_cac_header_name(cls, value: str) -> str:
        """Reject a header name the transport cannot represent.

        The header names are deployment configuration, so a typo would make the
        provider read a header that never arrives and deny every login. Failing
        at boot names the bad value instead.
        """
        text = value.strip()
        if not text or any(ch.isspace() or ord(ch) < 0x21 for ch in text):
            raise ValueError("CAC header names must be non-empty HTTP tokens")
        return text

    @field_validator("cac_provider_name")
    @classmethod
    def _validate_cac_provider_name(cls, value: str) -> str:
        text = value.strip().lower()
        if not text or len(text) > 64:
            raise ValueError("cac_provider_name must be 1-64 characters")
        if not text[0].isalnum() or not all(ch.isalnum() or ch in "._-" for ch in text):
            raise ValueError("cac_provider_name must be a lowercase identifier of [a-z0-9._-]")
        if text in {"demo", "oidc", "session"}:
            raise ValueError(f"cac_provider_name {text!r} collides with a built-in provider")
        return text

    @field_validator("cac_clock_skew_seconds")
    @classmethod
    def _validate_cac_clock_skew(cls, value: int) -> int:
        """Keep the validity tolerance small enough to remain a tolerance.

        The skew exists for clock drift between the ingress and this service. A
        large value silently extends every certificate's life, which is exactly
        the property expiry is supposed to provide.
        """
        if value < 0 or value > 300:
            raise ValueError("cac_clock_skew_seconds must be between 0 and 300")
        return value

    @model_validator(mode="after")
    def _validate_cac_configuration(self) -> Settings:
        """Refuse a half-configured CAC deployment at boot.

        CAC is disabled by default. Enabling it without a trust anchor, a trusted
        ingress, or a way to derive an opaque identity would either fail every
        login or, worse, leave a component that trusts an unauthenticated
        header. Each requirement is checked here so the failure is a startup
        error naming the missing setting.
        """
        if not self.auth_cac_enabled:
            # An unenabled deployment may still carry partial values from a
            # template; they are inert. Only an actively enabled configuration
            # is held to the full contract.
            return self

        if self.cac_allow_development_certificate and self.environment.is_production:
            raise ValueError(
                "cac_allow_development_certificate must be false in production: it skips "
                "CA trust and is for local demonstrations only"
            )

        required: dict[str, object] = {
            "cac_trusted_ingress_addresses": self.cac_trusted_ingress_addresses,
            "cac_ingress_shared_secret": self.cac_ingress_shared_secret,
            "cac_identity_pepper": self.cac_identity_pepper,
        }
        if not self.cac_allow_development_certificate:
            required["cac_trusted_ca_bundle_path"] = self.cac_trusted_ca_bundle_path
        missing = sorted(name for name, value in required.items() if not value)
        if missing:
            raise ValueError(f"auth_cac_enabled requires {', '.join(missing)}")

        if self.cac_ingress_shared_secret is not None and len(self.cac_ingress_shared_secret) < 32:
            raise ValueError("cac_ingress_shared_secret must be at least 32 characters")
        if self.cac_identity_pepper is not None and len(self.cac_identity_pepper) < 32:
            raise ValueError("cac_identity_pepper must be at least 32 characters")

        if self.cac_revocation_mode == "crl" and not self.cac_crl_path:
            raise ValueError("cac_revocation_mode=crl requires cac_crl_path")

        if self.environment.is_production and any(
            entry.strip() in {"*", "0.0.0.0/0", "::/0"}
            for entry in self.cac_trusted_ingress_addresses
        ):
            raise ValueError(
                "cac_trusted_ingress_addresses must name explicit ingress addresses in "
                "production (a wildcard would let any source assert a certificate)"
            )
        return self

    @model_validator(mode="after")
    def _enforce_security_invariants(self) -> Settings:
        # Provider/URL consistency: catch a mismatched config early.
        scheme = self.database_url.split("://", 1)[0]
        if self.database_provider is DatabaseProvider.SQLITE and not scheme.startswith("sqlite"):
            raise ValueError("database_provider=sqlite requires a sqlite:// database_url")
        if self.database_provider is DatabaseProvider.POSTGRESQL and not scheme.startswith(
            "postgresql"
        ):
            raise ValueError(
                "database_provider=postgresql requires a postgresql+...:// database_url"
            )

        if self.auth_oidc_enabled and not (self.oidc_issuer and self.oidc_audience):
            raise ValueError("auth_oidc_enabled requires oidc_issuer and oidc_audience")

        if self.auth_oidc_login_enabled:
            required = {
                "oidc_issuer": self.oidc_issuer,
                "oidc_client_id": self.oidc_client_id,
                "oidc_authorization_endpoint": self.oidc_authorization_endpoint,
                "oidc_token_endpoint": self.oidc_token_endpoint,
                "oidc_jwks_url": self.oidc_jwks_url,
                "oidc_redirect_uri": self.oidc_redirect_uri,
            }
            missing = sorted(name for name, value in required.items() if not value)
            if missing:
                raise ValueError(f"auth_oidc_login_enabled requires {', '.join(missing)}")

        if self.session_cookie_samesite == "none" and not self.session_cookie_secure:
            raise ValueError("SameSite=None requires a Secure session cookie")
        if self.session_idle_ttl_seconds <= 0 or self.session_absolute_ttl_seconds <= 0:
            raise ValueError("session TTLs must be positive")
        if self.session_idle_ttl_seconds > self.session_absolute_ttl_seconds:
            raise ValueError("session_idle_ttl_seconds must not exceed the absolute TTL")

        if self.environment.is_production:
            if self.auth_demo_enabled:
                raise ValueError(
                    "auth_demo_enabled must be false in production: demo authentication is "
                    "development-only"
                )
            if self.debug:
                raise ValueError("debug must be false in production")
            if not self.cors_allow_origins:
                raise ValueError(
                    "cors_allow_origins must list explicit origins in production "
                    "(wildcard is not permitted)"
                )
            if "*" in self.cors_allow_origins:
                raise ValueError("wildcard CORS origins are not permitted in production")
            if not self.session_cookie_secure:
                raise ValueError(
                    "session_cookie_secure must be true in production: a session cookie "
                    "sent over plain HTTP is replayable"
                )
        return self


def load_settings() -> Settings:
    """Load and validate settings from the environment."""
    return Settings()
