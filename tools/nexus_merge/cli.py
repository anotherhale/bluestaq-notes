"""``python -m nexus_merge`` -- verify a merge landed where it was allowed to.

NEXUS asks this tool one question after integrating: *did that merge actually land
on ``ai-dev``, and did ``main`` stay untouched?* It resolves the refs itself so a
caller cannot pass in a convenient answer, for the same reason ``nexus_review``
resolves the live head rather than trusting one.

Exit codes follow the convention ``nexus_coord``, ``nexus_review`` and
``nexus_select`` use. ``2`` is left unused: it means "lease held" in
``nexus_coord``.

- ``0`` — VERIFIED: merged into the integration branch, release branch unchanged.
- ``1`` — usage or environment error (including a failed ref read).
- ``8`` — NOT_MERGED: the PR is not merged, or the integration branch did not move.
- ``9`` — WRONG_BASE: the PR merged into something other than ``ai-dev``. A merge
  into ``main`` lands here, and must never be recorded as delivered.
- ``10`` — RELEASE_MOVED: ``ai-dev`` was the base, but ``main`` moved anyway.

``9`` and ``10`` are separate because they call for different actions: the first
is a branch-policy breach to be reported to the owner, the second means something
else advanced the release branch in the same step and the operation must be
inspected before anything is recorded as successful.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from typing import NoReturn

from . import (
    INTEGRATION_BRANCH,
    RELEASE_BRANCH,
    CiState,
    MergeError,
    MergeFacts,
    MergeOutcome,
    verify,
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_NOT_MERGED = 8
EXIT_WRONG_BASE = 9
EXIT_RELEASE_MOVED = 10
EXIT_CI_NOT_GREEN = 11

_OUTCOME_CODES = {
    MergeOutcome.VERIFIED: EXIT_OK,
    MergeOutcome.NOT_MERGED: EXIT_NOT_MERGED,
    MergeOutcome.WRONG_BASE: EXIT_WRONG_BASE,
    MergeOutcome.RELEASE_MOVED: EXIT_RELEASE_MOVED,
    MergeOutcome.CI_NOT_GREEN: EXIT_CI_NOT_GREEN,
}


class _Parser(argparse.ArgumentParser):
    """Usage errors exit 1, keeping ``2`` unused (it means "lease held")."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise SystemExit(EXIT_ERROR)


def _emit(payload: dict[str, object]) -> None:
    print(json.dumps(payload, sort_keys=True))


