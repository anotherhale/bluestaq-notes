"""A model-backed answer composer, reached over HTTPS.

The deterministic composer is the shipped default and stays the fallback. This
adapter is the other half of the composition port: the same brief, the same
invariants, better prose. It is wired only when a deployment asks for it, and it
degrades to the deterministic composer on every failure, so a model that is down,
slow, verbose or wrong cannot make the Ask experience worse than not having one.

Five decisions carry the security argument.

**It is selected explicitly, never inferred.** Setting an endpoint does not turn
composition over to a model; ``ASK_COMPOSER=model`` does, and ``Settings`` refuses
an endpoint without that selection. Sending authorized excerpts to a third party
is a disclosure decision and belongs to an operator who wrote it down.

**The brief is the whole input.** The body is built from
:class:`~notes_service.application.ports.answer_composition.CompositionBrief`
alone — no repository, no principal, no clock. A composer cannot widen its own
evidence because it is never handed the means to.

**The model writes prose, not facts.** Citations are copied from the evidence by
the wire module, and status and confidence come from the application's fixed
rules. See :mod:`.composition_wire` for why that split is structural.

**A bad answer is a fallback, never a 500 and never a half-answer.** Transport
error, timeout, non-200, oversized or non-JSON body, an unknown source id, a
missing headline: each raises :class:`CompositionUnavailable`, the use case logs
it and composes deterministically, and the answer says the fallback happened
(``diagnostics.composition_fallback``). Rejection is total — a composition is not
repaired.

**The body is read under a hard byte cap.** The same bounded reader the judgment
transports use, so "what we hold" is bounded on every HTTP adapter in the
platform rather than per adapter.
"""

from __future__ import annotations

import json
import math

import httpx

from notes_service.application.ports.answer_composition import (
    ComposedAnswer,
    CompositionBrief,
)
from notes_service.infrastructure.composition.composition_wire import (
    composition_from_payload,
    request_body,
)
from notes_service.infrastructure.decisioning.decision_wire import MAX_RESPONSE_BYTES
from notes_service.infrastructure.decisioning.http_bounds import (
    declared_length,
    read_bounded,
)

_DEFAULT_TIMEOUT_SECONDS = 20.0


class CompositionUnavailable(RuntimeError):
    """The composer could not produce an answer. The caller falls back."""


class HttpAnswerComposer:
    """An :class:`~notes_service.application.ports.answer_composition.AnswerComposer`."""

    def __init__(
        self,
        *,
        name: str = "http-composer",
        endpoint: str,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: float = _DEFAULT_TIMEOUT_SECONDS,
        http_client: httpx.Client | None = None,
    ) -> None:
        # Configuration defects fail at startup, not on the first question: a
        # composer that cannot be reached is an operator mistake, and discovering
        # it as a silently degraded answer hides it indefinitely.
        if not isinstance(name, str) or not name.strip() or len(name) > 80:
            raise ValueError("composer name must be 1-80 characters")
        if not endpoint.lower().startswith("https://"):
            raise ValueError("composer endpoint must use https")
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("composer timeout_seconds must be a positive number")

        self._name = name.strip()
        self._endpoint = endpoint
        self._api_key = api_key
        self._model = model
        self._http = http_client or httpx.Client(timeout=timeout_seconds)

    @property
    def name(self) -> str:
        return self._name

    def compose(self, brief: CompositionBrief) -> ComposedAnswer:
        if not brief.evidence:
            # Nothing to compose from. The deterministic composer owns the
            # no-evidence wording, and it is the wording the product reviewed.
            raise CompositionUnavailable("no evidence to compose from")

        try:
            with self._http.stream(
                "POST",
                self._endpoint,
                json=request_body(brief, model=self._model),
                headers=self._headers(),
            ) as response:
                if response.status_code != 200:
                    # The vendor's error body is never read: it can echo the
                    # request or the credential, and neither belongs in our logs.
                    raise CompositionUnavailable(f"composer returned {response.status_code}")

                declared = declared_length(response)
                if declared is not None and declared > MAX_RESPONSE_BYTES:
                    raise CompositionUnavailable("composer answer declared oversized")
                body = read_bounded(response)
                if body is None:
                    raise CompositionUnavailable("composer answer exceeded the byte cap")
        except httpx.HTTPError as exc:
            raise CompositionUnavailable("composer transport failed") from exc

        try:
            payload = json.loads(body)
        except ValueError as exc:
            raise CompositionUnavailable("composer answer is not JSON") from exc

        return composition_from_payload(payload, brief)

    def _headers(self) -> dict[str, str]:
        """Request headers. Never logged, never included in an error path."""
        headers = {"content-type": "application/json", "accept": "application/json"}
        if self._api_key is not None:
            headers["authorization"] = f"Bearer {self._api_key}"
        return headers


__all__ = ["CompositionUnavailable", "HttpAnswerComposer"]
