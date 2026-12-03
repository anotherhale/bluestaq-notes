"""Tests for the System One (TypeSafe Jev) provider.

The adapter has four separable obligations, so the tests are grouped by them:

* **what leaves** — the endpoint, the bearer credential, and a body containing
  only facts an envelope approved, with a typed question and no free text;
* **what comes back** — each native answer shape mapped onto the domain, and
  every malformed shape named individually rather than lumped into "bad";
* **what must never escape** — the credential, from a repr, a message, or a
  partially-read error body;
* **the contract** — the shared conformance suite every provider must satisfy.

A :class:`httpx.MockTransport` stands in for the network. It is not a mock of the
code under test: the assertions are about real bytes the real adapter produced.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from notes_service.domain.agent.context import (
    ContextEnvelope,
    DataClassification,
)
from notes_service.domain.agent.decisioning import (
    AbstentionReason,
    DecisionKind,
    DecisionOutcome,
    DecisionQuestion,
    DecisionRequest,
    score_rubric,
)
from notes_service.infrastructure.decisioning.decision_wire import MAX_RESPONSE_BYTES
from notes_service.infrastructure.decisioning.systemone_provider import (
    DEFAULT_SYSTEMONE_ENDPOINT,
    DEFAULT_SYSTEMONE_MODEL,
    SystemOneDecisionProvider,
)
from notes_service.infrastructure.decisioning.systemone_wire import (
    QUESTION_ID,
    build_request,
    decision_from_response,
    expected_answer_type,
    question_body,
)
from tests.agent.test_decision_provider_conformance import assert_provider_conformance

_ENDPOINT = "https://opencode.example.test/inference/systemone/v1/systemone"
_KEY = "sk-test-0123456789abcdef"

_ENVELOPE = ContextEnvelope.from_candidates(
    [
        ("requested_action", DataClassification.PUBLIC, "export_all_notes"),
        ("actor_role", DataClassification.PUBLIC, "team_administrator"),
        ("stated_purpose", DataClassification.INTERNAL, "quarterly audit"),
        ("note_title", DataClassification.CONFIDENTIAL, "a confidential title"),
    ]
)


def _choice_request() -> DecisionRequest:
    return DecisionRequest.from_question(DecisionQuestion.REVIEW_PATH, _ENVELOPE)


def _assertion_request() -> DecisionRequest:
    return DecisionRequest.from_question(DecisionQuestion.PURPOSE_CONSISTENCY, _ENVELOPE)


def _score_request() -> DecisionRequest:
    return DecisionRequest.from_context(DecisionKind.RISK_SCORE, _ENVELOPE)


def _answer(payload: dict[str, Any], status: int = 200) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"answers": {QUESTION_ID: payload}})

    return handler


def _provider(handler: Any, **kwargs: Any) -> SystemOneDecisionProvider:
    kwargs.setdefault("endpoint", _ENDPOINT)
    kwargs.setdefault("api_key", _KEY)
    return SystemOneDecisionProvider(
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        **kwargs,
    )


def _capturing_provider(
    payload: dict[str, Any], captured: list[httpx.Request], **kwargs: Any
) -> SystemOneDecisionProvider:
    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"answers": {QUESTION_ID: payload}})

    return _provider(handler, **kwargs)


# --------------------------------------------------------------------------
# What leaves the process.
# --------------------------------------------------------------------------


def test_posts_to_the_configured_endpoint_with_the_configured_model() -> None:
    captured: list[httpx.Request] = []
    provider = _capturing_provider(
        {"type": "choice", "choice": "standard_review", "confidence": 0.8}, captured
    )
    provider.decide(_choice_request())

    assert len(captured) == 1
    request = captured[0]
    assert request.method == "POST"
    assert str(request.url) == _ENDPOINT
    body = json.loads(request.content)
    assert body["model"] == DEFAULT_SYSTEMONE_MODEL


def test_sends_the_credential_as_a_bearer_token() -> None:
    captured: list[httpx.Request] = []
    provider = _capturing_provider(
        {"type": "choice", "choice": "standard_review", "confidence": 0.8}, captured
    )
    provider.decide(_choice_request())
    assert captured[0].headers["authorization"] == f"Bearer {_KEY}"


def test_body_carries_only_the_approved_state() -> None:
    """The confidential field is above the envelope ceiling and must not travel."""
    captured: list[httpx.Request] = []
    provider = _capturing_provider(
        {"type": "choice", "choice": "standard_review", "confidence": 0.8}, captured
    )
    provider.decide(_choice_request())
    body = json.loads(captured[0].content)

    assert "export_all_notes" in body["state"]
    assert "quarterly audit" in body["state"]
    assert "a confidential title" not in body["state"]
    # And nothing that is not in the approved state: no digest, no ids.
    assert "correlation" not in json.dumps(body)
    assert str(_ENVELOPE.context_hash) not in json.dumps(body)


def test_choice_question_is_typed_and_offers_exactly_the_candidates() -> None:
    captured: list[httpx.Request] = []
    provider = _capturing_provider(
        {"type": "choice", "choice": "standard_review", "confidence": 0.8}, captured
    )
    request = _choice_request()
    provider.decide(request)
    question = json.loads(captured[0].content)["questions"][QUESTION_ID]

    assert question["type"] == "choice"
    assert set(question["criteria"]) == set(request.candidates)
    assert question["instructions"] == DecisionQuestion.REVIEW_PATH.instruction


def test_assertion_question_is_sent_as_a_noul() -> None:
    captured: list[httpx.Request] = []
    provider = _capturing_provider({"type": "noul", "noul": 0.9}, captured)
    provider.decide(_assertion_request())
    question = json.loads(captured[0].content)["questions"][QUESTION_ID]
    assert question["type"] == "noul"
    assert "criteria" not in question


def test_score_question_carries_our_rubric_as_criteria() -> None:
    request = _score_request()
    question = question_body(request)
    assert question["type"] == "score"
    assert tuple(question["criteria"]) == score_rubric(DecisionKind.RISK_SCORE)


def test_body_is_identical_for_a_reordered_candidate_set() -> None:
    """Order independence is the adapter's property, not a hope about the vendor."""
    forward = DecisionRequest.from_context(
        DecisionKind.CANDIDATE_SELECTION, _ENVELOPE, candidates=("alpha", "beta", "gamma")
    )
    reverse = DecisionRequest.from_context(
        DecisionKind.CANDIDATE_SELECTION, _ENVELOPE, candidates=("gamma", "beta", "alpha")
    )
    assert json.dumps(build_request("m", forward), sort_keys=True) == json.dumps(
        build_request("m", reverse), sort_keys=True
    )


