"""``python -m nexus_retry`` -- retry or stop, as an exit code.

Exit codes are disjoint from ``nexus_cycle`` and ``nexus_resume`` so a caller
reading one number never guesses which tool produced it:

- ``0``  RETRY     -- retry after the emitted ``delay_seconds``.
- ``4``  BLOCKED   -- stop; the work is not ours (e.g. another run holds it).
- ``7``  ESCALATE  -- stop; the failure will not fix itself, a human is needed.
- ``1``  error     -- the input is malformed.

``7`` deliberately matches ``nexus_cycle`` and ``nexus_resume``: "escalate"
means the same thing to the loop whichever tool said it. ``4`` is new and
deliberately *not* ``0``: a caller that conflates "blocked" with "retry" is the
bug this exists to prevent.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import NoReturn

from . import (
    Attempt,
    Decision,
    Failure,
    FailureKind,
    RetryDecision,
    RetryError,
    decide,
)

EXIT_RETRY = 0
EXIT_ERROR = 1
EXIT_BLOCKED = 4
EXIT_ESCALATE = 7

_DECISION_CODES = {
    Decision.RETRY: EXIT_RETRY,
    Decision.BLOCKED: EXIT_BLOCKED,
    Decision.ESCALATE: EXIT_ESCALATE,
}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise SystemExit(EXIT_ERROR)


def _int(entry: dict[str, object], key: str) -> int:
    value = entry.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise RetryError(f"'{key}' must be an integer")
    return value


def _failure(raw: object) -> Failure:
    if not isinstance(raw, dict):
        raise RetryError("'failure' must be an object")
    kind = raw.get("kind")
    if not isinstance(kind, str):
        raise RetryError("failure 'kind' must be a string")
    try:
        parsed = FailureKind(kind)
    except ValueError:
        raise RetryError(f"unknown failure kind: {kind!r}") from None
    fingerprint = raw.get("fingerprint")
    if not isinstance(fingerprint, str) or not fingerprint.strip():
        raise RetryError("failure 'fingerprint' must be a non-empty string")
    return Failure(kind=parsed, fingerprint=fingerprint)


def _emit(result: RetryDecision) -> None:
    print(
        json.dumps(
            {
                "decision": result.decision.value,
                "delay_seconds": result.delay_seconds,
                "reason": result.reason,
            },
            sort_keys=True,
        )
    )


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(
        prog="nexus_retry",
        description="Decide whether a failed phase may be retried.",
    )
    parser.add_argument("--input", required=True, help="path to the failure input (JSON)")
    args = parser.parse_args(argv)

    try:
        with open(args.input) as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict):
            raise RetryError("input must be a JSON object")
        attempt = Attempt(failure=_failure(raw.get("failure")), attempt=_int(raw, "attempt"))
        previous_raw = raw.get("previous")
        previous = None if previous_raw is None else _failure(previous_raw)
        max_attempts = raw.get("max_attempts")
        if max_attempts is None:
            result = decide(attempt, previous)
        else:
            if not isinstance(max_attempts, int) or isinstance(max_attempts, bool):
                raise RetryError("'max_attempts' must be an integer")
            result = decide(attempt, previous, max_attempts=max_attempts)
    except (OSError, json.JSONDecodeError, RetryError) as exc:
        print(json.dumps({"error": str(exc)}))
        return EXIT_ERROR

    _emit(result)
    return _DECISION_CODES[result.decision]
