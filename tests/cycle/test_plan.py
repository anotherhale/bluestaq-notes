"""The loop must know what to do next, and must be able to say "done".

The failure this guards is not a crash. It is a loop that invents work when it
should idle, or idles while a remediable PR waits, or starts a second
implementation of a ticket that already has a PR. Each case below is one of those
scenarios, not a list of enum members.
"""

from __future__ import annotations

import pytest

from nexus_ci import CiState
from nexus_cycle import Action, CycleError, World, plan
from nexus_review import Check, Finding, Requirement, Review, Verdict
from nexus_select import PullRequest, Ticket

A = "a" * 40
B = "b" * 40
GREEN = CiState.GREEN


def review(
    pr: int,
    sha: str = A,
    verdict: Verdict = Verdict.APPROVE,
    findings: tuple[Finding, ...] = (),
    validation: tuple[Check, ...] = (Check("pytest", 0),),
    requirements: tuple[Requirement, ...] = (Requirement("does the thing", True),),
) -> Review:
    return Review(
        sha=sha,
        verdict=verdict,
        reviewer="THEMIS",
        pr=pr,
        findings=findings,
        validation=validation,
        requirements=requirements,
    )


def ticket(number: int, **kw: object) -> Ticket:
    kw.setdefault("acceptance_criteria", 2)
    return Ticket(number=number, title=f"ticket {number}", **kw)  # type: ignore[arg-type]


def pr(number: int, **kw: object) -> PullRequest:
    kw.setdefault("base_branch", "ai-dev")
    kw.setdefault("ticket", number)
    return PullRequest(number=number, head_branch=f"nexus/{number}", **kw)  # type: ignore[arg-type]


class TestIdle:
    def test_an_empty_backlog_is_idle(self) -> None:
        result = plan(World(tickets=[], open_prs=[]))
        assert result.action is Action.IDLE
        assert result.is_idle is True

    def test_idle_explains_itself(self) -> None:
        # An idle with no reason is indistinguishable from a selection bug.
        assert "empty" in plan(World(tickets=[], open_prs=[])).reason

    def test_a_backlog_of_only_blocked_tickets_is_idle_with_a_reason(self) -> None:
        blocked = ticket(1, labels=("blocked",))
        result = plan(World(tickets=[blocked], open_prs=[]))
        assert result.action is Action.IDLE
        assert "blocked" in result.reason or "exhausted" in result.reason

    def test_idle_is_stable_across_repeated_calls(self) -> None:
        # The loop will call this again. A decision that changes with no change in
        # the world is a decision that will eventually manufacture work.
        world = World(tickets=[], open_prs=[])
        first = plan(world).action
        assert all(plan(world).action is first for _ in range(5))

    def test_idle_names_no_pr_or_ticket(self) -> None:
        result = plan(World(tickets=[], open_prs=[]))
        assert result.pr is None
        assert result.ticket is None


class TestStart:
    def test_an_eligible_ticket_is_started(self) -> None:
        result = plan(World(tickets=[ticket(7)], open_prs=[]))
        assert result.action is Action.START
        assert result.ticket == 7

    def test_the_first_eligible_ticket_wins_in_caller_order(self) -> None:
        # Priority is the coordinator's judgement; the planner must not re-sort.
        result = plan(World(tickets=[ticket(9), ticket(3)], open_prs=[]))
        assert result.ticket == 9

    def test_a_closed_ticket_does_not_start(self) -> None:
        result = plan(World(tickets=[ticket(1, state="CLOSED")], open_prs=[]))
        assert result.action is Action.IDLE

    def test_a_ticket_with_an_open_pr_does_not_start(self) -> None:
        result = plan(
            World(tickets=[ticket(1)], open_prs=[pr(1)], heads={1: A}, ci={1: GREEN}),
        )
        assert result.action is not Action.START


class TestMerge:
    def test_an_approved_pr_at_its_head_is_merged(self) -> None:
        world = World(tickets=[], open_prs=[pr(4)], ledger=[review(4)], heads={4: A}, ci={4: GREEN})
        result = plan(world)
        assert result.action is Action.MERGE
        assert result.pr == 4

    def test_a_stale_verdict_is_not_merged(self) -> None:
        # The head moved after review; the verdict is void.
        world = World(
            tickets=[], open_prs=[pr(4)], ledger=[review(4, sha=A)], heads={4: B}, ci={4: GREEN}
        )
        assert plan(world).action is Action.REVIEW

    def test_a_rejection_is_not_merged(self) -> None:
        world = World(
            tickets=[],
            open_prs=[pr(4)],
            ledger=[review(4, verdict=Verdict.REJECT, findings=(Finding("HIGH", "bad"),))],
            heads={4: A},
            ci={4: GREEN},
        )
        assert plan(world).action is Action.REVIEW

    def test_a_merge_outranks_starting_new_work(self) -> None:
        # Half-delivered work comes before new work; otherwise the loop accumulates
        # unmerged PRs and loses track of what landed.
        world = World(
            tickets=[ticket(7)], open_prs=[pr(4)], ledger=[review(4)], heads={4: A}, ci={4: GREEN}
        )
        assert plan(world).action is Action.MERGE