def _ref(remote: str, branch: str) -> str:
    """Read a branch head from the remote, authoritatively.

    ``git ls-remote`` and never ``rev-parse``: this clone's fetch refspec maps only
    ``refs/heads/main``, so ``origin/<branch>`` can be a frozen snapshot that
    agrees with itself and with a stale state file while being wrong. An empty
    result means the branch does not exist, which is a hard error here -- silently
    treating a missing branch as "unchanged" is how a moved ``main`` gets missed.
    """
    result = subprocess.run(
        ["git", "ls-remote", remote, f"refs/heads/{branch}"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise OSError(f"git ls-remote failed: {result.stderr.strip()}")
    for line in result.stdout.splitlines():
        sha, _, ref = line.partition("\t")
        if ref.strip() == f"refs/heads/{branch}":
            return sha.strip()
    raise OSError(f"branch {branch!r} not found on {remote!r}")


def _pr_facts(pr: int) -> tuple[bool, str]:
    """Read a PR's merged state and base branch from the GitHub API."""
    result = subprocess.run(
        ["gh", "pr", "view", str(pr), "--json", "state,baseRefName"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise OSError(f"gh pr view failed: {result.stderr.strip()}")
    payload = json.loads(result.stdout)
    if not isinstance(payload, dict):
        raise OSError("gh pr view returned an unexpected payload")
    merged = str(payload.get("state", "")).upper() == "MERGED"
    base = payload.get("baseRefName")
    if not isinstance(base, str):
        raise OSError("gh pr view returned no base branch")
    return merged, base


def _ci_state(pr: int) -> CiState:
    """Observe the PR head's CI conclusion from GitHub.

    This is read, never accepted as an argument. A ``--ci-green`` flag would let the
    caller assert the very thing the gate exists to check -- the same reason this
    tool reads the refs itself instead of taking them on trust.

    Mapping is deliberately conservative, because the question is "did CI pass at
    this head", and every answer that is not an unambiguous pass must be non-green:

    - no checks configured -> ``UNKNOWN``. A repository with no CI has not passed
      CI, and treating silence as success is how the #22/#23 merges happened.
    - any failing or cancelled check -> ``RED``.
    - any still pending, or skipped, or neutral -> ``UNKNOWN``. A pending run is not
      a passing run yet, and a skipped gate is not a satisfied gate.
    - all concluded successfully -> ``GREEN``.
    """
    result = subprocess.run(
        [
            "gh",
            "pr",
            "view",
            str(pr),
            "--json",
            "statusCheckRollup",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise OSError(f"gh pr view --json statusCheckRollup failed: {result.stderr.strip()}")
    payload = json.loads(result.stdout)
    if not isinstance(payload, dict):
        raise OSError("gh pr view returned an unexpected payload")
    rollup = payload.get("statusCheckRollup")
    if rollup is None:
        return CiState.UNKNOWN
    if not isinstance(rollup, list):
        raise OSError("statusCheckRollup was not a list")
    if not rollup:
        return CiState.UNKNOWN

    states: list[str] = []
    for check in rollup:
        if not isinstance(check, dict):
            raise OSError("a status check entry was not an object")
        # A CheckRun in flight has ``status: IN_PROGRESS`` and ``conclusion: null``;
        # that is a *pending* check, not a malformed one, so it is recorded as
        # pending rather than raising. Only an entry that says nothing at all is an
        # error.
        status = check.get("status")
        conclusion = check.get("conclusion")
        state = check.get("state")
        if isinstance(status, str) and status.upper() != "COMPLETED":
            states.append("PENDING")
        elif isinstance(conclusion, str):
            states.append(conclusion.upper())
        elif isinstance(state, str):
            states.append(state.upper())
        else:
            raise OSError("a status check entry had neither a conclusion nor a state")

    failing = {"FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"}
    if any(s in failing for s in states):
        return CiState.RED
    if any(s != "SUCCESS" for s in states):
        # PENDING/EXPECTED/QUEUED/IN_PROGRESS/SKIPPED/NEUTRAL all land here.
        return CiState.UNKNOWN
    return CiState.GREEN


def _cmd_verify(args: argparse.Namespace) -> int:
    merged, base = _pr_facts(args.pr)
    facts = MergeFacts(
        pr=args.pr,
        merged=merged,
        base_branch=base,
        integration_before=args.integration_before,
        integration_after=_ref(args.remote, INTEGRATION_BRANCH),
        release_before=args.release_before,
        release_after=_ref(args.remote, RELEASE_BRANCH),
        ci=_ci_state(args.pr),
    )
    verdict = verify(facts)
    _emit(
        {
            "pr": args.pr,
            "outcome": verdict.outcome.value,
            "reason": verdict.reason,
            "integration_branch": INTEGRATION_BRANCH,
            "release_branch": RELEASE_BRANCH,
            "integration_after": facts.integration_after,
            "release_after": facts.release_after,
            "ci": facts.ci.value,
        }
    )
    return _OUTCOME_CODES[verdict.outcome]


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(
        prog="nexus_merge",
        description="Verify a merged PR landed on ai-dev and left main untouched.",
    )
    parser.add_argument("--pr", type=int, required=True, help="pull request number")
    parser.add_argument(
        "--remote", default="origin", help="git remote to read refs from (default: origin)"
    )
    parser.add_argument(
        "--integration-before",
        required=True,
        help=f"{INTEGRATION_BRANCH} head observed before the merge",
    )
    parser.add_argument(
        "--release-before",
        required=True,
        help=f"{RELEASE_BRANCH} head observed before the merge",
    )
    args = parser.parse_args(argv)

    if args.pr <= 0:
        _emit({"error": "PR number must be positive"})
        return EXIT_ERROR

    try:
        return _cmd_verify(args)
    except (OSError, MergeError, json.JSONDecodeError) as exc:
        _emit({"error": str(exc)})
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
