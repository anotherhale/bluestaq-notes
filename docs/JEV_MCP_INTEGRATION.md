# Jev / System One — MCP decision-provider integration

Status: **transport implemented and tested; live vendor endpoint BLOCKED pending an
authoritative contract.** This document records exactly what is done, what is not,
and why, so nothing here is mistaken for a live integration that has not happened.

Related: issue #7, ADR-011 (unified authorization), ADR-012 (context assembly
before judgment), `docs/ENTERPRISE_AGENTIC_EXPANSION_SPEC.md` (WP6).

---

## 1. What the integration is

Jev / System One is a *judgment* service: it is asked a bounded, structured
question (route this intent, score this risk, select among these candidates) and
returns a bounded, **advisory** answer. It never authorizes anything. That
boundary already exists as the provider-neutral
[`DecisionProvider`](../src/notes_service/application/ports/decisioning.py) port;
this work adds the transport a real vendor is reached over.

The path this repository could actually **verify** is **MCP (Model Context
Protocol)**. MCP is a published, versioned wire protocol — JSON-RPC 2.0 over a
transport, with a `tools/call` method — so an adapter written against *that*
contract is checkable from the specification alone. A bespoke vendor endpoint is
not, and writing one against an invented shape is precisely what issue #7
forbids. So the delivered slice is: *implement the MCP transport correctly and
make the vendor's tool name and arguments configuration.* The live Jev endpoint
remains blocked (section 6); the transport it will be spoken over is done.

## 2. The three providers behind one port

| Provider | Transport | When selected | Purpose |
| --- | --- | --- | --- |
| `StubDecisionProvider` | none (offline) | no endpoint configured | Deterministic, dependency-free; abstains under any real threshold. The safe default. |
| `HttpDecisionProvider` | HTTPS POST | `DECISIONING_HTTP_ENDPOINT` set | A bare-REST vendor with a `{kind, candidates}` → `{confidence, choice/score}` shape. |
| `McpDecisionProvider` | streamable-HTTP MCP | `DECISIONING_MCP_ENDPOINT` set | A vendor that exposes judgment as an MCP **tool**. The Jev/System One path. |

Selection is in `bootstrap/container.py`. If both endpoints are set, **MCP wins**
deterministically. Selecting a transport never changes what a valid answer *is*:
the HTTP and MCP adapters share one parser,
[`decision_wire.py`](../src/notes_service/infrastructure/decisioning/decision_wire.py),
so a bound tightened for one applies to the other. That is a security property,
not tidiness — two independent parsers would let the platform's definition of a
legal judgment depend on which transport a deployment happened to configure.

## 3. The MCP wire contract

### Request — one `tools/call`

```jsonc
{
  "jsonrpc": "2.0",
  "id": 1,
  "method": "tools/call",
  "params": {
    "name": "<DECISIONING_MCP_TOOL_NAME>",
    "arguments": { "kind": "intent_routing", "candidates": ["alpha", "beta"] }
  }
}
```

Headers: `content-type: application/json`, `accept: application/json,
text/event-stream`, `mcp-protocol-version: 2024-11-05`, and
`authorization: Bearer <DECISIONING_MCP_API_KEY>` when a key is configured.

Two properties are deliberate and load-bearing:

- **The arguments are the minimal question.** `kind` plus *sorted* `candidates`.
  No context hash, no correlation id, no excluded-field names. Sorting makes
  order-independence structural: the same candidate set produces a byte-identical
  body, so a deterministic vendor must answer the same way.
- **The vendor cannot abstain, only be unsure.** There is no `abstained` outcome
  on the wire. The vendor answers a confidence; the caller's threshold in
  `EvaluateDecision` turns a low one into an abstention. Abstention policy stays
  in the application where it is auditable.

### Response — `tools/call` result

The adapter accepts the answer in **either** MCP result shape:

```jsonc
// preferred: typed structured content
{ "jsonrpc": "2.0", "id": 1,
  "result": { "structuredContent": { "confidence": 0.9, "choice": "alpha" } } }

// also accepted: a JSON object in a text content block
{ "jsonrpc": "2.0", "id": 1,
  "result": { "content": [ { "type": "text",
              "text": "{\"confidence\":0.9,\"choice\":\"alpha\"}" } ] } }
```

A `text/event-stream` response is parsed by extracting its `data:` frame. When
both shapes are present, `structuredContent` wins (it is the explicit answer).

The payload the adapter then reads is small and every field is bounded:

| Field | For | Rule |
| --- | --- | --- |
| `confidence` | all | finite number in `[0.0, 1.0]`; a JSON `true` is **rejected** (bool is int in Python) |
| `choice` | choice kinds | must be one of the candidates the caller offered |
| `score` | score kinds | finite number in `[0.0, 1.0]` |
| `rationale` | optional | single line (control chars → space), truncated to 400 chars, marked when cut |

Unknown extra keys are ignored: every field is read explicitly, so an extra key
has no path into the result, and a vendor may add a field without breaking us.

## 4. Failure behaviour — an abstention, never an exception