# --------------------------------------------------------------------------
# What comes back: each native answer shape.
# --------------------------------------------------------------------------


def test_choice_answer_maps_choice_confidence_and_distribution() -> None:
    provider = _provider(
        _answer(
            {
                "type": "choice",
                "choice": "elevated_review",
                "confidence": 0.62,
                "probabilities": {
                    "standard_review": 0.3,
                    "elevated_review": 0.62,
                    "specialist_review": 0.08,
                },
            }
        )
    )
    decision = provider.decide(_choice_request())

    assert decision.outcome is DecisionOutcome.DECIDED
    assert decision.choice == "elevated_review"
    assert decision.confidence == pytest.approx(0.62)
    assert decision.probabilities == (
        ("elevated_review", 0.62),
        ("specialist_review", 0.08),
        ("standard_review", 0.3),
    )


def test_noul_answer_becomes_a_score_with_typsafe_confidence_formula() -> None:
    provider = _provider(_answer({"type": "noul", "noul": 0.9}))
    decision = provider.decide(_assertion_request())

    assert decision.outcome is DecisionOutcome.DECIDED
    assert decision.score == pytest.approx(0.9)
    assert decision.confidence == pytest.approx(0.8)  # |2 * 0.9 - 1|
    assert decision.probabilities == (("false", pytest.approx(0.1)), ("true", 0.9))


