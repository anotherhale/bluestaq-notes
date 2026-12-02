"""The System One provider: a real vendor, reached over its native endpoint.

This is the third transport behind the one
:class:`~notes_service.application.ports.decisioning.DecisionProvider` port, and
the first that is *state-aware*: it evaluates prose rather than a digest, so it is
the first adapter that receives approved context facts instead of a fingerprint
of them. Four decisions carry the security argument.

**It is selected explicitly, never inferred.** Setting
``DECISIONING_SYSTEMONE_ENDPOINT`` does not silently upgrade a deployment from
the digest-only transports to one that is shown facts; ``Settings`` refuses that
combination at boot. Sending an approved state is a disclosure decision, and it
belongs to an operator writing ``DECISIONING_PROVIDER=systemone``.

**It only sends what an envelope approved.** ``request.state`` is an
:class:`~notes_service.domain.agent.context.ApprovedState`, minted by a
:class:`~notes_service.domain.agent.context.ContextEnvelope` and impossible to
assemble from a plain string. Fields above the envelope's ceiling are absent from
it, so the vendor is shown exactly the facts the context digest commits to. A
request with no state abstains: asking a stateful model about nothing would let it
answer from its own priors and be read as a judgment about *this* request.

**The question is typed and closed.** Wording comes from
:class:`~notes_service.domain.agent.decisioning.DecisionQuestion` or from the
kind's generic instruction; candidates come from the request and are sorted. A
caller cannot write the instruction, so the port cannot be turned into an
open-ended prompt.

**A bad answer is an abstention, never an exception.** Transport error, timeout,
non-200, oversized or non-JSON body, a missing answer, a choice we did not offer,
a probability outside ``[0, 1]`` — all become a named abstention. The use case
still guards the call, because an adapter is third-party code.

The byte cap is enforced by the shared :mod:`.http_bounds` reader, so "what we
hold" is bounded on both this transport and the generic HTTP one.
"""

from __future__ import annotations

import json
import math
import re

import httpx

from notes_service.domain.agent.decisioning import (
    AbstentionReason,
    Decision,
    DecisionRequest,
    validate_provider_name,
)
from notes_service.domain.errors import ValidationError
from notes_service.infrastructure.decisioning.decision_wire import MAX_RESPONSE_BYTES
from notes_service.infrastructure.decisioning.http_bounds import (
    declared_length,
    read_bounded,
)
from notes_service.infrastructure.decisioning.systemone_wire import (
    build_request,
    decision_from_response,
)

DEFAULT_SYSTEMONE_ENDPOINT = "https://opencode.ai/inference/systemone/v1/systemone"
DEFAULT_SYSTEMONE_MODEL = "jev-1.13-free"
DEFAULT_TIMEOUT_SECONDS = 10.0

#: A model id is sent on the wire and displayed to a reviewer, so it is a bounded
#: token rather than free text — the same argument that makes a provider *name* an
#: identifier.
_MODEL_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")


def _validated_model(model: str) -> str:
    if not isinstance(model, str) or not _MODEL_PATTERN.fullmatch(model):
        raise ValueError("decision model must be a bounded identifier, e.g. jev-1.13-free")
    return model


class SystemOneDecisionProvider:
    """A :class:`DecisionProvider` over OpenCode's System One endpoint."""

    def __init__(
        self,
        *,
        endpoint: str = DEFAULT_SYSTEMONE_ENDPOINT,
        model: str = DEFAULT_SYSTEMONE_MODEL,
        api_key: str | None = None,
        name: str = "systemone",
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        http_client: httpx.Client | None = None,
    ) -> None:
        # Validated at construction, not at request time: a configuration typo
        # belongs at boot, not on the first advisory a human is waiting for.
        try:
            self._name = validate_provider_name(name)
        except ValidationError as exc:
            raise ValueError(f"invalid decision provider name: {exc}") from exc

        if not endpoint.lower().startswith("https://"):
            raise ValueError("decision provider endpoint must use https")
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("decision provider timeout_seconds must be a positive number")

        self._endpoint = endpoint
        self._model = _validated_model(model)
        # Held for the request headers only. Never logged, never returned, never
        # placed in an exception message: a credential in a traceback is a
        # credential in a log aggregator.
        self._api_key = api_key
        self._http = http_client or httpx.Client(timeout=timeout_seconds)

    @property
    def name(self) -> str:
        return self._name

    @property
    def model(self) -> str:
        """The model id this provider asks for. Not a secret; safe to display."""
        return self._model

    def decide(self, request: DecisionRequest) -> Decision:
        if request.state is None:
            # No approved state means there is nothing to evaluate. Answering
            # anyway would attach the model's priors to a request it never saw.
            return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)

        try:
            with self._http.stream(
                "POST",
                self._endpoint,
                json=build_request(self._model, request),
                headers=self._headers(),
            ) as response:
                if response.status_code != 200:
                    # The vendor's error body is discarded and never read: it can
                    # echo the request, an internal id, or the credential.
                    return Decision.abstain(request.kind, AbstentionReason.PROVIDER_ERROR)

                declared = declared_length(response)
                if declared is not None and declared > MAX_RESPONSE_BYTES:
                    return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)

                body = read_bounded(response)
                if body is None:
                    return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)
        except httpx.HTTPError:
            # Unreachable, timed out, or the connection failed mid-flight,
            # including mid-read because the cap is enforced while streaming.
            return Decision.abstain(request.kind, AbstentionReason.PROVIDER_ERROR)

        try:
            payload = json.loads(body)
        except ValueError:
            return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)

        try:
            return decision_from_response(request, payload)
        except ValidationError:
            # Belt and braces: every field is bounded above, but a ``Decision``
            # refuses to exist out of contract and that refusal must not escape.
            return Decision.abstain(request.kind, AbstentionReason.MALFORMED_OUTPUT)

    def _headers(self) -> dict[str, str]:
        """Request headers. Never logged, never included in an error path."""
        headers = {"content-type": "application/json", "accept": "application/json"}
        if self._api_key is not None:
            headers["authorization"] = f"Bearer {self._api_key}"
        return headers

    def __repr__(self) -> str:  # pragma: no cover - defensive, asserted in tests
        """Never render the credential, even in a debugger or an error report."""
        return f"SystemOneDecisionProvider(name={self._name!r}, model={self._model!r})"


__all__ = [
    "DEFAULT_SYSTEMONE_ENDPOINT",
    "DEFAULT_SYSTEMONE_MODEL",
    "SystemOneDecisionProvider",
]
