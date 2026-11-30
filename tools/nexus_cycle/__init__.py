"""What should the loop do next, given everything it can observe?

Issue #11 AC10 requires end-to-end proof that autonomous development *continues*
and that it correctly reports idle or completion. Each mechanism is already
proven alone:

* ``nexus_select`` refuses a ticket that is closed, claimed, blocked or
  uncheckable;
* ``nexus_review`` refuses a merge without a current, acceptable, evidenced
  verdict and bounds remediation;
* ``nexus_merge`` refuses to record a merge that landed in the wrong place.

What none of them answer is the composition question: *given a backlog, some
open PRs and a review ledger, what is the single next action?* Without an answer,
"continue the loop" is a prompt instruction, and the failure it produces is not a
crash. It is a loop that invents work when it should idle, or idles when a
remediable PR is waiting, or starts a second implementation of a ticket that
already has a PR.

So this module is a pure decision over an observed world. It resolves nothing
itself: the caller reads GitHub and the ledger, and this decides.

The ordering is the whole design, and each step answers a question that makes the
next one meaningful:

1. **A PR that must be escalated.** Remediation is exhausted and still not
   approved, *or* the PR targets the wrong branch. This outranks everything:
   continuing past an exhausted PR is the unbounded loop the limit exists to
   prevent, and an open PR aimed at the release branch is a standing invitation to
   merge there. Picking up new work while an unreviewable PR sits open hides the
   problem behind progress.
2. **A PR waiting on review or remediation.** Work already in flight comes before
   new work. Starting a new ticket while an approved PR sits unmerged is how a
   loop accumulates half-delivered work and loses track of what landed.
3. **The next eligible ticket.** Only when nothing is in flight.
4. **Idle.** Nothing to escalate, nothing in flight, nothing eligible. This is a
   *result*, not a failure: a loop that cannot say "done" cannot be trusted to say
   "next", because it will manufacture a reason to continue.

Idle is deliberately the last resort and is never inferred from an empty
candidate list alone -- an empty list with a rejected PR open is escalation, not
idle. That distinction is the difference between a loop that stops correctly and
one that stops for the wrong reason.

The misdirected-PR check is not theoretical. The first live run of this planner
answered "REVIEW PR #10" for an open PR whose base was ``main``; following that
advice would have merged autonomous work into the release branch, the one thing
the branch policy forbids outright. A PR that needs review *and* targets the wrong
branch is not a review task -- retargeting it is a decision, so it escalates.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from nexus_ci import CiState
from nexus_review import Decision, Review, evaluate, remediation_state
from nexus_select import PullRequest, Selection, Ticket, select


#: What the loop should do next. Exactly one of these is true at a time.
class Action(StrEnum):
    #: A PR has exhausted remediation and cannot be approved. Needs a human.
    ESCALATE = "ESCALATE"
    #: An open PR's head has an acceptable, current, evidenced verdict. Merge it.
    MERGE = "MERGE"
    #: An open PR has no acceptable current verdict. Review it, or remediate it.
    REVIEW = "REVIEW"
    #: An open PR's verdict is acceptable but its build is red or unobserved. This is
    #: not REVIEW: a review already exists and is fine, and re-reviewing cannot make
    #: a build pass. Fix the build, which moves the head and requires a fresh review.
    CI_NOT_GREEN = "CI_NOT_GREEN"
    #: Nothing in flight; this ticket is eligible. Start it.
    START = "START"
    #: Nothing to escalate, nothing in flight, nothing eligible.
    IDLE = "IDLE"


class CycleError(ValueError):
    """The observed world is malformed; it must not be interpreted leniently."""


@dataclass(frozen=True)
class World:
    """Everything one cycle may consult, all of it observed, none of it inferred.

    ``reviewed_heads`` maps a PR number to the commit currently at its head. The
    ledger is passed separately so a verdict for an old head is visibly stale
    rather than silently current.
    """

    tickets: list[Ticket]
    open_prs: list[PullRequest]
    ledger: list[Review] = field(default_factory=list)
    heads: dict[int, str] = field(default_factory=dict)
    #: Observed CI per open PR. Required for every open PR, exactly like ``heads``:
    #: a PR whose build was not observed cannot be judged mergeable, and defaulting
    #: it to "not green" would plan REVIEW forever on a red build -- re-reviewing a
    #: build is not how a build is fixed.
    ci: dict[int, CiState] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for pr in self.open_prs:
            if not pr.is_open:
                # The field is the observed *open* list. A closed PR in it means the
                # observation is stale, and every decision below would rest on it --
                # "MERGE a merged PR" is the shape of that failure. Refuse it.
                raise CycleError(
                    f"PR #{pr.number} is listed as open but its state is {pr.state!r}; "
                    "the world was read stale"
                )
            if pr.number not in self.heads:
                raise CycleError(
                    f"open PR #{pr.number} has no observed head; a PR whose head is "
                    "unknown cannot be judged current or stale"
                )
            if pr.number not in self.ci:
                raise CycleError(
                    f"open PR #{pr.number} has no observed CI; a PR whose build is "
                    "unknown cannot be judged mergeable"
                )
        for number, head in self.heads.items():
            if not isinstance(head, str) or not head.strip():
                raise CycleError(f"PR #{number} head must be a non-empty string")
        numbers = [pr.number for pr in self.open_prs]
        if len(numbers) != len(set(numbers)):
            raise CycleError("the same PR appears twice in the open list")

    def review_for(self, pr: int) -> Review | None:
        """The most recent review of ``pr``, or ``None``.

        Most recent, not "the acceptable one": picking an older acceptable verdict
        over a newer rejection would let a PR merge on a superseded opinion.
        """
        matching = [r for r in self.ledger if r.pr == pr]
        return matching[-1] if matching else None


@dataclass(frozen=True)
class Plan:
    """The single next action, why, and enough detail to act on it."""

    action: Action
    reason: str
    pr: int | None = None
    ticket: int | None = None
    selection: Selection | None = None
    remediation_cycles: int = 0

    @property
    def is_idle(self) -> bool:
        return self.action is Action.IDLE


def _plan_for_pr(world: World, pr: PullRequest) -> Plan:
    """Decide about one open PR. Always returns an action; never defers.

    Every open PR is one of three things -- exhausted, approved, or awaiting
    review -- so there is no fourth "nothing to say" case. That is what makes the
    PR-first ordering total: while any PR is open, the loop has work, and a ticket
    can never be started alongside an open PR for it.
    """
    head = world.heads[pr.number]
    review = world.review_for(pr.number)
    decision, why = evaluate(review, head, ci=world.ci[pr.number])
    state = remediation_state(world.ledger, pr.number)

    if pr.is_open and not pr.targets_integration_branch:
        # A PR aimed at the release branch is never "just needs review": acting on
        # it means merging there. Retargeting is a decision, so it escalates.
        return Plan(
            action=Action.ESCALATE,
            reason=(
                f"PR #{pr.number} targets {pr.base_branch!r}, not the integration branch; "
                "merging it would put autonomous work on the release branch"
            ),
            pr=pr.number,
            remediation_cycles=state.cycles,
        )
    if state.exhausted and decision is not Decision.APPROVED:
        # Outranks everything: the loop must not keep grinding a PR that has used
        # its remediation budget. Continuing is the unbounded loop the limit exists
        # to stop.
        return Plan(
            action=Action.ESCALATE,
            reason=(
                f"PR #{pr.number} has used {state.cycles} of {state.cycles + state.remaining} "
                f"remediation cycles and is still not approved: {why}"
            ),
            pr=pr.number,
            remediation_cycles=state.cycles,
        )
    if decision is Decision.APPROVED:
        return Plan(
            action=Action.MERGE,
            reason=f"PR #{pr.number} is approved at its current head: {why}",
            pr=pr.number,
            remediation_cycles=state.cycles,
        )
    if decision is Decision.CI_NOT_GREEN:
        # Distinct from REVIEW on purpose. The verdict is fine; the build is not.
        # Sending this back for another review would loop forever, because a review
        # does not change a build -- the failure mode of the gate this replaced.
        return Plan(
            action=Action.CI_NOT_GREEN,
            reason=f"PR #{pr.number} has an acceptable review but cannot merge: {why}",
            pr=pr.number,
            remediation_cycles=state.cycles,
        )
    return Plan(
        action=Action.REVIEW,
        reason=f"PR #{pr.number} is open and not mergeable yet: {why}",
        pr=pr.number,
        remediation_cycles=state.cycles,
    )


def plan(world: World) -> Plan:
    """The single next action. Deterministic: same world, same answer.

    PR order is the caller's, and preserved rather than re-sorted: which PR to
    handle first is a judgement the coordinator owns. Escalations are collected
    before anything else so a blocked PR cannot be buried under new work.
    """
    plans = [_plan_for_pr(world, pr) for pr in world.open_prs]

    for action in (Action.ESCALATE, Action.MERGE, Action.CI_NOT_GREEN, Action.REVIEW):
        chosen = next((p for p in plans if p.action is action), None)
        if chosen is not None:
            return chosen

    selection = select(world.tickets, world.open_prs)
    if selection.chosen is not None:
        return Plan(
            action=Action.START,
            reason=f"ticket #{selection.chosen.number} is eligible and nothing is in flight",
            ticket=selection.chosen.number,
            selection=selection,
        )

    return Plan(
        action=Action.IDLE,
        reason=_idle_reason(selection),
        selection=selection,
    )


def _idle_reason(selection: Selection) -> str:
    """Say *why* there is nothing to do, so idle is auditable rather than assumed.

    "Nothing eligible" is only trustworthy if it can be explained. An idle with no
    reason is indistinguishable from a selection bug.
    """
    if not selection.rejections:
        return "the backlog is empty; nothing to select and nothing in flight"
    return (
        f"no eligible ticket among {len(selection.rejections)} candidates, "
        "and nothing in flight; the backlog is exhausted or every remaining "
        "ticket is blocked"
    )