def test_score_answer_is_normalized_by_the_rubric_length() -> None:
    rubric = score_rubric(DecisionKind.RISK_SCORE)
    provider = _provider(
        _answer(
            {
                "type": "score",
                "score": 3.0,
                "confidence": 0.7,
                "probabilities": {"0": 0.0, "1": 0.1, "2": 0.2, "3": 0.5, "4": 0.2},
            }
        )
    )
    decision = provider.decide(_score_request())

    assert decision.outcome is DecisionOutcome.DECIDED
    assert decision.score == pytest.approx(3.0 / (len(rubric) - 1))
    assert decision.confidence == pytest.approx(0.7)
    # Labels are our rubric text, never strings echoed by the vendor.
    assert dict(decision.probabilities)[rubric[3]] == pytest.approx(0.5)
    assert all(label in rubric for label, _ in decision.probabilities)


def test_absent_distribution_is_legal_and_yields_none() -> None:
    provider = _provider(
        _answer({"type": "choice", "choice": "standard_review", "confidence": 0.9})
    )
    decision = provider.decide(_choice_request())
    assert decision.outcome is DecisionOutcome.DECIDED
    assert decision.probabilities == ()


# --------------------------------------------------------------------------
# What must be refused: every malformed shape, named individually.
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        {"type": "choice", "choice": "not_offered", "confidence": 0.9},
        {"type": "choice", "choice": "standard_review"},
        {"type": "choice", "choice": "standard_review", "confidence": "0.9"},
        {"type": "choice", "choice": "standard_review", "confidence": True},
        {"type": "choice", "choice": "standard_review", "confidence": 1.5},
        {"type": "choice", "choice": "standard_review", "confidence": -0.1},
        {"type": "choice", "choice": "standard_review", "confidence": 0.9, "probabilities": {}},
        {
            "type": "choice",
            "choice": "standard_review",
            "confidence": 0.9,
            "probabilities": {"x": 1.0},
        },
        {
            "type": "choice",
            "choice": "standard_review",
            "confidence": 0.9,
            "probabilities": {"standard_review": 2.0},
        },
        {"type": "noul", "noul": 0.9},  # wrong type for a choice question
        {"type": "score", "score": 1.0, "confidence": 0.9},
        {"choice": "standard_review", "confidence": 0.9},  # no type
    ],
)
def test_malformed_choice_answers_abstain(payload: dict[str, Any]) -> None:
    decision = _provider(_answer(payload)).decide(_choice_request())
    assert decision.outcome is DecisionOutcome.ABSTAINED
    assert decision.reason is AbstentionReason.MALFORMED_OUTPUT


@pytest.mark.parametrize(
    "payload",
    [
        {"type": "noul"},
        {"type": "noul", "noul": True},
        {"type": "noul", "noul": 1.2},
        {"type": "choice", "choice": "alpha", "confidence": 0.9},
    ],
)
def test_malformed_noul_answers_abstain(payload: dict[str, Any]) -> None:
    decision = _provider(_answer(payload)).decide(_assertion_request())
    assert decision.outcome is DecisionOutcome.ABSTAINED
    assert decision.reason is AbstentionReason.MALFORMED_OUTPUT


