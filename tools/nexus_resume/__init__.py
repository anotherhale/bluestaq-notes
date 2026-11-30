"""Where an interrupted run resumes, decided from the checkpoint *and* GitHub.

``nexus_cycle`` answers "what is the next action?" from observed GitHub state
alone. It never reads the checkpoint. That is correct for a clean run and unsafe
for a recovered one: if a run died mid-implementation, ``active_task`` is set, no
PR exists yet, and the cycle answers ``START`` -- for the same ticket, or another.
The work is then done twice, and the second copy may be merged over the first.

This module closes that gap. It reconciles the checkpoint against GitHub and says
where to pick up. GitHub wins every disagreement: a checkpoint is a claim about
the past, GitHub is the present.

The decision, in order:

1. **ESCALATE** -- the checkpoint and GitHub cannot both be right. Two open PRs
   (which one am I resuming?), or the checkpoint records a PR as merged while
   GitHub shows it open. A human resolves it; guessing is how a stale checkpoint
   becomes a duplicated merge.
2. **CONTINUE_PR** -- an open PR exists. Resume its lifecycle; never start a new
   ticket beside it. This is the same rule as ``nexus_cycle`` and it matters more
   here, because recovery is precisely when the temptation to "start fresh" is
   strongest.
3. **CONTINUE_TASK** -- no PR, but the checkpoint names active work. The previous
   run was interrupted mid-implementation. Resume it; do not re-select.
4. **START** -- nothing active anywhere. Begin the next eligible ticket.
5. **IDLE** -- nothing active, nothing eligible.

Step 3 is the one that is invisible without the checkpoint. Steps 1 and 2 are
cheap to state and expensive to omit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from nexus_select import PullRequest, Selection, Ticket, select


class ResumeAction(StrEnum):
    #: The checkpoint contradicts GitHub, or the state is ambiguous. A human decides.
    ESCALATE = "ESCALATE"
    #: An open PR exists. Resume its lifecycle.
    CONTINUE_PR = "CONTINUE_PR"
    #: The checkpoint names active work and no PR exists. Resume implementing it.
    CONTINUE_TASK = "CONTINUE_TASK"
    #: Nothing active; this ticket is eligible.
    START = "START"
    #: Nothing active, nothing eligible.
    IDLE = "IDLE"


class ResumeError(ValueError):
    """The checkpoint or the world is malformed; it must not be read leniently."""


@dataclass(frozen=True)
class CompletedWork:
    """One entry from the checkpoint's completed list.

    Only the two fields that can *contradict* GitHub are carried: the PR number
    and the issue. The prose is not needed to decide anything, and parsing it
    would invite guesses.

    ``pr`` is ``None`` for a prose entry. The real ``CHECKPOINT.json`` mixes both
    shapes: early runs recorded completions as free text ("Merged PR #13 into
    ai-dev after three THEMIS remediation cycles"), later runs as
    ``{"issue": 11, "pr": 21}``. Refusing the prose entries made the tool unable
    to read the actual checkpoint, which is worse than not reading them at all.
    A prose entry cannot contradict GitHub -- it carries no number to compare --
    so it contributes nothing to the conflict check. That is a limitation worth
    stating, not a licence to pattern-match the prose for a number.
    """

    issue: int
    pr: int | None = None

    def __post_init__(self) -> None:
        if self.issue <= 0:
            raise ResumeError(f"completed work has a non-positive issue: {self.issue}")
        if self.pr is not None and self.pr <= 0:
            raise ResumeError(f"completed work has a non-positive PR: {self.pr}")


@dataclass(frozen=True)
class Checkpoint:
    """The resumable half of ``CHECKPOINT.json``.

    ``active_task`` is free prose in the real file ("NEX-110 -- issue #11 AC7: ..."),
    so it is kept as an opaque non-empty string. Extracting a ticket number from it
    would be a guess dressed as a fact; what matters is only *whether* work was
    active, and the prose is enough to say so and to show the human.
    """

    active_task: str | None = None
    completed: tuple[CompletedWork, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        # An empty string is not "no active task": it is a field that was set and
        # then blanked, which is the shape of a half-written checkpoint. Treat it
        # as malformed rather than as idle.
        if self.active_task is not None and (
            not isinstance(self.active_task, str) or not self.active_task.strip()
        ):
            raise ResumeError("active_task is present but empty; the checkpoint is malformed")
        seen: set[int] = set()
        for work in self.completed:
            key = work.pr if work.pr is not None else -work.issue
            if key in seen:
                raise ResumeError(f"completed work recorded twice: issue {work.issue}")
            seen.add(key)

    @property
    def has_active_task(self) -> bool:
        return self.active_task is not None


@dataclass(frozen=True)
class ResumeDecision:
    action: ResumeAction
    reason: str
    ticket: int | None = None
    pr: int | None = None
    selection: Selection | None = None

    @property
    def is_idle(self) -> bool:
        return self.action is ResumeAction.IDLE


def _open_prs(world_prs: list[PullRequest]) -> list[PullRequest]:
    return [pr for pr in world_prs if pr.is_open]


def _completed_work(checkpoint: Checkpoint) -> frozenset[int]:
    """Ticket numbers the checkpoint already records as done.

    Needed because a merged PR does not always close its issue: at issue #27 the
    PR merged and the issue stayed open, so GitHub still offers it as an eligible
    ticket. Without this, a recovery whose checkpoint is one transition behind --
    the normal case, since the checkpoint is written *after* the merge -- starts
    the ticket again and produces a duplicate implementation of merged work.
    """
    return frozenset(work.issue for work in checkpoint.completed)


def resume(
    checkpoint: Checkpoint,
    tickets: list[Ticket],
    open_prs: list[PullRequest],
) -> ResumeDecision:
    """Decide where an interrupted run resumes. Pure; resolves nothing itself."""
    open_ = _open_prs(open_prs)

    if len(open_) > 1:
        numbers = ", ".join(f"#{pr.number}" for pr in open_)
        return ResumeDecision(
            action=ResumeAction.ESCALATE,
            reason=(
                f"{len(open_)} PRs are open ({numbers}); recovery cannot tell which one "
                "the interrupted run was driving"
            ),
        )

    if open_:
        pr = open_[0]
        completed_prs = {work.pr for work in checkpoint.completed if work.pr is not None}
        if pr.number in completed_prs:
            # The checkpoint says this PR merged; GitHub says it is open. One of
            # them is wrong and resuming either way compounds it.
            return ResumeDecision(
                action=ResumeAction.ESCALATE,
                reason=(
                    f"the checkpoint records PR #{pr.number} as completed, but it is open; "
                    "GitHub and the checkpoint disagree"
                ),
                pr=pr.number,
            )
        return ResumeDecision(
            action=ResumeAction.CONTINUE_PR,
            reason=f"PR #{pr.number} is open; resume its lifecycle rather than starting new work",
            pr=pr.number,
        )

    if checkpoint.has_active_task:
        return ResumeDecision(
            action=ResumeAction.CONTINUE_TASK,
            reason=(
                "the checkpoint names active work and no PR exists yet; the previous run "
                f"was interrupted mid-implementation: {checkpoint.active_task}"
            ),
        )

    selection = select(tickets, open_prs, done=_completed_work(checkpoint))
    if selection.chosen is None:
        return ResumeDecision(
            action=ResumeAction.IDLE,
            reason="nothing active and no ticket is eligible",
            selection=selection,
        )
    return ResumeDecision(
        action=ResumeAction.START,
        reason=f"nothing active; ticket #{selection.chosen.number} is eligible",
        ticket=selection.chosen.number,
        selection=selection,
    )
