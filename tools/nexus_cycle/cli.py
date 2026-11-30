"""``python -m nexus_cycle`` -- what to do next, as a stable exit code.

The loop asks one question per cycle. This makes the answer machine-readable so
"continue the mission" is a decision rather than an instruction the agent
interprets differently each time.

Exit codes:

- ``0``  START  -- an eligible ticket is waiting; begin it.
- ``4``  MERGE  -- an approved PR is waiting; integrate it.
- ``5``  REVIEW -- an open PR needs review or remediation.
- ``6``  IDLE   -- nothing to escalate, nothing in flight, nothing eligible.
- ``7``  ESCALATE -- a PR exhausted remediation; a human is needed.
- ``1``  error  -- the world could not be read or is malformed.

``2`` is left unused: it means "lease held" in ``nexus_coord``. ``3`` is left
unused too, because ``nexus_coord`` already uses it for "no task" and ``nexus_select``
uses ``7`` for its own exhausted case; the numbers here are chosen so a caller
reading one exit code never has to guess which tool produced it.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import NoReturn

from nexus_ci import CiState
from nexus_review import Review, ReviewError
from nexus_select import PullRequest, Ticket, TicketError

from . import Action, CycleError, Plan, World, plan

EXIT_START = 0
EXIT_ERROR = 1
EXIT_MERGE = 4
EXIT_REVIEW = 5
EXIT_IDLE = 6
EXIT_ESCALATE = 7
#: Same number as ``nexus_review`` and ``nexus_merge`` use for the same problem, so
#: "11 means fix the build" reads the same whichever tool a coordinator consults.
EXIT_CI_NOT_GREEN = 11

_ACTION_CODES = {
    Action.START: EXIT_START,
    Action.MERGE: EXIT_MERGE,
    Action.REVIEW: EXIT_REVIEW,
    Action.CI_NOT_GREEN: EXIT_CI_NOT_GREEN,
    Action.IDLE: EXIT_IDLE,
    Action.ESCALATE: EXIT_ESCALATE,
}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise SystemExit(EXIT_ERROR)


def _tickets(raw: object) -> list[Ticket]:
    if not isinstance(raw, list):
        raise CycleError("'tickets' must be a list")
    out: list[Ticket] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise CycleError("each ticket must be an object")
        criteria = entry.get("acceptance_criteria", 0)
        if not isinstance(criteria, int) or isinstance(criteria, bool):
            raise CycleError("ticket 'acceptance_criteria' must be an integer")
        labels = entry.get("labels", [])
        if not isinstance(labels, list) or not all(isinstance(x, str) for x in labels):
            raise CycleError("ticket 'labels' must be a list of strings")
        out.append(
            Ticket(
                number=_int(entry, "number"),
                title=_str(entry, "title"),
                state=_state(entry),
                labels=tuple(labels),
                acceptance_criteria=criteria,
            )
        )
    return out


def _state(entry: dict[str, object]) -> str:
    # Present-but-not-a-string is malformed. Coercing would turn a null into
    # "None", which reads as CLOSED and silently retires a live ticket.
    if "state" not in entry:
        return "OPEN"
    value = entry["state"]
    if not isinstance(value, str):
        raise CycleError("ticket 'state' must be a string")
    return value


def _int(entry: dict[str, object], key: str) -> int:
    value = entry.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise CycleError(f"'{key}' must be an integer")
    return value


def _str(entry: dict[str, object], key: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise CycleError(f"'{key}' must be a non-empty string")
    return value


def _pull_requests(raw: object) -> list[PullRequest]:
    if not isinstance(raw, list):
        raise CycleError("'pull_requests' must be a list")
    out: list[PullRequest] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise CycleError("each pull request must be an object")
        ticket = entry.get("ticket")
        if ticket is not None and (not isinstance(ticket, int) or isinstance(ticket, bool)):
            raise CycleError("pull request 'ticket' must be an integer or null")
        out.append(
            PullRequest(
                number=_int(entry, "number"),
                head_branch=_str(entry, "head_branch"),
                base_branch=_str(entry, "base_branch"),
                ticket=ticket,
                state=_state(entry),
            )
        )
    return out


def _reviews(raw: object) -> list[Review]:
    if not isinstance(raw, list):
        raise CycleError("'reviews' must be a list")
    out: list[Review] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise CycleError("each review must be an object")
        out.append(Review.from_dict(entry))
    return out


def _heads(raw: object) -> dict[int, str]:
    if not isinstance(raw, dict):
        raise CycleError("'heads' must be an object mapping PR number to commit")
    out: dict[int, str] = {}
    for key, value in raw.items():
        try:
            number = int(key)
        except (TypeError, ValueError) as exc:
            raise CycleError(f"heads key {key!r} is not a PR number") from exc
        if not isinstance(value, str):
            raise CycleError(f"head for PR {number} must be a string")
        out[number] = value
    return out


def _ci(raw: object) -> dict[int, CiState]:
    """Parse the observed CI per PR. A value that is not a known state is refused.

    Leniency here would be a silent green: an unrecognised string coerced to
    "not green" reads as red, and one coerced to green is exactly the false pass
    this whole gate exists to prevent. Refuse the input instead.
    """
    if not isinstance(raw, dict):
        raise CycleError("'ci' must be an object mapping PR number to a CI state")
    out: dict[int, CiState] = {}
    for key, value in raw.items():
        try:
            number = int(key)
        except (TypeError, ValueError) as exc:
            raise CycleError(f"ci key {key!r} is not a PR number") from exc
        if not isinstance(value, str) or value.upper() not in CiState.__members__:
            raise CycleError(
                f"ci for PR {number} must be one of {sorted(CiState.__members__)}, got {value!r}"
            )
        out[number] = CiState(value.upper())
    return out


def _world(raw: object) -> World:
    if not isinstance(raw, dict):
        raise CycleError("input must be a JSON object")
    return World(
        tickets=_tickets(raw.get("tickets", [])),
        open_prs=_pull_requests(raw.get("pull_requests", [])),
        ledger=_reviews(raw.get("reviews", [])),
        heads=_heads(raw.get("heads", {})),
        ci=_ci(raw.get("ci", {})),
    )


def _emit(result: Plan) -> None:
    payload: dict[str, object] = {
        "action": result.action.value,
        "reason": result.reason,
        "pr": result.pr,
        "ticket": result.ticket,
        "remediation_cycles": result.remediation_cycles,
    }
    if result.selection is not None:
        payload["rejections"] = [
            {"ticket": r.ticket, "reason": r.reason.value} for r in result.selection.rejections
        ]
    print(json.dumps(payload, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(
        prog="nexus_cycle",
        description="Decide the single next action for the autonomous loop.",
    )
    parser.add_argument("--input", required=True, help="path to the observed world (JSON)")
    args = parser.parse_args(argv)

    try:
        with open(args.input) as fh:
            raw = json.load(fh)
        result = plan(_world(raw))
    except (OSError, json.JSONDecodeError, CycleError, TicketError, ReviewError) as exc:
        print(json.dumps({"error": str(exc)}))
        return EXIT_ERROR

    _emit(result)
    return _ACTION_CODES[result.action]


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
