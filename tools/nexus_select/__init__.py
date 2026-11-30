"""Which backlog ticket may NEXUS pick up next, derived from issue/PR state.

Issue #11 AC4 requires that autonomous selection avoid blocked, duplicate and
in-progress tickets, and that it open PRs against ``ai-dev``. The standing
directive says all of that, and says it in prose. Prose is what failed for AC5,
AC6 and AC7 on this same issue, each time in the same way: a rule the coordinator
is trusted to remember is a rule that is applied inconsistently, and the failure
is silent.

So eligibility is a pure function of observable state:

    select(candidates, open_prs)  ->  (chosen | None, rejected reasons)

There are exactly four ways a ticket becomes ineligible, and each one exists
because of a specific, observed way a loop picks up work it should not:

``CLOSED``
    The ticket is already done. Cheap to check, and the most common duplicate-work
    failure is simply not re-reading the issue state after a merge.

``HAS_OPEN_PR``
    A PR already exists for it. Starting a second implementation is the
    duplicate-PR hazard: the directive forbids it, and nothing enforced it. This
    is also how "in progress" is detected in practice -- an agent that is working
    has a branch and a PR, and a ticket with an open PR is held by someone.

``BLOCKED``
    A blocking label is present. A blocked ticket is not a candidate however
    attractive it looks; picking it up produces work that cannot be merged.

``NO_ACCEPTANCE_CRITERIA``
    The ticket has no checkable definition of done. A vague ticket cannot be
    verified, so a review of the resulting PR has nothing to bind a verdict to
    (see ``nexus_review``). Refusing it at selection time is cheaper than
    discovering it at review time, and it is the honest answer rather than
    inventing criteria on the reviewer's behalf.

The base-branch requirement is checked too: a candidate PR must target the
autonomous integration branch. That is a property of the *PR*, not the ticket, so
it is reported separately from ticket eligibility.

This module is a pure decision over plain data -- no git, no network, no GitHub
client. Fetching the issues and PRs is the caller's job, which keeps every case
here cheap to test and impossible to pass by accident.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

#: The only branch autonomous work may integrate into. ``main`` is owner-controlled.
INTEGRATION_BRANCH = "ai-dev"

#: Labels that make a ticket ineligible. Matched case-insensitively.
BLOCKING_LABELS = frozenset(
    {
        "blocked",
        "on-hold",
        "needs-owner-decision",
        "waiting-for-owner",
    }
)


class Ineligible(StrEnum):
    """Why a ticket cannot be selected. One reason, the first that applies."""

    CLOSED = "CLOSED"
    HAS_OPEN_PR = "HAS_OPEN_PR"
    BLOCKED = "BLOCKED"
    NO_ACCEPTANCE_CRITERIA = "NO_ACCEPTANCE_CRITERIA"
    #: The checkpoint records this ticket as completed. Distinct from CLOSED
    #: because the issue is still open -- the PR merged without closing it -- and
    #: the actionable fact is "this shipped", not "this is closed".
    ALREADY_COMPLETED = "ALREADY_COMPLETED"


class TicketError(ValueError):
    """A ticket record is malformed; it must not be interpreted leniently."""


@dataclass(frozen=True)
class Ticket:
    """The subset of a GitHub issue that decides eligibility.

    ``acceptance_criteria`` is a count, not the text: whether a ticket is
    checkable is a yes/no question, and carrying the prose here would tempt a
    caller into pattern-matching it.
    """

    number: int
    title: str
    state: str = "OPEN"
    labels: tuple[str, ...] = ()
    acceptance_criteria: int = 0

    def __post_init__(self) -> None:
        if self.number <= 0:
            raise TicketError(f"ticket number must be positive, got {self.number}")
        if not self.title.strip():
            raise TicketError(f"ticket #{self.number} has no title")
        if not isinstance(self.state, str):
            # Validated here, not at property access. A non-string state used to
            # raise AttributeError from `is_open`, which escaped `select()`
            # entirely and crashed the whole selection pass instead of refusing
            # one malformed record.
            raise TicketError(
                f"ticket #{self.number} state must be a string, got {type(self.state).__name__}"
            )
        if self.acceptance_criteria < 0:
            raise TicketError(
                f"ticket #{self.number} cannot have {self.acceptance_criteria} acceptance criteria"
            )
        if not all(isinstance(label, str) for label in self.labels):
            raise TicketError(f"ticket #{self.number} has a non-string label")

    @property
    def is_open(self) -> bool:
        return self.state.strip().upper() == "OPEN"

    @property
    def blocking_labels(self) -> tuple[str, ...]:
        # Stripped before comparing, so "  BLOCKED  " blocks. A padded label
        # that slips through is a ticket picked up despite being blocked.
        # Sorted so the reported reason is stable across label ordering.
        return tuple(
            sorted(
                label.strip() for label in self.labels if label.strip().lower() in BLOCKING_LABELS
            )
        )


@dataclass(frozen=True)
class PullRequest:
    """The subset of a pull request that decides whether a ticket is in flight."""

    number: int
    head_branch: str
    base_branch: str
    ticket: int | None = None
    state: str = "OPEN"

    def __post_init__(self) -> None:
        if self.number <= 0:
            raise TicketError(f"pull request number must be positive, got {self.number}")
        if not isinstance(self.base_branch, str):
            raise TicketError(
                f"PR #{self.number} base branch must be a string, got "
                f"{type(self.base_branch).__name__}"
            )
        if not self.base_branch.strip():
            raise TicketError(f"PR #{self.number} names no base branch")
        if not isinstance(self.state, str):
            raise TicketError(
                f"PR #{self.number} state must be a string, got {type(self.state).__name__}"
            )

    @property
    def is_open(self) -> bool:
        return self.state.strip().upper() == "OPEN"

    @property
    def targets_integration_branch(self) -> bool:
        return self.base_branch == INTEGRATION_BRANCH


@dataclass(frozen=True)
class Rejection:
    """A ticket that was considered and refused, with the reason."""

    ticket: int
    reason: Ineligible
    detail: str


@dataclass(frozen=True)
class Selection:
    """The outcome of one selection pass.

    ``chosen`` is ``None`` when nothing is eligible -- that is a legitimate
    result and the loop must stop rather than invent work.
    """

    chosen: Ticket | None
    rejections: tuple[Rejection, ...] = field(default_factory=tuple)

    @property
    def is_idle(self) -> bool:
        return self.chosen is None

    def reason_for(self, number: int) -> Ineligible | None:
        for rejection in self.rejections:
            if rejection.ticket == number:
                return rejection.reason
        return None


def _ineligibility(
    ticket: Ticket,
    open_ticket_numbers: frozenset[int],
    done: frozenset[int] = frozenset(),
) -> Rejection | None:
    """Return the first reason this ticket cannot be selected, or None.

    Order is deliberate and stable: a closed ticket that also has a stray open PR
    should report CLOSED, because "it is done" is the actionable fact. For the
    same reason a ticket the checkpoint records as completed reports
    ALREADY_COMPLETED before HAS_OPEN_PR.
    """
    if not ticket.is_open:
        return Rejection(ticket.number, Ineligible.CLOSED, f"state is {ticket.state}")
    if ticket.number in done:
        return Rejection(
            ticket.number,
            Ineligible.ALREADY_COMPLETED,
            "the checkpoint records this ticket as completed; its PR merged but the "
            "issue was left open",
        )
    if ticket.number in open_ticket_numbers:
        return Rejection(
            ticket.number,
            Ineligible.HAS_OPEN_PR,
            "an open pull request already implements it",
        )
    blocking = ticket.blocking_labels
    if blocking:
        return Rejection(
            ticket.number,
            Ineligible.BLOCKED,
            f"carries blocking label(s): {', '.join(blocking)}",
        )
    if ticket.acceptance_criteria == 0:
        return Rejection(
            ticket.number,
            Ineligible.NO_ACCEPTANCE_CRITERIA,
            "no acceptance criteria, so nothing can be verified",
        )
    return None


def select(
    candidates: list[Ticket],
    open_prs: list[PullRequest],
    done: frozenset[int] = frozenset(),
) -> Selection:
    """Choose the first eligible ticket, in the order given.

    Order is the caller's priority order; this function never re-sorts. A
    selection helper that reorders silently would make the coordinator's stated
    priority a lie, and priority is the one judgement the loop is trusted to make.

    ``done`` is the set of ticket numbers already recorded as completed. A merged
    PR does not always close its issue -- issue #27 is the worked example: the PR
    merged and the issue stayed open -- so without this a recovery re-selects work
    that has already shipped. It defaults to empty so a caller that has no
    checkpoint is not silently given a different policy.
    """
    linked = frozenset(pr.ticket for pr in open_prs if pr.is_open and pr.ticket is not None)
    rejections: list[Rejection] = []
    for ticket in candidates:
        rejection = _ineligibility(ticket, linked, done)
        if rejection is None:
            return Selection(chosen=ticket, rejections=tuple(rejections))
        rejections.append(rejection)
    return Selection(chosen=None, rejections=tuple(rejections))


def misdirected_prs(open_prs: list[PullRequest]) -> tuple[PullRequest, ...]:
    """Open PRs that do not target the integration branch.

    AC4 also requires that autonomous work opens PRs against ``ai-dev``. A PR
    aimed at ``main`` is not a ticket-eligibility problem -- the ticket may be
    perfectly eligible -- so it is surfaced on its own rather than folded into a
    rejection the coordinator would read as "this ticket is unavailable".
    """
    return tuple(pr for pr in open_prs if pr.is_open and not pr.targets_integration_branch)
