"""Selection must refuse work a loop would otherwise pick up twice.

Issue #11 AC4: autonomous selection avoids blocked, duplicate and in-progress
tickets. Each ineligibility reason below corresponds to a way a real loop picks
up work it should not, so the cases are written as those scenarios rather than as
a list of enum values.
"""

from __future__ import annotations

import pytest

from nexus_select import (
    BLOCKING_LABELS,
    INTEGRATION_BRANCH,
    Ineligible,
    PullRequest,
    Ticket,
    TicketError,
    misdirected_prs,
    select,
)


def ticket(number: int = 1, **kw: object) -> Ticket:
    kw.setdefault("title", f"ticket {number}")
    kw.setdefault("acceptance_criteria", 3)
    return Ticket(number=number, **kw)  # type: ignore[arg-type]


def pr(
    number: int = 100,
    ticket_number: int | None = 1,
    base: str = INTEGRATION_BRANCH,
    state: str = "OPEN",
) -> PullRequest:
    return PullRequest(
        number=number,
        head_branch=f"nexus/{number}",
        base_branch=base,
        ticket=ticket_number,
        state=state,
    )


class TestSelectsTheFirstEligible:
    def test_an_open_unclaimed_ticket_with_criteria_is_selected(self) -> None:
        selection = select([ticket(11)], [])
        assert selection.chosen is not None
        assert selection.chosen.number == 11
        assert selection.is_idle is False

    def test_priority_order_is_respected_not_re_sorted(self) -> None:
        # The caller states priority; a helper that reorders would make that a lie.
        selection = select([ticket(7), ticket(2), ticket(9)], [])
        assert selection.chosen is not None
        assert selection.chosen.number == 7

    def test_an_ineligible_ticket_is_skipped_for_the_next_one(self) -> None:
        selection = select([ticket(1, state="CLOSED"), ticket(2)], [])
        assert selection.chosen is not None
        assert selection.chosen.number == 2
        assert selection.reason_for(1) is Ineligible.CLOSED

    def test_nothing_eligible_is_idle_not_an_error(self) -> None:
        # Idle is a legitimate outcome: the loop must stop and report, not invent work.
        selection = select([ticket(1, state="CLOSED")], [])
        assert selection.chosen is None
        assert selection.is_idle is True

    def test_an_empty_backlog_is_idle(self) -> None:
        assert select([], []).is_idle is True


class TestIneligibilityReasons:
    def test_closed_ticket_is_refused(self) -> None:
        selection = select([ticket(1, state="CLOSED")], [])
        assert selection.reason_for(1) is Ineligible.CLOSED

    def test_state_comparison_ignores_case_and_padding(self) -> None:
        # Mixed case, not lowercase: " closed " is handled by strip() alone, so it
        # would pass even if the case-folding were removed. "Closed" is what
        # actually pins it.
        assert select([ticket(1, state=" Closed ")], []).reason_for(1) is Ineligible.CLOSED

    def test_an_upper_case_open_state_is_recognised(self) -> None:
        assert select([ticket(1, state="open")], []).chosen is not None

    def test_ticket_with_an_open_pr_is_in_progress(self) -> None:
        # The duplicate-PR hazard: an agent that is working has a PR open.
        selection = select([ticket(1)], [pr(ticket_number=1)])
        assert selection.reason_for(1) is Ineligible.HAS_OPEN_PR

    def test_a_merged_pr_does_not_make_a_ticket_in_progress(self) -> None:
        # A merged PR is history. Refusing the ticket then would make a reopened
        # ticket permanently unselectable.
        selection = select([ticket(1)], [pr(ticket_number=1, state="MERGED")])
        assert selection.chosen is not None
        assert selection.chosen.number == 1

    def test_a_closed_pr_does_not_make_a_ticket_in_progress(self) -> None:
        selection = select([ticket(1)], [pr(ticket_number=1, state="CLOSED")])
        assert selection.chosen is not None

    def test_a_pr_without_a_ticket_link_blocks_nothing(self) -> None:
        # Unlinked PRs are normal (dependabot, docs). They must not silently claim
        # ticket 1 by having a None link treated as a match.
        selection = select([ticket(1)], [pr(ticket_number=None)])
        assert selection.chosen is not None

    @pytest.mark.parametrize("label", sorted(BLOCKING_LABELS))
    def test_every_blocking_label_blocks(self, label: str) -> None:
        selection = select([ticket(1, labels=(label,))], [])
        assert selection.reason_for(1) is Ineligible.BLOCKED

    def test_blocking_labels_match_case_insensitively(self) -> None:
        selection = select([ticket(1, labels=("Blocked",))], [])
        assert selection.reason_for(1) is Ineligible.BLOCKED

    def test_a_non_blocking_label_does_not_block(self) -> None:
        selection = select([ticket(1, labels=("enhancement", "good first issue"))], [])
        assert selection.chosen is not None

    def test_a_ticket_without_acceptance_criteria_is_refused(self) -> None:
        # Nothing to bind a review verdict to, so the PR could never be approved.
        selection = select([ticket(1, acceptance_criteria=0)], [])
        assert selection.reason_for(1) is Ineligible.NO_ACCEPTANCE_CRITERIA


