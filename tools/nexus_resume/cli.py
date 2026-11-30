"""``python -m nexus_resume`` -- where an interrupted run resumes, as an exit code.

Exit codes are disjoint from ``nexus_cycle``'s so a caller reading one number
never has to guess which tool produced it:

- ``0``  START         -- nothing active; this ticket is eligible.
- ``8``  CONTINUE_PR   -- an open PR exists; resume its lifecycle.
- ``9``  CONTINUE_TASK -- interrupted mid-implementation; resume the task.
- ``6``  IDLE          -- nothing active, nothing eligible.
- ``7``  ESCALATE      -- checkpoint and GitHub disagree; a human is needed.
- ``1``  error         -- the checkpoint or world is malformed.

``6`` and ``7`` deliberately match ``nexus_cycle``: idle and escalate mean the
same thing to the loop regardless of which tool answered.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import NoReturn

from nexus_select import PullRequest, Ticket, TicketError

from . import (
    Checkpoint,
    CompletedWork,
    ResumeAction,
    ResumeDecision,
    ResumeError,
    resume,
)

EXIT_START = 0
EXIT_ERROR = 1
EXIT_IDLE = 6
EXIT_ESCALATE = 7
EXIT_CONTINUE_PR = 8
EXIT_CONTINUE_TASK = 9

_ACTION_CODES = {
    ResumeAction.START: EXIT_START,
    ResumeAction.CONTINUE_PR: EXIT_CONTINUE_PR,
    ResumeAction.CONTINUE_TASK: EXIT_CONTINUE_TASK,
    ResumeAction.IDLE: EXIT_IDLE,
    ResumeAction.ESCALATE: EXIT_ESCALATE,
}


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise SystemExit(EXIT_ERROR)


def _int(entry: dict[str, object], key: str) -> int:
    value = entry.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ResumeError(f"'{key}' must be an integer")
    return value


def _str(entry: dict[str, object], key: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ResumeError(f"'{key}' must be a non-empty string")
    return value


def _checkpoint(raw: object) -> Checkpoint:
    if not isinstance(raw, dict):
        raise ResumeError("'checkpoint' must be an object")
    active = raw.get("active_task")
    if active is not None and not isinstance(active, str):
        raise ResumeError("checkpoint 'active_task' must be a string or null")
    completed_raw = raw.get("completed", [])
    if not isinstance(completed_raw, list):
        raise ResumeError("checkpoint 'completed' must be a list")
    completed: list[CompletedWork] = []
    for entry in completed_raw:
        # The real checkpoint mixes prose and objects. A prose entry is skipped:
        # it cannot contradict GitHub because it carries no number to compare.
        if isinstance(entry, str):
            continue
        if not isinstance(entry, dict):
            raise ResumeError("each completed entry must be an object or a string")
        pr_number = entry.get("pr")
        if pr_number is not None and (
            not isinstance(pr_number, int) or isinstance(pr_number, bool)
        ):
            raise ResumeError("completed 'pr' must be an integer or null")
        completed.append(CompletedWork(issue=_int(entry, "issue"), pr=pr_number))
    return Checkpoint(active_task=active, completed=tuple(completed))


def _tickets(raw: object) -> list[Ticket]:
    if not isinstance(raw, list):
        raise ResumeError("'tickets' must be a list")
    out: list[Ticket] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise ResumeError("each ticket must be an object")
        criteria = entry.get("acceptance_criteria", 0)
        if not isinstance(criteria, int) or isinstance(criteria, bool):
            raise ResumeError("ticket 'acceptance_criteria' must be an integer")
        state = entry.get("state", "OPEN")
        if not isinstance(state, str):
            raise ResumeError("ticket 'state' must be a string")
        labels = entry.get("labels", [])
        if not isinstance(labels, list) or not all(isinstance(x, str) for x in labels):
            raise ResumeError("ticket 'labels' must be a list of strings")
        out.append(
            Ticket(
                number=_int(entry, "number"),
                title=_str(entry, "title"),
                state=state,
                labels=tuple(labels),
                acceptance_criteria=criteria,
            )
        )
    return out


def _pull_requests(raw: object) -> list[PullRequest]:
    if not isinstance(raw, list):
        raise ResumeError("'pull_requests' must be a list")
    out: list[PullRequest] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise ResumeError("each pull request must be an object")
        ticket = entry.get("ticket")
        if ticket is not None and (not isinstance(ticket, int) or isinstance(ticket, bool)):
            raise ResumeError("pull request 'ticket' must be an integer or null")
        state = entry.get("state", "OPEN")
        if not isinstance(state, str):
            raise ResumeError("pull request 'state' must be a string")
        out.append(
            PullRequest(
                number=_int(entry, "number"),
                head_branch=_str(entry, "head_branch"),
                base_branch=_str(entry, "base_branch"),
                ticket=ticket,
                state=state,
            )
        )
    return out


def _emit(result: ResumeDecision) -> None:
    payload: dict[str, object] = {
        "action": result.action.value,
        "reason": result.reason,
        "pr": result.pr,
        "ticket": result.ticket,
    }
    if result.selection is not None:
        payload["rejections"] = [
            {"ticket": r.ticket, "reason": r.reason.value} for r in result.selection.rejections
        ]
    print(json.dumps(payload, sort_keys=True))


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(
        prog="nexus_resume",
        description="Decide where an interrupted run resumes.",
    )
    parser.add_argument("--input", required=True, help="path to checkpoint + world (JSON)")
    args = parser.parse_args(argv)

    try:
        with open(args.input) as fh:
            raw = json.load(fh)
        if not isinstance(raw, dict):
            raise ResumeError("input must be a JSON object")
        checkpoint = _checkpoint(raw.get("checkpoint", {}))
        result = resume(
            checkpoint,
            _tickets(raw.get("tickets", [])),
            _pull_requests(raw.get("pull_requests", [])),
        )
    except (OSError, json.JSONDecodeError, ResumeError, TicketError) as exc:
        print(json.dumps({"error": str(exc)}))
        return EXIT_ERROR

    _emit(result)
    return _ACTION_CODES[result.action]


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