The port promises a provider does not raise for a business condition, and the
adapter holds to that for every failure it can name. MCP has failure modes a REST
endpoint does not, and they are distinguished so an operator can tell a protocol
problem from a network one:

| Situation | Abstention reason |
| --- | --- |
| transport error, timeout, connection dropped mid-read | `PROVIDER_ERROR` |
| non-200 HTTP status (body never read) | `PROVIDER_ERROR` |
| JSON-RPC `error` member present | `PROVIDER_ERROR` |
| `jsonrpc` is not `"2.0"` | `MALFORMED_OUTPUT` |
| response `id` does not match the request id | `MALFORMED_OUTPUT` |
| result carries `isError: true` (tool-level failure) | `MALFORMED_OUTPUT` |
| result is neither `structuredContent` nor a JSON text block | `MALFORMED_OUTPUT` |
| non-JSON body, non-object body, oversized declared/streamed body | `MALFORMED_OUTPUT` |
| payload field out of bounds, or a choice not offered | `MALFORMED_OUTPUT` |

The use case (`EvaluateDecision`) still guards the call, because an adapter is
third-party code and can fail in a way it did not anticipate. A raised exception
becomes `PROVIDER_ERROR`; a contract-violating `Decision` becomes
`MALFORMED_OUTPUT`.

## 5. Configuration

All settings default to off/unset; a deployment opts in explicitly.

```bash
DECISIONING_ENABLED=true                    # the master flag; still gates every call
DECISIONING_MIN_CONFIDENCE=0.5              # below this, an opinion abstains
DECISIONING_MCP_ENDPOINT=https://jev.example.test/mcp   # must be https://
DECISIONING_MCP_TOOL_NAME=decide            # REQUIRED with the endpoint
DECISIONING_MCP_PROVIDER_NAME=jev           # identifier recorded in telemetry
DECISIONING_MCP_API_KEY=...                 # bearer token; never logged
DECISIONING_MCP_TIMEOUT_SECONDS=5.0         # in (0, 60]
```

Startup validation refuses a misconfiguration at **boot**, not on the first
advisory a human is waiting for:

- a non-`https://` endpoint is rejected;
- an MCP endpoint **without a tool name** is rejected (an MCP `tools/call` with no
  tool name can never succeed — a guaranteed runtime failure belongs at boot);
- an out-of-range timeout is rejected;
- the provider name must be a bounded identifier (it reaches logs and API
  responses, so a newline in it is a log-injection vector).

Secrets follow the existing convention: configuration/environment only, never
committed, never echoed. The `.env.example` block is commented out and carries no
values.

## 6. What is BLOCKED, and why

**The live Jev / System One endpoint is not integrated, because no authoritative
vendor contract is available.** No API, MCP, or protocol documentation for Jev /
System One exists in this repository or is reachable to this agent. Writing an
adapter against a guessed endpoint, tool name, or argument shape would be
inventing a contract — exactly what issue #7 forbids — and would produce a
"working" integration that fails against the real service.

What unblocks it is concrete and small:

1. an authoritative Jev / System One MCP (or API) contract: the endpoint URL, the
   tool name, and the tool's argument/result schema;
2. test credentials.

With those, the remaining work is configuration plus a recorded live
request/response, not new code: the transport, the bounded parsing, the
conformance suite and the resilience tests are all in place and pass today.

Until then, `DecisioningEnabled` with no endpoint configured uses the stub, which
abstains under any real threshold — so the platform behaves deterministically and
never treats a non-existent judgment as authority.

## 7. Testing and evidence

- `tests/agent/test_mcp_decision_provider.py` — construction guards; the outgoing
  JSON-RPC envelope; both result shapes and the SSE frame; every protocol failure
  above named individually; the shared conformance suite
  (`assert_provider_conformance`) run against the MCP transport; and a pass
  through the real `EvaluateDecision` use case.
- `tests/agent/test_decision_provider_conformance.py` — the contract every
  adapter must satisfy; the MCP adapter passes the same suite as the stub.
- `tests/bootstrap/test_decision_provider_selection.py` — MCP config validation
  (https, tool-name coupling, timeout) and selection (MCP endpoint selects the
  adapter; MCP wins when both are set). Proven load-bearing: neutering the MCP
  branch in the container turns two selection tests red.

The `http_provider` and MCP adapters share `decision_wire`, so the existing HTTP
adapter tests continue to exercise the same parsing through their transport.

## 8. Honest limits

- This adapter speaks **stateless** streamable-HTTP MCP: one POST per call, no
  `initialize` handshake, no server-initiated notifications. A judgment service
  is the shape this fits; a stateful server needing a negotiated session is a
  larger change and is out of scope for this slice.
- The byte cap bounds **size, not duration**. `httpx` timeouts are per socket
  operation, so a peer that drips one byte inside each timeout can hold the call
  open longer than `timeout_seconds`. Bounding wall-clock needs a deadline
  propagated from the caller — the same limit the HTTP adapter records.
- The rationale is truncated rather than fatal: a verbose explanation is not a
  wrong answer, and discarding a legal answer for a long rationale would let
  vendor verbosity deny a decision.
