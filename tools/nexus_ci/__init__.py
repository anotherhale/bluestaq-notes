"""What does "CI is green" mean, and how is it observed?

Two gates need this answer: ``nexus_review`` before a merge and ``nexus_merge``
after one. If each kept its own copy of the rules they would eventually disagree --
one calling a skipped check green, the other calling it unknown -- and the pair
would then authorise a merge the other refuses to record. So "green" is defined
here, once, and both gates import it.

The state is tri-valued rather than boolean. "I did not look" and "I looked and it
was red" are different failures with different remedies -- a broken gate versus a
broken build -- and a bool that defaults to ``False`` reports both identically.
``UNKNOWN`` is therefore the default: a caller that never asked GitHub has not
observed green, and must not be able to claim it by saying nothing.

Observation is deliberately conservative, because the question is "did CI pass at
this head" and every answer short of an unambiguous pass must be non-green:

- no checks configured -> ``UNKNOWN``. A repository with no CI has not passed CI,
  and treating silence as success is how PRs #22 and #23 merged over a failing
  backend.
- any failing or cancelled check -> ``RED``.
- anything pending, skipped or neutral -> ``UNKNOWN``. A pending run is not a
  passing run yet, and a skipped gate is not a satisfied gate.
- every check concluded successfully -> ``GREEN``.

This module holds no network code of its own: reading the rollup is the caller's
job, so the mapping is a pure function over an already-fetched payload and every
case is cheap to test.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol, cast


class Runner(Protocol):
    """The slice of ``subprocess.run`` this module needs, so tests can inject."""

    def __call__(self, argv: list[str], **kw: object) -> subprocess.CompletedProcess[str]: ...


class CiState(StrEnum):
    """What was observed about a commit's CI."""

    UNKNOWN = "UNKNOWN"
    GREEN = "GREEN"
    RED = "RED"

    @property
    def is_green(self) -> bool:
        return self is CiState.GREEN


#: Conclusions that mean the build failed. ``CANCELLED`` and ``STARTUP_FAILURE``
#: are included because a run that never really executed is not a passing run.
FAILING_CONCLUSIONS = frozenset(
    {"FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}
)


class CiError(ValueError):
    """The rollup payload could not be interpreted; do not guess green."""


def _check_token(check: Any) -> str:
    if not isinstance(check, dict):
        raise CiError(f"a status check entry must be an object, got {type(check).__name__}")
    status = check.get("status")
    conclusion = check.get("conclusion")
    state = check.get("state")
    # A CheckRun in flight has ``status: IN_PROGRESS`` and ``conclusion: null``.
    # That is a *pending* check, not a malformed one, so it is recorded as pending
    # rather than raising. Only an entry that says nothing at all is an error.
    if isinstance(status, str) and status.upper() != "COMPLETED":
        return "PENDING"
    if isinstance(conclusion, str):
        return conclusion.upper()
    if isinstance(state, str):
        return state.upper()
    raise CiError("a status check entry had neither a conclusion nor a state")


def parse_rollup(payload: object) -> CiState:
    """Map a ``statusCheckRollup`` payload to a state.

    The payload is what ``gh pr view --json statusCheckRollup`` returns. Entries
    come in two shapes -- CheckRun (``status``/``conclusion``) and StatusContext
    (``state``) -- and both reduce to one comparable token.

    Raises ``CiError`` rather than returning a state when the payload is not
    interpretable. A malformed rollup is not evidence of a passing build, and
    silently mapping it to ``UNKNOWN`` would hide a broken query behind a
    plausible answer.
    """
    if not isinstance(payload, dict):
        raise CiError(f"rollup payload must be an object, got {type(payload).__name__}")
    rollup = payload.get("statusCheckRollup")
    if rollup is None:
        # ``gh`` omits the key entirely when no checks exist.
        return CiState.UNKNOWN
    if not isinstance(rollup, list):
        raise CiError(f"statusCheckRollup must be a list, got {type(rollup).__name__}")
    if not rollup:
        return CiState.UNKNOWN

    states = [_check_token(check) for check in rollup]
    if any(state in FAILING_CONCLUSIONS for state in states):
        return CiState.RED
    if any(state != "SUCCESS" for state in states):
        return CiState.UNKNOWN
    return CiState.GREEN


def from_gh_output(stdout: str) -> CiState:
    """Parse the raw stdout of ``gh pr view --json statusCheckRollup``."""
    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise CiError(f"gh returned unparseable JSON: {exc}") from exc
    return parse_rollup(payload)


def read_ci(pr: int, *, runner: Runner | None = None) -> CiState:
    """Observe a PR head's CI from GitHub, discarding the commit it describes.

    ``runner`` is injectable so tests need no live ``gh``; it defaults to
    ``subprocess.run``. The observation is read, never accepted as an argument -- a
    ``--ci-green`` flag would let the caller assert the very thing the gate exists
    to check, the same reason ``nexus_merge`` reads refs with ``ls-remote`` instead
    of trusting them.
    """
    return observe_ci(pr, runner=runner).state


@dataclass(frozen=True)
class CiObservation:
    """A CI reading and the commit it describes.

    The head is carried with the state because the two come from one ``gh`` call
    and must not be separated. Green CI at commit Y says nothing about head X, and
    resolving the head from a *different* source (``git ls-remote``) invites
    exactly that mismatch: a push between the two calls would let a passing build
    of the old commit authorise the new one.
    """

    state: CiState
    #: The commit the rollup describes, or ``None`` when ``gh`` did not report one.
    head: str | None


def observe_ci(pr: int, *, runner: Runner | None = None) -> CiObservation:
    """Observe a PR's CI together with the head commit it was read at."""
    run: Runner = runner if runner is not None else cast(Runner, subprocess.run)
    result = run(
        ["gh", "pr", "view", str(pr), "--json", "statusCheckRollup,headRefOid"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        # Include the exit status: ``gh`` can fail with empty stderr (a killed
        # process, a proxy error), and an error whose message is empty tells the
        # operator nothing about what broke.
        detail = result.stderr.strip() or f"exit {result.returncode}, no stderr"
        raise CiError(f"gh pr view failed: {detail}")
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise CiError(f"gh returned unparseable JSON: {exc}") from exc
    head = payload.get("headRefOid") if isinstance(payload, dict) else None
    return CiObservation(
        state=parse_rollup(payload),
        head=head if isinstance(head, str) and head else None,
    )
