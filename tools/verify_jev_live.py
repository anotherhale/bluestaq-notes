"""Prove the System One adapter against the live Jev service, and record it.

This is the executable half of ``docs/JEV_MCP_INTEGRATION.md``: it drives the
*real* :class:`SystemOneDecisionProvider` through the *real* ``EvaluateDecision``
use case against the live endpoint, and writes a sanitised evidence record.

What it never does:

* print, log, or record the credential — the key is read from the environment and
  used only in the request headers;
* record the approved state verbatim — the evidence carries the field *names* and
  a digest, so a record can be attached to a ticket without disclosing content.

Usage::

    OPENCODE_API_KEY=... .venv/bin/python tools/verify_jev_live.py --out evidence.json

Exit codes: ``0`` every live case behaved as the contract says, ``1`` a case
disagreed, ``2`` no credential is configured (nothing was attempted).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from notes_service.application.use_cases.decisioning import EvaluateDecision
from notes_service.domain.agent.context import ContextEnvelope, DataClassification
from notes_service.domain.agent.decisioning import (
    DecisionKind,
    DecisionQuestion,
    DecisionRequest,
)
from notes_service.infrastructure.decisioning.systemone_provider import (
    DEFAULT_SYSTEMONE_ENDPOINT,
    DEFAULT_SYSTEMONE_MODEL,
    SystemOneDecisionProvider,
)

#: Synthetic facts. Nothing here comes from a record, so the evidence file is
#: safe to publish: it proves the transport, not the tenant.
STATE_FIELDS: tuple[tuple[str, DataClassification, str], ...] = (
    ("note_classification", DataClassification.PUBLIC, "internal"),
    ("sharing_scope", DataClassification.PUBLIC, "team"),
    ("stated_purpose", DataClassification.INTERNAL, "cross-team incident review"),
    ("recipient_count", DataClassification.INTERNAL, "4"),
    ("contains_personal_data", DataClassification.INTERNAL, "false"),
    ("initiated_by_owner", DataClassification.PUBLIC, "true"),
)


def _envelope() -> ContextEnvelope:
    return ContextEnvelope.from_candidates(STATE_FIELDS)


def _provider(*, api_key: str, model: str, timeout: float) -> SystemOneDecisionProvider:
    return SystemOneDecisionProvider(
        endpoint=DEFAULT_SYSTEMONE_ENDPOINT,
        model=model,
        api_key=api_key,
        timeout_seconds=timeout,
    )


def _run_case(
    label: str,
    provider: SystemOneDecisionProvider,
    request: DecisionRequest,
    *,
    min_confidence: float = 0.0,
    expect_outcome: str,
    expect_reason: str | None = None,
) -> dict[str, object]:
    evaluator = EvaluateDecision(provider=provider, enabled=True, min_confidence=min_confidence)
    started = time.perf_counter()
    evaluation = evaluator.run(request)
    elapsed = (time.perf_counter() - started) * 1000
    decision = evaluation.decision
    reason = evaluation.abstention_reason.value if evaluation.abstention_reason else None
    ok = decision.outcome.value == expect_outcome and (
        expect_reason is None or reason == expect_reason
    )
    return {
        "case": label,
        "ok": ok,
        "expected": {"outcome": expect_outcome, "reason": expect_reason},
        "observed": {
            "outcome": decision.outcome.value,
            "reason": reason,
            "kind": decision.kind.value,
            "confidence": round(decision.confidence, 4),
            "score": None if evaluation.score is None else round(evaluation.score, 4),
            "choice": evaluation.choice,
            "probabilities": [list(pair) for pair in decision.probabilities],
            "latency_ms": round(elapsed, 1),
        },
        "provider_name": evaluation.provider_name,
        "context_hash": evaluation.context_hash,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="write the evidence record here")
    parser.add_argument("--model", default=DEFAULT_SYSTEMONE_MODEL)
    args = parser.parse_args(argv)

    api_key = os.environ.get("DECISIONING_SYSTEMONE_API_KEY") or os.environ.get("OPENCODE_API_KEY")
    if not api_key:
        print(
            "no credential: set OPENCODE_API_KEY (or DECISIONING_SYSTEMONE_API_KEY)",
            file=sys.stderr,
        )
        return 2

    envelope = _envelope()
    provider = _provider(api_key=api_key, model=args.model, timeout=30.0)

    cases = [
        _run_case(
            "noul (assertion probability)",
            provider,
            DecisionRequest.from_question(DecisionQuestion.SHARING_CLASSIFICATION_FIT, envelope),
            expect_outcome="decided",
        ),
        _run_case(
            "choice (review path)",
            provider,
            DecisionRequest.from_question(DecisionQuestion.REVIEW_PATH, envelope),
            expect_outcome="decided",
        ),
        _run_case(
            "score (risk score)",
            provider,
            DecisionRequest.from_context(DecisionKind.RISK_SCORE, envelope),
            expect_outcome="decided",
        ),
        # The same live answer, judged against an impossible threshold: the
        # application must turn "unsure" into "no opinion" rather than pass it on.
        _run_case(
            "low confidence (threshold 1.0)",
            provider,
            DecisionRequest.from_question(DecisionQuestion.SHARING_CLASSIFICATION_FIT, envelope),
            min_confidence=1.0,
            expect_outcome="abstained",
            expect_reason="low_confidence",
        ),
        _run_case(
            "invalid credential",
            _provider(api_key="sk-invalid-000", model=args.model, timeout=10.0),
            DecisionRequest.from_question(DecisionQuestion.SHARING_CLASSIFICATION_FIT, envelope),
            expect_outcome="abstained",
            expect_reason="provider_error",
        ),
        _run_case(
            "unknown model",
            _provider(api_key=api_key, model="not-a-model-xyz", timeout=10.0),
            DecisionRequest.from_question(DecisionQuestion.SHARING_CLASSIFICATION_FIT, envelope),
            expect_outcome="abstained",
            expect_reason="provider_error",
        ),
        _run_case(
            "timeout (1ms budget)",
            _provider(api_key=api_key, model=args.model, timeout=0.001),
            DecisionRequest.from_question(DecisionQuestion.SHARING_CLASSIFICATION_FIT, envelope),
            expect_outcome="abstained",
            expect_reason="provider_error",
        ),
    ]

    record = {
        "recorded_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "endpoint": DEFAULT_SYSTEMONE_ENDPOINT,
        "model": args.model,
        "provider_name": provider.name,
        "request_shape": {
            "method": "POST",
            "headers": ["authorization: Bearer <redacted>", "content-type: application/json"],
            "body_keys": ["model", "state", "questions"],
            "state_fields": [name for name, _, _ in STATE_FIELDS],
            "state_digest": str(envelope.context_hash),
            "state_chars": len(envelope.approved_state.text),
        },
        "cases": cases,
    }
    text = json.dumps(record, indent=2, sort_keys=True)
    print(text)
    if args.out:
        args.out.write_text(text + "\n")
    return 0 if all(case["ok"] for case in cases) else 1


if __name__ == "__main__":
    raise SystemExit(main())
