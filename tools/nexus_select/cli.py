"""Command-line entry point for backlog selection.

NEXUS asks this tool one question before starting work: *which ticket may I pick
up right now?* The answer is derived from issue and pull-request state rather
than remembered, for the same reason ``nexus_review`` exists: a rule the
coordinator is trusted to recall is applied inconsistently, and it fails silently.

Input is a JSON document describing the world, so the tool stays offline and
testable:

    {
      "tickets": [
        {"number": 11, "title": "...", "state": "OPEN",
         "labels": ["enhancement"], "acceptance_criteria": 11}
      ],
      "pull_requests": [
        {"number": 17, "head_branch": "nexus/11-ac7", "base_branch": "ai-dev",
         "ticket": 11, "state": "MERGED"}
      ]
    }

The real coordinator builds this document from ``gh issue list`` and
``gh pr list``; keeping the fetch outside means every selection rule here is a
pure function that cannot pass by accident.

Exit codes, following the convention ``nexus_coord`` and ``nexus_review`` use:

- ``0`` — a ticket is eligible and was selected.
- ``1`` — usage or input error.
- ``3`` — idle: nothing is eligible. Distinct from ``1`` because the loop must
  *stop and report*, not retry a broken invocation.
- ``7`` — misdirected: some open PR does not target ``ai-dev``. Selection still
  reports the chosen ticket, but the caller is told about the stray PR, because
  merging it would breach the branch policy.

``2`` is left unused deliberately: it means "lease held" in ``nexus_coord``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import NoReturn

from . import (
    INTEGRATION_BRANCH,
    PullRequest,
    Selection,
    Ticket,
    TicketError,
    misdirected_prs,
    select,
)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_IDLE = 3
EXIT_MISDIRECTED = 7


class _Parser(argparse.ArgumentParser):
    """Usage errors exit 1, keeping ``2`` unused (it means "lease held")."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise SystemExit(EXIT_ERROR)


def _emit(payload: dict[str, object]) -> None:
    print(json.dumps(payload, sort_keys=True))


def _tickets_from(raw: object) -> list[Ticket]:
    if not isinstance(raw, list):
        raise TicketError("'tickets' must be a list")
    tickets: list[Ticket] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise TicketError("each ticket must be an object")
        criteria = entry.get("acceptance_criteria", 0)
        if not isinstance(criteria, int) or isinstance(criteria, bool):
            raise TicketError("ticket 'acceptance_criteria' must be an integer")
        tickets.append(
            Ticket(
                number=_int(entry, "number"),
                title=_str(entry, "title"),
                state=_str_or_default(entry, "state", "OPEN"),
                labels=tuple(_label_list(entry)),
                acceptance_criteria=criteria,
            )
        )
    return tickets


def _str_or_default(entry: dict[str, object], key: str, default: str) -> str:
    # Absent is fine (use the default); present-but-not-a-string is malformed.
    # Coercing with str() would turn a null state into "None", which is not
    # "OPEN" and so reads as CLOSED -- a live ticket silently declared done.
    if key not in entry or entry[key] is None:
        if key in entry:
            raise TicketError(f"'{key}' must be a string, not null")
        return default
    return _str(entry, key)


def _label_list(entry: dict[str, object]) -> list[str]:
    raw = entry.get("labels", [])
    if not isinstance(raw, list):
        raise TicketError("ticket 'labels' must be a list")
    labels: list[str] = []
    for label in raw:
        if not isinstance(label, str):
            raise TicketError("every label must be a string")
        labels.append(label)
    return labels


def _pull_requests_from(raw: object) -> list[PullRequest]:
    if not isinstance(raw, list):
        raise TicketError("'pull_requests' must be a list")
    pulls: list[PullRequest] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise TicketError("each pull request must be an object")
        ticket = entry.get("ticket")
        if ticket is not None and (not isinstance(ticket, int) or isinstance(ticket, bool)):
            raise TicketError("pull request 'ticket' must be an integer or null")
        pulls.append(
            PullRequest(
                number=_int(entry, "number"),
                head_branch=_str(entry, "head_branch"),
                base_branch=_str(entry, "base_branch"),
                ticket=ticket,
                state=_str_or_default(entry, "state", "OPEN"),
            )
        )
    return pulls


def _int(entry: dict[str, object], key: str) -> int:
    value = entry.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise TicketError(f"'{key}' must be an integer")
    return value


def _str(entry: dict[str, object], key: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str):
        raise TicketError(f"'{key}' must be a string")
    return value


def _payload(selection: Selection, stray: list[PullRequest]) -> dict[str, object]:
    payload: dict[str, object] = {
        "decision": "IDLE" if selection.is_idle else "SELECTED",
        "integration_branch": INTEGRATION_BRANCH,
        "rejections": [
            {"ticket": r.ticket, "reason": r.reason.value, "detail": r.detail}
            for r in selection.rejections
        ],
        "stray_pull_requests": [{"number": pr.number, "base": pr.base_branch} for pr in stray],
    }
    if selection.chosen is not None:
        payload["ticket"] = {
            "number": selection.chosen.number,
            "title": selection.chosen.title,
        }
    return payload


def _exit_code(selection: Selection, stray: list[PullRequest]) -> int:
    # Misdirection outranks idleness: a stray PR to main is a policy breach the
    # caller must act on even when there is also nothing to select.
    if stray:
        return EXIT_MISDIRECTED
    return EXIT_IDLE if selection.is_idle else EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(prog="nexus_select", description=__doc__.splitlines()[0] if __doc__ else "")
    parser.add_argument(
        "--input",
        type=Path,
        default=None,
        help="JSON file with 'tickets' and 'pull_requests' (default: stdin)",
    )
    args = parser.parse_args(argv)

    try:
        text = args.input.read_text() if args.input is not None else sys.stdin.read()
        document = json.loads(text)
    except OSError as exc:
        _emit({"error": f"cannot read input: {exc}"})
        return EXIT_ERROR
    except json.JSONDecodeError as exc:
        _emit({"error": f"input is not valid JSON: {exc}"})
        return EXIT_ERROR

    try:
        if not isinstance(document, dict):
            raise TicketError("input must be a JSON object")
        tickets = _tickets_from(document.get("tickets", []))
        pulls = _pull_requests_from(document.get("pull_requests", []))
        selection = select(tickets, pulls)
        stray = list(misdirected_prs(pulls))
    except TicketError as exc:
        _emit({"error": str(exc)})
        return EXIT_ERROR

    _emit(_payload(selection, stray))
    return _exit_code(selection, stray)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