class TestReview:
    def test_an_unreviewed_pr_needs_review(self) -> None:
        world = World(tickets=[], open_prs=[pr(4)], heads={4: A}, ci={4: GREEN})
        assert plan(world).action is Action.REVIEW

    def test_review_outranks_starting_new_work(self) -> None:
        world = World(tickets=[ticket(7)], open_prs=[pr(4)], heads={4: A}, ci={4: GREEN})
        assert plan(world).action is Action.REVIEW


class TestEscalate:
    def test_a_pr_targeting_the_release_branch_escalates(self) -> None:
        # The first live run answered "REVIEW" for a PR based on main; acting on
        # that merges into the release branch.
        world = World(
            tickets=[ticket(7)],
            open_prs=[pr(4, base_branch="main")],
            ledger=[review(4)],
            heads={4: A},
            ci={4: GREEN},
        )
        result = plan(world)
        assert result.action is Action.ESCALATE
        assert result.pr == 4

    def test_a_misdirected_pr_escalates_even_with_an_approval(self) -> None:
        # An approved PR aimed at the release branch is still not mergeable by the
        # loop; approval does not grant permission to merge into main.
        world = World(
            tickets=[],
            open_prs=[pr(4, base_branch="main")],
            ledger=[review(4)],
            heads={4: A},
            ci={4: GREEN},
        )
        assert plan(world).action is Action.ESCALATE

    def test_an_exhausted_pr_escalates(self) -> None:
        # Three rejections each followed by a re-review is the cap.
        ledger = []
        for sha in ("1" * 40, "2" * 40, "3" * 40, "4" * 40):
            ledger.append(
                review(4, sha=sha, verdict=Verdict.REJECT, findings=(Finding("HIGH", "x"),))
            )
        world = World(
            tickets=[], open_prs=[pr(4)], ledger=ledger, heads={4: "4" * 40}, ci={4: GREEN}
        )
        result = plan(world)
        assert result.action is Action.ESCALATE
        assert result.remediation_cycles >= 3

    def test_escalation_outranks_merging_another_pr(self) -> None:
        # A blocked PR must not be buried under progress on a different one.
        ledger = [
            review(4, sha=s, verdict=Verdict.REJECT, findings=(Finding("HIGH", "x"),))
            for s in ("1" * 40, "2" * 40, "3" * 40, "4" * 40)
        ]
        world = World(
            tickets=[],
            open_prs=[pr(5), pr(4)],
            ledger=[*ledger, review(5)],
            heads={5: A, 4: "4" * 40},
            ci={5: GREEN, 4: GREEN},
        )
        assert plan(world).action is Action.ESCALATE

    def test_escalation_outranks_starting_new_work(self) -> None:
        ledger = [
            review(4, sha=s, verdict=Verdict.REJECT, findings=(Finding("HIGH", "x"),))
            for s in ("1" * 40, "2" * 40, "3" * 40, "4" * 40)
        ]
        world = World(
            tickets=[ticket(7)], open_prs=[pr(4)], ledger=ledger, heads={4: "4" * 40}, ci={4: GREEN}
        )
        assert plan(world).action is Action.ESCALATE

    def test_an_approved_pr_is_never_escalated_even_with_a_long_history(self) -> None:
        # The cap bounds thrashing, not delivery. A PR that finally passes merges.
        ledger = [
            review(4, sha=s, verdict=Verdict.REJECT, findings=(Finding("HIGH", "x"),))
            for s in ("1" * 40, "2" * 40, "3" * 40)
        ]
        ledger.append(review(4, sha="9" * 40))
        world = World(
            tickets=[], open_prs=[pr(4)], ledger=ledger, heads={4: "9" * 40}, ci={4: GREEN}
        )
        assert plan(world).action is Action.MERGE