def test_non_finite_probability_abstains() -> None:
    """JSON allows a bare ``NaN`` token, and ``float('nan')`` is not in [0, 1]."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=b'{"answers": {"decision": {"type": "noul", "noul": NaN}}}'
        )

    decision = _provider(handler).decide(_assertion_request())
    assert decision.outcome is DecisionOutcome.ABSTAINED
    assert decision.reason is AbstentionReason.MALFORMED_OUTPUT


@pytest.mark.parametrize(
    "payload",
    [
        {"type": "score", "confidence": 0.9},
        {"type": "score", "score": -1.0, "confidence": 0.9},
        {"type": "score", "score": 99.0, "confidence": 0.9},
        {"type": "score", "score": 1.0},
        {"type": "score", "score": 1.0, "confidence": 0.9, "probabilities": {}},
        {"type": "score", "score": 1.0, "confidence": 0.9, "probabilities": {"9": 0.5}},
        {"type": "score", "score": 1.0, "confidence": 0.9, "probabilities": {"top": 0.5}},
        {"type": "noul", "noul": 0.5},
    ],
)
def test_malformed_score_answers_abstain(payload: dict[str, Any]) -> None:
    decision = _provider(_answer(payload)).decide(_score_request())
    assert decision.outcome is DecisionOutcome.ABSTAINED
    assert decision.reason is AbstentionReason.MALFORMED_OUTPUT


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"answers": {}},
        {"answers": {"other": {"type": "noul", "noul": 0.5}}},
        {"answers": {QUESTION_ID: "not-an-object"}},
    ],
)
def test_envelope_without_our_answer_abstains(payload: dict[str, Any]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    decision = _provider(handler).decide(_choice_request())
    assert decision.outcome is DecisionOutcome.ABSTAINED
    assert decision.reason is AbstentionReason.MALFORMED_OUTPUT


def test_a_refusal_is_its_own_reason_not_a_malformed_answer() -> None:
    """The model declining is a legal answer, and must not look like a bug.

    Jev can answer any question with ``{"type": "refusal"}``. Reporting that as
    ``MALFORMED_OUTPUT`` would send an operator hunting a parsing bug, and as
    ``PROVIDER_ERROR`` would send them hunting an outage. It is neither: the
    provider was reached, understood the question, and declined.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "jev-1.13-free",
                "answers": {QUESTION_ID: {"type": "refusal"}},
            },
        )

    decision = _provider(handler).decide(_choice_request())

    assert decision.outcome is DecisionOutcome.ABSTAINED
    assert decision.reason is AbstentionReason.PROVIDER_REFUSED


def test_non_json_body_abstains() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>gateway</html>")

    decision = _provider(handler).decide(_choice_request())
    assert decision.reason is AbstentionReason.MALFORMED_OUTPUT


# --------------------------------------------------------------------------
# Transport failure: an abstention, never an exception.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("status", [400, 401, 403, 422, 429, 500, 503])
def test_http_error_abstains_as_provider_error(status: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"error": {"message": "nope"}})

    decision = _provider(handler).decide(_choice_request())
    assert decision.outcome is DecisionOutcome.ABSTAINED
    assert decision.reason is AbstentionReason.PROVIDER_ERROR


def test_connection_failure_abstains_as_provider_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    decision = _provider(handler).decide(_choice_request())
    assert decision.reason is AbstentionReason.PROVIDER_ERROR


def test_timeout_abstains_as_provider_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    decision = _provider(handler).decide(_choice_request())
    assert decision.reason is AbstentionReason.PROVIDER_ERROR


def test_declared_oversized_body_is_refused_before_reading() -> None:
    read: list[int] = []

    def body() -> Any:
        read.append(1)
        yield b"x"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-length": str(MAX_RESPONSE_BYTES + 1)},
            content=body(),
        )

    decision = _provider(handler).decide(_choice_request())
    assert decision.reason is AbstentionReason.MALFORMED_OUTPUT
    assert read == [], "the body must not be read once the declared length exceeds the cap"


