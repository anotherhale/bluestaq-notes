"""Command-line entry point for review-verdict binding.

NEXUS asks this tool a single question before integrating a PR: *is there an
acceptable verdict for the commit that is the head right now?* The tool answers
by comparing the recorded SHA with the live head, and it resolves the live head
itself so the caller cannot pass in a convenient one.

Exit codes are stable, because a shell wrapper must be able to branch on the
answer without parsing text -- the same convention ``nexus_coord`` uses:

- ``0`` — APPROVED: an acceptable verdict exists for this exact head.
- ``1`` — usage or environment error.
- ``4`` — STALE: the head moved after the review; a fresh review is required.
- ``5`` — BLOCKED: no acceptable verdict for this head (never reviewed, or REJECT,
  or an accepting verdict that still carries an unresolved blocking finding).

Exit code ``4`` is distinct from ``5`` on purpose. "The reviewer approved a
commit that is no longer the head" and "nobody approved this commit" call for
different actions from NEXUS: the first is a re-review, the second may be a
review that never happened.

**argparse's own exit code is not a decision.** ``argparse`` exits ``2`` on any
argument error, and ``nexus_coord`` uses ``2`` for ``EXIT_LEASE_HELD``. A wrapper
that maps ``2`` to "lease held" would misread a typo in this tool's arguments as
a lease conflict, so the parser is overridden to exit ``1`` (``EXIT_ERROR``)
instead and keep ``2`` unused. A malformed invocation must never look like a
decision about a review.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import NoReturn

from nexus_ci import CiError, CiObservation, CiState, observe_ci

from . import (
    MAX_REMEDIATION_CYCLES,
    Check,
    Decision,
    Finding,
    Requirement,
    Review,
    ReviewError,
    ReviewLedger,
    Verdict,
    evaluate,
    remediation_state,
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_STALE = 4
EXIT_BLOCKED = 5
#: The remediation limit is spent. Distinct from EXIT_BLOCKED because the
#: required action differs: a blocked PR needs a review, an exhausted one needs
#: the owner. Reusing EXIT_OK here was a real defect -- an automated caller that
#: reads only the exit code would merge a PR whose payload says "escalate".
EXIT_EXHAUSTED = 6
#: The review is acceptable but the build is not. Distinct from EXIT_BLOCKED
#: because the remedy differs: blocked needs a review, this needs a green build.
#: Reusing EXIT_BLOCKED would send a coordinator looking for a review that
#: already exists and is fine.
EXIT_CI_NOT_GREEN = 11

_DECISION_EXIT = {
    Decision.APPROVED: EXIT_OK,
    Decision.STALE: EXIT_STALE,
    Decision.BLOCKED: EXIT_BLOCKED,
    Decision.CI_NOT_GREEN: EXIT_CI_NOT_GREEN,
}


def _emit(payload: dict[str, object]) -> None:
    print(json.dumps(payload, sort_keys=True))


class _Parser(argparse.ArgumentParser):
    """An ArgumentParser whose usage errors exit 1, not argparse's default 2.

    ``2`` means "lease held" in the sibling ``nexus_coord`` CLI. Sharing a shell
    convention while assigning the same number two meanings is how a typo becomes
    a false diagnosis, so this tool keeps ``2`` unused.
    """

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise SystemExit(EXIT_ERROR)


def _live_head(branch: str, remote: str) -> str:
    """Resolve a branch head from the remote, authoritatively.

    ``git ls-remote`` asks the server. ``git rev-parse origin/<branch>`` answers
    from a local ref, and in this clone the fetch refspec maps only
    ``refs/heads/main`` -- so that ref can be a frozen snapshot that looks
    perfectly plausible. The difference is the whole point of the check.
    """
    result = subprocess.run(
        ["git", "ls-remote", "--heads", remote, branch],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise ReviewError(f"git ls-remote failed: {result.stderr.strip()}")
    line = result.stdout.strip()
    if not line:
        raise ReviewError(f"{remote} has no branch {branch!r}")
    return line.split()[0]


def _cmd_record(args: argparse.Namespace, ledger: ReviewLedger) -> int:
    findings = tuple(_finding_from_spec(spec) for spec in (args.finding or []))
    try:
        review = Review(
            sha=args.sha,
            verdict=Verdict(args.verdict),
            reviewer=args.reviewer,
            pr=args.pr,
            requirements=tuple(_requirement_from_spec(spec) for spec in (args.requirement or [])),
            validation=tuple(_check_from_spec(spec) for spec in (args.check or [])),
            findings=findings,
            notes=tuple(args.note or ()),
        )
    except ReviewError as exc:
        _emit({"error": str(exc)})
        return EXIT_ERROR
    ledger.append(review)
    _emit({"recorded": review.to_dict()})
    return EXIT_OK


def _finding_from_spec(spec: str) -> Finding:
    """Parse ``SEVERITY:title`` or ``SEVERITY:title:location``.

    Deliberately positional and minimal: findings recorded by hand should be
    short. The rich fields live in the JSON ledger for anything that needs them.
    """
    parts = spec.split(":", 2)
    if len(parts) < 2:
        raise ReviewError(f"finding {spec!r} must look like 'HIGH:title' or 'HIGH:title:location'")
    severity, title = parts[0].strip().upper(), parts[1].strip()
    location = parts[2].strip() if len(parts) > 2 else ""
    return Finding(severity=severity, title=title, location=location)


def _check_from_spec(spec: str) -> Check:
    """Parse ``command`` or ``command=exit_code``, optionally ``command=exit:notrun``.

    The command is the part that must be quoted truthfully, so it comes first and
    takes the whole string up to the last ``=``; a command may itself contain
    ``=`` (``pytest -k a=b``), and splitting on the first would truncate it.
    """
    ran = True
    body = spec.strip()
    if body.endswith(":notrun"):
        ran, body = False, body[: -len(":notrun")]
    if "=" in body:
        command, _, tail = body.rpartition("=")
        try:
            exit_code = int(tail)
        except ValueError as exc:
            raise ReviewError(f"check {spec!r} must end with an integer exit code") from exc
    else:
        command, exit_code = body, 0
    if not ran and exit_code == 0:
        # Check.__post_init__ refuses this too; failing here names the flag.
        raise ReviewError(f"check {spec!r} is marked :notrun, so it cannot carry exit code 0")
    return Check(command=command.strip(), exit_code=exit_code, ran=ran)


def _requirement_from_spec(spec: str) -> Requirement:
    """Parse ``text`` or ``text=met``.

    Unsatisfied is the default on purpose: a criterion is unmet until the reviewer
    says otherwise, so forgetting the suffix blocks the merge rather than granting
    it.
    """
    text, _, tail = spec.rpartition("=")
    if text and tail.strip().lower() == "met":
        return Requirement(text=text.strip(), satisfied=True)
    return Requirement(text=spec.strip(), satisfied=False)


def _observe_ci(pr: int | None) -> CiObservation:
    """Observe CI for a PR, or an unobserved reading when there is no PR to ask.

    ``UNKNOWN`` blocks, which is the honest answer for a caller that supplied no
    PR: no CI was observed, so none has passed. It is not an error -- a sha-only
    check still works -- but it cannot authorise a merge on its own.
    """
    if pr is None:
        return CiObservation(state=CiState.UNKNOWN, head=None)
    return observe_ci(pr)


def _cmd_check(args: argparse.Namespace, ledger: ReviewLedger) -> int:
    try:
        head = _live_head(args.branch, args.remote)
    except ReviewError as exc:
        _emit({"error": str(exc)})
        return EXIT_ERROR
    review = ledger.latest_for(args.pr) if args.pr is not None else None
    if review is None and args.sha is not None:
        # Fall back to "any review of this sha", for a caller that has no PR
        # number. Still sha-bound; still no override.
        matches = [r for r in ledger.load() if r.sha == args.sha]
        review = matches[-1] if matches else None
    ci = _observe_ci(args.pr)
    decision, reason = evaluate(review, head, ci=ci.state, ci_head=ci.head)
    payload: dict[str, object] = {
        "decision": decision.value,
        "reason": reason,
        "head": head,
        "ci": ci.state.value,
        "ci_head": ci.head,
        "reviewed_sha": review.sha if review else None,
        "verdict": review.verdict.value if review else None,
    }
    if args.pr is not None:
        state = remediation_state(ledger.history_for(args.pr), args.pr)
        payload["remediation_cycles"] = state.cycles
        payload["remediation_remaining"] = state.remaining
        if state.exhausted:
            # Surface it even when the verdict is otherwise fine. A PR at the
            # limit that happens to look approvable is exactly the case where a
            # reader would not think to check the count.
            payload["remediation_exhausted"] = True
            payload["escalate"] = (
                f"remediation limit reached ({state.cycles} of {MAX_REMEDIATION_CYCLES} cycles); "
                "stop the loop and escalate to the owner"
            )
            _emit(payload)
            # The escalation must be visible in the exit code, not only in the
            # payload: a caller that reads one and not the other would merge a
            # PR this decision says to stop on.
            return EXIT_EXHAUSTED
    _emit(payload)
    return _DECISION_EXIT[decision]


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(prog="nexus-review", description=__doc__)
    parser.add_argument(
        "--ledger",
        type=Path,
        default=Path("docs/NEXUS/reviews.json"),
        help="path to the review ledger (default: docs/NEXUS/reviews.json)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    record = sub.add_parser("record", help="record a reviewer verdict against one SHA")
    record.add_argument("--sha", required=True, help="the full 40-character reviewed commit")
    record.add_argument(
        "--verdict", required=True, choices=["APPROVE", "APPROVE_WITH_NOTES", "REJECT"]
    )
    record.add_argument("--reviewer", required=True)
    record.add_argument("--pr", type=int, default=None)
    record.add_argument(
        "--requirement",
        action="append",
        default=None,
        help="an acceptance criterion: 'text' (unmet) or 'text=met' (satisfied)",
    )
    record.add_argument(
        "--check",
        action="append",
        default=None,
        help="a validation check: 'command' (exit 0), 'command=2', or 'command=1:notrun'",
    )
    record.add_argument(
        "--finding",
        action="append",
        default=None,
        metavar="SEVERITY:TITLE[:LOCATION]",
        help="repeatable; SEVERITY is CRITICAL|HIGH|MEDIUM|LOW",
    )
    record.add_argument("--note", action="append", default=None, help="repeatable")

    check = sub.add_parser("check", help="may this head be integrated?")
    check.add_argument("--branch", required=True, help="PR head branch name")
    check.add_argument("--remote", default="origin")
    check.add_argument("--pr", type=int, default=None)
    check.add_argument("--sha", default=None, help="fallback: match a review by sha")

    args = parser.parse_args(argv)
    ledger = ReviewLedger(args.ledger)
    try:
        if args.command == "record":
            return _cmd_record(args, ledger)
        return _cmd_check(args, ledger)
    except (ReviewError, CiError) as exc:
        _emit({"error": str(exc)})
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