class TestTheMostRecentReviewWins:
    def test_a_later_rejection_supersedes_an_earlier_approval(self) -> None:
        # Merging on a superseded approval is how a rejected change lands.
        ledger = [
            review(4, sha=A),
            review(4, sha=B, verdict=Verdict.REJECT, findings=(Finding("HIGH", "regression"),)),
        ]
        world = World(tickets=[], open_prs=[pr(4)], ledger=ledger, heads={4: B}, ci={4: GREEN})
        assert plan(world).action is Action.REVIEW


class TestCiIsItsOwnAxis:
    """#27: an honest approval at a red build must not be planned for merge.

    The planner is where the loop decides what to do next. If it folds CI into the
    review verdict it will plan MERGE on a red build, which is exactly how ``4a655f2``
    landed. Each test below is one shape of that failure.
    """

    def test_a_red_build_is_not_merged(self) -> None:
        world = World(
            tickets=[],
            open_prs=[pr(4)],
            ledger=[review(4)],
            heads={4: A},
            ci={4: CiState.RED},
        )
        assert plan(world).action is not Action.MERGE

    def test_an_unobserved_build_is_not_merged(self) -> None:
        world = World(
            tickets=[],
            open_prs=[pr(4)],
            ledger=[review(4)],
            heads={4: A},
            ci={4: CiState.UNKNOWN},
        )
        assert plan(world).action is not Action.MERGE

    def test_a_red_build_is_not_sent_back_for_review(self) -> None:
        # The distinct action matters: a review already exists and is fine, and
        # re-reviewing cannot make a build pass. Planning REVIEW here loops forever.
        world = World(
            tickets=[],
            open_prs=[pr(4)],
            ledger=[review(4)],
            heads={4: A},
            ci={4: CiState.RED},
        )
        assert plan(world).action is Action.CI_NOT_GREEN

    def test_the_reason_names_the_build_not_the_review(self) -> None:
        world = World(
            tickets=[],
            open_prs=[pr(4)],
            ledger=[review(4)],
            heads={4: A},
            ci={4: CiState.RED},
        )
        reason = plan(world).reason.lower()
        assert "ci" in reason or "build" in reason

    def test_green_ci_lets_an_approval_merge(self) -> None:
        world = World(
            tickets=[],
            open_prs=[pr(4)],
            ledger=[review(4)],
            heads={4: A},
            ci={4: GREEN},
        )
        assert plan(world).action is Action.MERGE

    def test_a_red_build_does_not_exhaust_remediation(self) -> None:
        # A red build is not a review finding: it must not consume the remediation
        # budget, or fixing CI would burn the cycles the loop needs for real review.
        # One rejection followed by an approval is one completed cycle; a red build
        # on top of that must still read as CI_NOT_GREEN, not as another cycle.
        from nexus_review import remediation_state

        ledger = [
            review(4, sha=A, verdict=Verdict.REJECT, findings=(Finding("HIGH", "x"),)),
            review(4, sha=B),
        ]
        before = remediation_state(ledger, 4)
        assert before.cycles == 1
        world = World(
            tickets=[],
            open_prs=[pr(4)],
            ledger=ledger,
            heads={4: B},
            ci={4: CiState.RED},
        )
        assert plan(world).action is Action.CI_NOT_GREEN
        assert remediation_state(ledger, 4) == before


class TestShape:
    def test_an_open_pr_without_an_observed_head_is_refused(self) -> None:
        # A PR whose head is unknown cannot be judged current or stale, so it must
        # not be silently treated as either.
        with pytest.raises(CycleError, match="no observed head"):
            World(tickets=[], open_prs=[pr(4)], heads={})

    def test_an_open_pr_without_an_observed_build_is_refused(self) -> None:
        # Defaulting this to "not green" would plan CI_NOT_GREEN forever on a PR
        # nobody observed, and defaulting it to green is the false pass of #27.
        with pytest.raises(CycleError, match="no observed CI"):
            World(tickets=[], open_prs=[pr(4)], heads={4: A}, ci={})

    def test_a_blank_head_is_refused(self) -> None:
        with pytest.raises(CycleError, match="non-empty"):
            World(tickets=[], open_prs=[], heads={4: "  "}, ci={4: GREEN})

    def test_a_duplicated_pr_is_refused(self) -> None:
        with pytest.raises(CycleError, match="twice"):
            World(tickets=[], open_prs=[pr(4), pr(4)], heads={4: A}, ci={4: GREEN})

    def test_a_non_open_pr_in_the_open_list_is_refused(self) -> None:
        # A closed PR in the open list means the read is stale, and "MERGE a merged
        # PR" is the shape of the failure that follows.
        with pytest.raises(CycleError, match="read stale"):
            World(tickets=[], open_prs=[pr(4, state="CLOSED")], heads={4: A}, ci={4: GREEN})
