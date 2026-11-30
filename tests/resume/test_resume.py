"""Recovery must resume, not restart. These tests pin the restart hazards.

The failure this guards is not a crash. It is a crash that leaves ``active_task``
set, followed by a recovery that re-selects the same ticket and does the work a
second time -- or merges the second copy over the first.
"""

from __future__ import annotations

import pytest

from nexus_resume import (
    Checkpoint,
    CompletedWork,
    ResumeAction,
    ResumeError,
    resume,
)
from nexus_select import PullRequest, Ticket


def ticket(number: int, **kwargs: object) -> Ticket:
    kwargs.setdefault("acceptance_criteria", 1)
    return Ticket(number=number, title=f"ticket {number}", **kwargs)  # type: ignore[arg-type]


def pr(number: int, **kwargs: object) -> PullRequest:
    kwargs.setdefault("base_branch", "ai-dev")
    return PullRequest(number=number, head_branch=f"b{number}", **kwargs)  # type: ignore[arg-type]


class TestNoActiveWork:
    def test_nothing_active_with_an_eligible_ticket_starts_it(self) -> None:
        result = resume(Checkpoint(), [ticket(7)], [])
        assert result.action is ResumeAction.START
        assert result.ticket == 7

    def test_nothing_active_and_nothing_eligible_is_idle(self) -> None:
        result = resume(Checkpoint(), [], [])
        assert result.action is ResumeAction.IDLE
        assert result.is_idle

    def test_idle_reason_is_explained(self) -> None:
        # Idle is a result, and a result with no reason is indistinguishable from
        # a bug that returned early.
        assert resume(Checkpoint(), [], []).reason


class TestInterruptedMidImplementation:
    def test_active_task_with_no_pr_resumes_the_task(self) -> None:
        # The whole point: without the checkpoint this looks identical to "nothing
        # happened yet" and the ticket is started a second time.
        cp = Checkpoint(active_task="NEX-115 -- implementing AC10")
        result = resume(cp, [ticket(7)], [])
        assert result.action is ResumeAction.CONTINUE_TASK
        assert result.ticket is None, "resuming must not re-select a ticket"

    def test_active_task_outranks_an_eligible_ticket(self) -> None:
        cp = Checkpoint(active_task="NEX-115")
        assert resume(cp, [ticket(1), ticket(2)], []).action is ResumeAction.CONTINUE_TASK

    def test_the_active_task_text_is_surfaced_for_the_human(self) -> None:
        cp = Checkpoint(active_task="NEX-115 -- implementing AC10")
        assert "NEX-115" in resume(cp, [], []).reason


class TestWorkInFlight:
    def test_an_open_pr_is_continued_not_restarted(self) -> None:
        result = resume(Checkpoint(), [ticket(7)], [pr(4)])
        assert result.action is ResumeAction.CONTINUE_PR
        assert result.pr == 4

    def test_an_open_pr_outranks_an_active_task(self) -> None:
        # If a PR exists, the implementation is done; the checkpoint is just behind.
        cp = Checkpoint(active_task="NEX-115")
        assert resume(cp, [ticket(7)], [pr(4)]).action is ResumeAction.CONTINUE_PR

    def test_a_closed_pr_is_not_in_flight(self) -> None:
        result = resume(Checkpoint(), [ticket(7)], [pr(4, state="MERGED")])
        assert result.action is ResumeAction.START


class TestAmbiguityEscalates:
    def test_two_open_prs_escalate(self) -> None:
        result = resume(Checkpoint(), [], [pr(4), pr(5)])
        assert result.action is ResumeAction.ESCALATE

    def test_two_open_prs_name_both_in_the_reason(self) -> None:
        reason = resume(Checkpoint(), [], [pr(4), pr(5)]).reason
        assert "#4" in reason and "#5" in reason

    def test_a_pr_recorded_complete_but_open_escalates(self) -> None:
        # GitHub says open, checkpoint says done. Resuming either way compounds it.
        cp = Checkpoint(completed=(CompletedWork(issue=11, pr=21),))
        result = resume(cp, [], [pr(21)])
        assert result.action is ResumeAction.ESCALATE

    def test_a_pr_recorded_complete_and_closed_does_not_escalate(self) -> None:
        # The normal happy path must stay reachable: a finished PR is simply gone
        # from the open list, and recovery proceeds.
        cp = Checkpoint(completed=(CompletedWork(issue=11, pr=21),))
        result = resume(cp, [ticket(7)], [pr(21, state="MERGED")])
        assert result.action is ResumeAction.START


class TestMalformedCheckpointsAreRefused:
    def test_an_empty_active_task_is_malformed(self) -> None:
        # Present-but-blank is a half-written checkpoint, not "no active task".
        with pytest.raises(ResumeError, match="present but empty"):
            Checkpoint(active_task="   ")

    def test_a_duplicated_completed_entry_is_refused(self) -> None:
        with pytest.raises(ResumeError, match="twice"):
            Checkpoint(completed=(CompletedWork(issue=5), CompletedWork(issue=5)))

    def test_a_non_positive_issue_is_refused(self) -> None:
        with pytest.raises(ResumeError, match="non-positive issue"):
            CompletedWork(issue=0)
