"""``python -m nexus_merge`` -- verify a merge landed where it was allowed to.

NEXUS asks this tool one question after integrating: *did that merge actually land
on ``ai-dev``, and did ``main`` stay untouched?* It resolves the refs itself so a
caller cannot pass in a convenient answer, for the same reason ``nexus_review``
resolves the live head rather than trusting one.

"Resolves the refs itself" now includes the *before* ref. ``--integration-before``
used to be required and was never checked, so any value that merely differed from
the new head satisfied ``integration_advanced``: a fabricated SHA produced
``VERIFIED`` for a real merge. The value is now read as the first parent of the
PR's merge commit, and a supplied value that disagrees with it is refused.

``--release-before`` is anchored too, though it cannot be derived after the fact:
the comparison is made against the ``release_head`` the previous verification
recorded in ``docs/NEXUS/CHECKPOINT.json``, so a ``main`` that moved between runs
surfaces as ``RELEASE_MOVED`` instead of being absorbed into a freshly copied
"before" value. A supplied value that disagrees with the record is refused.

Exit codes follow the convention ``nexus_coord``, ``nexus_review`` and
``nexus_select`` use. ``2`` is left unused: it means "lease held" in
``nexus_coord``.

- ``0`` — VERIFIED: merged into the integration branch, release branch unchanged.
- ``1`` — usage or environment error: a failed ref read, a merged PR with no merge
  commit, a ``--integration-before`` that disagrees with the merge commit's parent,
  or a checkpoint with no ``release_head`` to compare against.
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
from pathlib import Path
from typing import NoReturn

from nexus_ci import CiError, read_ci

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


def _pr_facts(pr: int) -> tuple[bool, str, str | None]:
    """Read a PR's merged state, base branch and merge commit from GitHub."""
    result = subprocess.run(
        ["gh", "pr", "view", str(pr), "--json", "state,baseRefName,mergeCommit"],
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
    merge_commit = payload.get("mergeCommit")
    commit = merge_commit.get("oid") if isinstance(merge_commit, dict) else None
    return merged, base, commit if isinstance(commit, str) and commit else None


def _merge_parent(pr: int, commit: str) -> str:
    """The integration head the PR merged onto: its merge commit's first parent.

    This is the value ``--integration-before`` used to assert, and asserting it
    was the hole: ``integration_advanced`` is ``before != after``, so any value
    that merely differed from the new head read as "the branch advanced". A
    fabricated SHA produced ``VERIFIED`` for a real merge before this existed.
    """
    result = subprocess.run(
        ["gh", "api", f"repos/{{owner}}/{{repo}}/commits/{commit}"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise OSError(f"gh api commits/{commit} failed: {result.stderr.strip()}")
    payload = json.loads(result.stdout)
    parents = payload.get("parents") if isinstance(payload, dict) else None
    if not parents:
        # Rebase merges have no merge commit of their own. Refusing is the honest
        # answer: without ancestry there is no observable "before" to check.
        raise OSError(
            f"PR #{pr} merged at {commit} but that commit has no parent; "
            f"{INTEGRATION_BRANCH} integrates with squash merges"
        )
    sha = parents[0].get("sha") if isinstance(parents[0], dict) else None
    if not isinstance(sha, str) or not sha.strip():
        raise OSError(f"commit {commit} returned no parent SHA")
    return sha.strip()


def _ci_state(pr: int) -> CiState:
    """Observe the PR head's CI conclusion from GitHub.

    The rules for what counts as green live in ``nexus_ci``, so this gate and
    ``nexus_review`` cannot drift into disagreeing about a skipped or pending
    check. This is read, never accepted as an argument: a ``--ci-green`` flag
    would let the caller assert the very thing the gate exists to check, the same
    reason the refs are read here rather than taken on trust.
    """
    try:
        return read_ci(pr)
    except CiError as exc:
        # A failed observation is not a red build, but it must not be a pass
        # either. Surface it so the caller sees a broken gate, not a broken build.
        raise OSError(str(exc)) from exc


def _recorded_release_head(path: Path) -> str:
    """The release head the last verification recorded, from the checkpoint.

    ``release_before`` cannot be derived after the fact the way
    ``integration_before`` can, so it is anchored to durable state instead: each
    run compares ``main`` with the head the previous run recorded. A ``main`` that
    moved between runs then surfaces as ``RELEASE_MOVED`` rather than being
    absorbed into a freshly copied "before" value.
    """
    if not path.exists():
        raise OSError(
            f"no checkpoint at {path}; the release head a verification compares "
            "against is recorded there as release_head"
        )
    try:
        payload = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise OSError(f"checkpoint {path} is not valid JSON: {exc}") from exc
    head = payload.get("release_head") if isinstance(payload, dict) else None
    if not isinstance(head, str) or not head.strip():
        raise OSError(
            f"checkpoint {path} records no release_head; record the {RELEASE_BRANCH} "
            "head you last observed so the next verification can detect a move"
        )
    return head.strip()


def _cmd_verify(args: argparse.Namespace) -> int:
    merged, base, merge_commit = _pr_facts(args.pr)
    integration_after = _ref(args.remote, INTEGRATION_BRANCH)
    if merged:
        if merge_commit is None:
            raise OSError(
                f"PR #{args.pr} reports merged but GitHub returns no merge commit; "
                f"{INTEGRATION_BRANCH} integrates with squash merges, which do have one"
            )
        integration_before = _merge_parent(args.pr, merge_commit)
    else:
        # NOT_MERGED is decided before any question about the branch, so there is
        # nothing to derive from and nothing the caller's value could prove.
        integration_before = integration_after
    if args.integration_before is not None and args.integration_before != integration_before:
        raise OSError(
            f"--integration-before {args.integration_before!r} is not the parent of PR "
            f"#{args.pr}'s merge commit ({integration_before!r}); the branch advanced "
            "from the merge commit's parent, not from the value supplied"
        )
    release_before = _recorded_release_head(args.checkpoint)
    if args.release_before is not None and args.release_before != release_before:
        raise OSError(
            f"--release-before {args.release_before!r} is not the {RELEASE_BRANCH} head "
            f"recorded in {args.checkpoint} ({release_before!r}); the comparison is made "
            "against the recorded value, not against the value supplied"
        )
    facts = MergeFacts(
        pr=args.pr,
        merged=merged,
        base_branch=base,
        integration_before=integration_before,
        integration_after=integration_after,
        release_before=release_before,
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
        default=None,
        help=(
            f"optional: the {INTEGRATION_BRANCH} head you believe the merge started "
            "from. The parent of the PR's merge commit is read from GitHub and is what "
            "the verdict uses; a value that disagrees is refused rather than believed"
        ),
    )
    parser.add_argument(
        "--release-before",
        default=None,
        help=(
            f"optional: the {RELEASE_BRANCH} head you believe the merge started from. The "
            "value recorded in --checkpoint is what the verdict compares against; a value "
            "that disagrees is refused rather than believed"
        ),
    )
    parser.add_argument(
        "--checkpoint",
        type=Path,
        default=Path("docs/NEXUS/CHECKPOINT.json"),
        help=(
            "checkpoint holding release_head, the release head the last verification "
            "recorded (default: docs/NEXUS/CHECKPOINT.json)"
        ),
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
