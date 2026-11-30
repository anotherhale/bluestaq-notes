"""Tests for the MCP decision provider adapter.

The adapter's job is narrow and testable: turn a bounded question into a JSON-RPC
``tools/call`` over streamable HTTP, and turn *any* response — good, bad, hostile,
or absent — into either a contract-legal :class:`Decision` or an abstention. The
tests are organised by that boundary rather than by method:

* the message that leaves (a valid JSON-RPC envelope, a minimal question);
* the envelope that comes back (each protocol failure named individually);
* the tool result that comes back (both MCP shapes, and each malformed shape);
* the construction rules (an adapter that cannot be configured safely must not
  exist at all);
* and the shared conformance suite, which is the contract every adapter satisfies.

A fake transport stands in for the network. It is not a mock of the code under
test: every assertion is about real adapter behaviour against real bytes.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from notes_service.domain.agent.context import (
    ContextEnvelope,
    ContextField,
    ContextHash,
    DataClassification,
)
from notes_service.domain.agent.decisioning import (
    AbstentionReason,
    DecisionKind,
    DecisionOutcome,
    DecisionRequest,
)
from notes_service.infrastructure.decisioning.decision_wire import MAX_RESPONSE_BYTES
from notes_service.infrastructure.decisioning.mcp_provider import McpDecisionProvider
from tests.agent.test_decision_provider_conformance import assert_provider_conformance

_ENDPOINT = "https://jev.example.test/mcp"
_TOOL = "decide"


def _minted_hash() -> ContextHash:
    return ContextEnvelope(
        fields=(
            ContextField(
                name="note_body",
                classification=DataClassification.PUBLIC,
                value="mcp adapter test",
            ),
        ),
        ceiling=DataClassification.INTERNAL,
    ).context_hash


CONTEXT = _minted_hash()


def _choice_request(*candidates: str) -> DecisionRequest:
    return DecisionRequest(
        kind=DecisionKind.INTENT_ROUTING,
        context_hash=CONTEXT,
        candidates=candidates or ("alpha", "beta"),
    )


def _score_request() -> DecisionRequest:
    return DecisionRequest(kind=DecisionKind.RISK_SCORE, context_hash=CONTEXT)


def _provider(handler: Any, **kwargs: Any) -> McpDecisionProvider:
    return McpDecisionProvider(
        name=kwargs.pop("name", "mcp"),
        endpoint=kwargs.pop("endpoint", _ENDPOINT),
        tool_name=kwargs.pop("tool_name", _TOOL),
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        **kwargs,
    )


def _json_response(payload: Any, status: int = 200) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json=payload)

    return handler


def _structured(payload: dict[str, Any]) -> Any:
    """A JSON-RPC response whose result carries ``structuredContent``."""
    return _json_response(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {"content": [], "structuredContent": payload},
        }
    )


def _content_block(text: str) -> Any:
    """A JSON-RPC response whose result carries a single text content block."""
    return _json_response(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {"content": [{"type": "text", "text": text}]},
        }
    )


# --------------------------------------------------------------------------
# Construction: an unsafe adapter must not be constructible.
# --------------------------------------------------------------------------


def test_constructs_with_a_valid_configuration() -> None:
    provider = _provider(_structured({"confidence": 0.9, "choice": "alpha"}))
    assert provider.name == "mcp"


@pytest.mark.parametrize("bad_name", ["", "Vendor", "vendor name", "a" * 81, "vendor\nname"])
def test_rejects_a_name_that_is_not_an_identifier(bad_name: str) -> None:
    with pytest.raises(ValueError, match="invalid decision provider name"):
        _provider(_structured({}), name=bad_name)


@pytest.mark.parametrize("bad_endpoint", ["http://jev.test", "ftp://x", "jev.test"])
def test_refuses_a_non_https_endpoint(bad_endpoint: str) -> None:
    with pytest.raises(ValueError, match="must use https"):
        _provider(_structured({}), endpoint=bad_endpoint)


@pytest.mark.parametrize("bad_timeout", [0.0, -1.0, float("inf")])
def test_refuses_a_nonsensical_timeout(bad_timeout: float) -> None:
    with pytest.raises(ValueError, match="timeout_seconds must be a positive number"):
        _provider(_structured({}), timeout_seconds=bad_timeout)


@pytest.mark.parametrize("bad_tool", ["", "   "])
def test_refuses_an_empty_tool_name(bad_tool: str) -> None:
    """An MCP call with no tool name can never succeed, so it fails at boot."""
    with pytest.raises(ValueError, match="tool_name must not be empty"):
        _provider(_structured({}), tool_name=bad_tool)


# --------------------------------------------------------------------------
# The message that leaves: a valid JSON-RPC tools/call carrying the question.
# --------------------------------------------------------------------------


def test_a_choice_request_is_a_valid_jsonrpc_tools_call() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        captured["headers"] = dict(request.headers)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {}})

    _provider(handler).decide(_choice_request("beta", "alpha", "gamma"))

    body = captured["body"]
    assert body["jsonrpc"] == "2.0"
    assert body["id"] == 1
    assert body["method"] == "tools/call"
    assert body["params"]["name"] == "decide"
    # The arguments are the minimal question: kind + sorted candidates, and no
    # platform context (no context_hash, no correlation id, no field names).
    assert body["params"]["arguments"] == {
        "kind": "intent_routing",
        "candidates": ["alpha", "beta", "gamma"],
    }
    assert "context_hash" not in json.dumps(body)


def test_a_score_request_carries_no_candidates() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {}})

    _provider(handler).decide(_score_request())

    assert captured["body"]["params"]["arguments"] == {"kind": "risk_score"}


def test_the_request_advertises_mcp_and_accepts_both_response_shapes() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["headers"] = {k.lower(): v for k, v in request.headers.items()}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {}})

    _provider(handler).decide(_choice_request())

    assert captured["headers"]["mcp-protocol-version"]
    assert "application/json" in captured["headers"]["accept"]
    assert "text/event-stream" in captured["headers"]["accept"]


def test_the_api_key_is_sent_as_a_bearer_token() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["headers"] = {k.lower(): v for k, v in request.headers.items()}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {}})

    _provider(handler, api_key="sekret").decide(_choice_request())

    assert captured["headers"]["authorization"] == "Bearer sekret"


def test_the_same_question_produces_a_byte_identical_body() -> None:
    """Order-independence is structural: sorted candidates, fixed id."""
    bodies: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(request.content)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {}})

    provider = _provider(handler)
    provider.decide(_choice_request("alpha", "beta", "gamma"))
    provider.decide(_choice_request("gamma", "beta", "alpha"))

    assert bodies[0] == bodies[1]


# --------------------------------------------------------------------------
# The answer that comes back: a legal result in either MCP shape.
# --------------------------------------------------------------------------


def test_a_structured_content_choice_is_decided() -> None:
    provider = _provider(_structured({"confidence": 0.9, "choice": "alpha"}))
    decision = provider.decide(_choice_request("alpha", "beta"))
    assert decision.outcome is DecisionOutcome.DECIDED
    assert decision.choice == "alpha"


def test_a_text_content_block_choice_is_decided() -> None:
    """MCP lets a tool return its payload as JSON in a text content block."""
    provider = _provider(_content_block(json.dumps({"confidence": 0.8, "choice": "beta"})))
    decision = provider.decide(_choice_request("alpha", "beta"))
    assert decision.outcome is DecisionOutcome.DECIDED
    assert decision.choice == "beta"


def test_a_score_kind_is_decided() -> None:
    provider = _provider(_structured({"confidence": 0.7, "score": 0.42}))
    decision = provider.decide(_score_request())
    assert decision.outcome is DecisionOutcome.DECIDED
    assert decision.score == pytest.approx(0.42)


def test_structured_content_is_preferred_over_content() -> None:
    """When both are present the typed shape wins; it is the explicit answer."""
    handler = _json_response(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "structuredContent": {"confidence": 0.9, "choice": "alpha"},
                "content": [
                    {"type": "text", "text": json.dumps({"confidence": 0.9, "choice": "beta"})}
                ],
            },
        }
    )
    decision = _provider(handler).decide(_choice_request("alpha", "beta"))
    assert decision.choice == "alpha"


def test_an_sse_response_is_parsed() -> None:
    """A streamable-HTTP server may answer with text/event-stream."""
    frame = (
        "event: message\n"
        'data: {"jsonrpc": "2.0", "id": 1, "result": '
        '{"structuredContent": {"confidence": 0.9, "choice": "alpha"}}}\n\n'
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=frame.encode(), headers={"content-type": "text/event-stream"}
        )

    decision = _provider(handler).decide(_choice_request("alpha", "beta"))
    assert decision.outcome is DecisionOutcome.DECIDED
    assert decision.choice == "alpha"


# --------------------------------------------------------------------------
# Protocol failures: each named individually, each an abstention.
# --------------------------------------------------------------------------


def _assert_abstained(provider: McpDecisionProvider, reason: AbstentionReason) -> None:
    decision = provider.decide(_choice_request("alpha", "beta"))
    assert decision.outcome is DecisionOutcome.ABSTAINED
    assert decision.reason is reason


def test_a_non_200_status_is_a_provider_error() -> None:
    _assert_abstained(_provider(_json_response({}, status=500)), AbstentionReason.PROVIDER_ERROR)


def test_a_transport_failure_is_a_provider_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unreachable")

    _assert_abstained(_provider(handler), AbstentionReason.PROVIDER_ERROR)


def test_a_non_json_body_is_malformed() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not json at all")

    _assert_abstained(_provider(handler), AbstentionReason.MALFORMED_OUTPUT)


def test_a_json_body_that_is_not_an_object_is_malformed() -> None:
    _assert_abstained(_provider(_json_response([1, 2, 3])), AbstentionReason.MALFORMED_OUTPUT)


def test_a_wrong_jsonrpc_version_is_malformed() -> None:
    handler = _json_response({"jsonrpc": "1.0", "id": 1, "result": {}})
    _assert_abstained(_provider(handler), AbstentionReason.MALFORMED_OUTPUT)


def test_a_mismatched_id_is_malformed() -> None:
    """A response to a different request is not an answer to ours."""
    handler = _json_response(
        {
            "jsonrpc": "2.0",
            "id": 999,
            "result": {"structuredContent": {"confidence": 0.9, "choice": "alpha"}},
        }
    )
    _assert_abstained(_provider(handler), AbstentionReason.MALFORMED_OUTPUT)


def test_a_jsonrpc_error_member_is_a_provider_error() -> None:
    handler = _json_response(
        {"jsonrpc": "2.0", "id": 1, "error": {"code": -32603, "message": "internal"}}
    )
    _assert_abstained(_provider(handler), AbstentionReason.PROVIDER_ERROR)


def test_a_tool_level_is_error_is_a_provider_error() -> None:
    """``isError: true`` is a provider-side failure, not a malformed answer.

    The tool ran and failed; that is the vendor's problem, the same situation as a
    5xx — so it maps to ``PROVIDER_ERROR``, and its (possibly partial) content is
    never parsed as an answer.
    """
    handler = _json_response(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "isError": True,
                "content": [
                    {"type": "text", "text": json.dumps({"confidence": 0.9, "choice": "alpha"})}
                ],
            },
        }
    )
    _assert_abstained(_provider(handler), AbstentionReason.PROVIDER_ERROR)


def test_a_missing_result_is_malformed() -> None:
    _assert_abstained(
        _provider(_json_response({"jsonrpc": "2.0", "id": 1})), AbstentionReason.MALFORMED_OUTPUT
    )


def test_an_unrecognised_result_without_is_error_is_malformed_not_provider_error() -> None:
    """The other side of the ``isError`` split: a well-formed envelope whose result
    is simply not a shape we recognise is *malformed*, not a provider failure. If
    the two were conflated, an operator could not tell a broken tool from a bad
    answer."""
    handler = _json_response({"jsonrpc": "2.0", "id": 1, "result": {"foo": "bar"}})
    _assert_abstained(_provider(handler), AbstentionReason.MALFORMED_OUTPUT)


def test_a_result_with_no_recognisable_payload_is_malformed() -> None:
    handler = _json_response({"jsonrpc": "2.0", "id": 1, "result": {"content": []}})
    _assert_abstained(_provider(handler), AbstentionReason.MALFORMED_OUTPUT)


def test_a_text_block_that_is_not_json_is_malformed() -> None:
    _assert_abstained(_provider(_content_block("just words")), AbstentionReason.MALFORMED_OUTPUT)


def test_an_unoffered_choice_is_malformed() -> None:
    _assert_abstained(
        _provider(_structured({"confidence": 0.9, "choice": "gamma"})),
        AbstentionReason.MALFORMED_OUTPUT,
    )


def test_a_boolean_confidence_is_malformed() -> None:
    """``true`` is an int in Python; it must not become a 1.0-confidence answer."""
    _assert_abstained(
        _provider(_structured({"confidence": True, "choice": "alpha"})),
        AbstentionReason.MALFORMED_OUTPUT,
    )


def test_a_confidence_out_of_range_is_malformed() -> None:
    _assert_abstained(
        _provider(_structured({"confidence": 1.5, "choice": "alpha"})),
        AbstentionReason.MALFORMED_OUTPUT,
    )


def test_an_oversized_declared_body_is_refused_before_reading() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"x",
            headers={"content-length": str(MAX_RESPONSE_BYTES + 1)},
        )

    _assert_abstained(_provider(handler), AbstentionReason.MALFORMED_OUTPUT)


# --------------------------------------------------------------------------
# The shared conformance contract, and a real use-case pass through the seam.
# --------------------------------------------------------------------------


def test_the_mcp_adapter_satisfies_the_conformance_contract() -> None:
    """The same suite the stub and the HTTP adapter pass, against MCP transport.

    The conformance suite asks a choice question and a score question of every
    kind; this fake answers both shapes legally so the *transport* is what is
    under test, not the fake's judgment.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        arguments = json.loads(request.content)["params"]["arguments"]
        if "candidates" in arguments:
            payload: dict[str, Any] = {
                "confidence": 0.9,
                "choice": min(arguments["candidates"]),
            }
        else:
            payload = {"confidence": 0.9, "score": 0.5}
        return httpx.Response(
            200,
            json={"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": payload}},
        )

    assert_provider_conformance(_provider(handler))


def test_the_adapter_is_usable_through_the_evaluate_decision_use_case() -> None:
    from notes_service.application.use_cases.decisioning import EvaluateDecision

    provider = _provider(_structured({"confidence": 0.9, "choice": "alpha"}))
    evaluation = EvaluateDecision(provider=provider, min_confidence=0.5).run(
        _choice_request("alpha", "beta")
    )
    assert evaluation.is_decided
    assert evaluation.provider_name == "mcp"
    assert evaluation.choice == "alpha"