def test_streamed_oversized_body_is_cut_off() -> None:
    chunk = b"x" * (MAX_RESPONSE_BYTES // 2)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=iter([chunk, chunk, chunk]))

    decision = _provider(handler).decide(_choice_request())
    assert decision.reason is AbstentionReason.MALFORMED_OUTPUT


# --------------------------------------------------------------------------
# The credential never escapes.
# --------------------------------------------------------------------------


def test_repr_does_not_contain_the_credential() -> None:
    provider = _provider(_answer({}))
    assert _KEY not in repr(provider)
    assert _KEY not in str(provider)


def test_error_body_is_not_surfaced_in_the_abstention() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": {"message": f"token {_KEY} rejected"}})

    decision = _provider(handler).decide(_choice_request())
    assert _KEY not in decision.rationale
    assert _KEY not in repr(decision)


def test_a_request_without_approved_state_abstains_without_calling_out() -> None:
    called: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        called.append(request)
        return httpx.Response(200, json={})

    provider = _provider(handler)
    request = DecisionRequest(kind=DecisionKind.RISK_SCORE, context_hash=_ENVELOPE.context_hash)
    decision = provider.decide(request)
    assert decision.reason is AbstentionReason.MALFORMED_OUTPUT
    assert called == []


# --------------------------------------------------------------------------
# Construction: an adapter that cannot be configured safely must not exist.
# --------------------------------------------------------------------------


@pytest.mark.parametrize("endpoint", ["http://opencode.example.test", "ftp://x", "x"])
def test_refuses_a_non_https_endpoint(endpoint: str) -> None:
    with pytest.raises(ValueError, match="must use https"):
        _provider(_answer({}), endpoint=endpoint)


@pytest.mark.parametrize("model", ["", "two words", "a" * 81, "-leading"])
def test_refuses_a_model_that_is_not_a_bounded_identifier(model: str) -> None:
    with pytest.raises(ValueError, match="model must be a bounded identifier"):
        _provider(_answer({}), model=model)


@pytest.mark.parametrize("timeout", [0.0, -1.0, float("inf")])
def test_refuses_a_nonsensical_timeout(timeout: float) -> None:
    with pytest.raises(ValueError, match="timeout_seconds must be a positive number"):
        _provider(_answer({}), timeout_seconds=timeout)


def test_default_endpoint_and_model_are_the_documented_ones() -> None:
    assert DEFAULT_SYSTEMONE_ENDPOINT == ("https://opencode.ai/inference/systemone/v1/systemone")
    assert DEFAULT_SYSTEMONE_MODEL == "jev-1.13-free"


# --------------------------------------------------------------------------
# Wire-level unit coverage that does not need a transport.
# --------------------------------------------------------------------------


def test_expected_answer_type_covers_every_kind() -> None:
    for kind in DecisionKind:
        assert expected_answer_type(kind) in {"choice", "noul", "score"}
    assert expected_answer_type(DecisionKind.INTENT_ROUTING) == "choice"
    assert expected_answer_type(DecisionKind.ASSERTION_PROBABILITY) == "noul"
    assert expected_answer_type(DecisionKind.RISK_SCORE) == "score"


def test_every_score_kind_has_a_rubric_the_adapter_can_send() -> None:
    """A ``score`` question without a rubric would be normalized by nothing.

    ``ASSERTION_PROBABILITY`` is a score *kind* but is asked as ``noul``, so it is
    the one kind that legitimately has no rubric; everything the adapter would
    actually send as ``score`` must have ordered levels.
    """
    for kind in DecisionKind:
        if expected_answer_type(kind) != "score":
            continue
        rubric = score_rubric(kind)
        assert len(rubric) >= 2, kind
        assert len(set(rubric)) == len(rubric), f"duplicate rubric level for {kind}"


def test_decision_from_response_never_raises_on_hostile_payloads() -> None:
    request = _choice_request()
    for payload in [None, [], "x", 42, {"answers": None}, {"answers": {"decision": []}}]:
        decision = decision_from_response(request, payload)
        assert decision.outcome is DecisionOutcome.ABSTAINED


# --------------------------------------------------------------------------
# The shared contract.
# --------------------------------------------------------------------------


def test_systemone_satisfies_the_shared_provider_contract() -> None:
    """The NEX-035 suite, run against the adapter a real deployment would use."""

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        question = body["questions"][QUESTION_ID]
        if question["type"] == "choice":
            first = sorted(question["criteria"])[0]
            answer: dict[str, Any] = {
                "type": "choice",
                "choice": first,
                "confidence": 0.9,
                "probabilities": {first: 0.9},
            }
        elif question["type"] == "noul":
            answer = {"type": "noul", "noul": 0.9}
        else:
            answer = {"type": "score", "score": 1.0, "confidence": 0.9}
        return httpx.Response(200, json={"answers": {QUESTION_ID: answer}})

    assert_provider_conformance(_provider(handler))