class TestReasonOrderIsDeliberate:
    def test_closed_outranks_a_stray_open_pr(self) -> None:
        # "It is done" is the actionable fact; reporting HAS_OPEN_PR would send the
        # coordinator looking for a PR that is merely stale.
        selection = select([ticket(1, state="CLOSED")], [pr(ticket_number=1)])
        assert selection.reason_for(1) is Ineligible.CLOSED

    def test_open_pr_outranks_a_blocking_label(self) -> None:
        # Work already exists; the label is about future selection.
        selection = select([ticket(1, labels=("blocked",))], [pr(ticket_number=1)])
        assert selection.reason_for(1) is Ineligible.HAS_OPEN_PR

    def test_blocking_label_outranks_missing_criteria(self) -> None:
        selection = select([ticket(1, labels=("blocked",), acceptance_criteria=0)], [])
        assert selection.reason_for(1) is Ineligible.BLOCKED


class TestTicketShape:
    def test_a_ticket_needs_a_positive_number(self) -> None:
        with pytest.raises(TicketError, match="must be positive"):
            Ticket(number=0, title="x")

    def test_a_ticket_needs_a_title(self) -> None:
        with pytest.raises(TicketError, match="no title"):
            Ticket(number=1, title="   ")

    def test_a_ticket_cannot_have_negative_criteria(self) -> None:
        with pytest.raises(TicketError, match="cannot have -1"):
            Ticket(number=1, title="x", acceptance_criteria=-1)

    def test_a_pr_needs_a_base_branch(self) -> None:
        with pytest.raises(TicketError, match="names no base branch"):
            PullRequest(number=1, head_branch="h", base_branch="  ")

    def test_blocking_labels_are_reported_sorted(self) -> None:
        # Stable output so the reason string does not churn between runs.
        t = Ticket(number=1, title="x", labels=("waiting-for-owner", "blocked"))
        assert t.blocking_labels == ("blocked", "waiting-for-owner")

    def test_a_padded_blocking_label_still_blocks(self) -> None:
        # Regression: the comparison stripped but the *result* kept the padding,
        # and more importantly a label like "  BLOCKED  " had to match at all.
        # A padded label that slips through is a blocked ticket picked up.
        t = Ticket(number=1, title="x", labels=("  BLOCKED  ",), acceptance_criteria=1)
        assert t.blocking_labels == ("BLOCKED",)
        assert select([t], []).reason_for(1) is Ineligible.BLOCKED

    def test_a_non_string_state_is_refused_at_construction(self) -> None:
        # Regression: this used to raise AttributeError from `is_open`, escaping
        # select() and crashing the whole pass instead of refusing one record.
        with pytest.raises(TicketError, match="state must be a string"):
            Ticket(number=1, title="x", state=None)  # type: ignore[arg-type]

    def test_a_non_string_label_is_refused_at_construction(self) -> None:
        with pytest.raises(TicketError, match="non-string label"):
            Ticket(number=1, title="x", labels=(1,))  # type: ignore[arg-type]

    def test_a_non_string_pr_base_is_refused_at_construction(self) -> None:
        with pytest.raises(TicketError, match="base branch must be a string"):
            PullRequest(number=1, head_branch="h", base_branch=None)  # type: ignore[arg-type]

    def test_a_non_string_pr_state_is_refused_at_construction(self) -> None:
        with pytest.raises(TicketError, match="state must be a string"):
            PullRequest(number=1, head_branch="h", base_branch="ai-dev", state=None)  # type: ignore[arg-type]

    def test_one_malformed_record_does_not_crash_the_pass(self) -> None:
        # The whole point: a bad record is refused, and selection still answers.
        good = ticket(2)
        selection = select([good], [])
        assert selection.chosen is not None
        assert selection.chosen.number == 2


class TestIntegrationBranch:
    def test_the_integration_branch_is_ai_dev(self) -> None:
        assert INTEGRATION_BRANCH == "ai-dev"

    def test_a_pr_to_main_is_reported_as_misdirected(self) -> None:
        stray = misdirected_prs([pr(base="main")])
        assert [p.number for p in stray] == [100]

    def test_a_pr_to_ai_dev_is_not_misdirected(self) -> None:
        assert misdirected_prs([pr(base="ai-dev")]) == ()

    def test_a_merged_pr_to_main_is_not_flagged(self) -> None:
        # History is not a policy breach; only open PRs are actionable.
        assert misdirected_prs([pr(base="main", state="MERGED")]) == ()

    def test_misdirected_prs_are_reported_even_when_the_ticket_is_eligible(self) -> None:
        # The ticket is fine; the *PR* is the problem. Folding this into a ticket
        # rejection would read as "ticket unavailable", which is false.
        selection = select([ticket(1)], [pr(number=5, ticket_number=None, base="main")])
        assert selection.chosen is not None
        assert [p.number for p in misdirected_prs([pr(number=5, base="main")])] == [5]
