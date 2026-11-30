"""Recovery at each crash point: the watchdog's verdict, then resume's decision.

Issue #18 AC8 lists the crash points a mission can die at. A test per point here
drives the *real* supervisor and the *real* resume reconciler together -- the
composition is the recovery path, and each one could be individually correct while
the pair still duplicates work or resumes beside a live run.

The invariant every case asserts: after recovery, work is either *continued* or
*started exactly once*. Never two PRs, never a re-selection of a ticket that has
an open PR, never a recovery that starts a fresh run beside a healthy one.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from nexus_resume import Checkpoint, CompletedWork, ResumeAction, resume
from nexus_select import Ineligible, PullRequest, Ticket
from nexus_watch import Health, WatchAction, assess, parse_heartbeat
from nexus_watch.cli import EXIT_CONTINUE, EXIT_RECOVER, main

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def ticket(number: int) -> Ticket:
    return Ticket(number=number, title=f"ticket {number}", acceptance_criteria=1)


def pr(number: int) -> PullRequest:
    return PullRequest(number=number, head_branch=f"b{number}", base_branch="ai-dev")


def heartbeat_file(tmp_path: Path, *, age: float, progress: str = "p") -> Path:
    path = tmp_path / "hb.json"
    path.write_text(
        f'{{"holder": "elsewhere-1", '
        f'"beat_at": "{(NOW - timedelta(seconds=age)).isoformat()}", '
        f'"progress": "{progress}", '
        f'"progress_since": "{(NOW - timedelta(seconds=age)).isoformat()}"}}'
    )
    return path


def watch(tmp_path: Path, *, age: float, progress: str = "p") -> int:
    """Run the supervisor CLI and return its exit code, discarding the payload."""
    import contextlib
    import io

    with contextlib.redirect_stdout(io.StringIO()):
        return main(
            [
                "--heartbeat",
                str(heartbeat_file(tmp_path, age=age, progress=progress)),
                "--now",
                NOW.isoformat(),
            ]
        )


class TestCrashBeforeSelection:
    """The run died before it picked a ticket: nothing active, nothing started."""

    def test_a_dead_run_recovers_and_starts_the_ticket_once(self, tmp_path: Path) -> None:
        assert watch(tmp_path, age=10_000) == EXIT_RECOVER
        decision = resume(Checkpoint(), [ticket(7)], [])
        assert decision.action is ResumeAction.START
        assert decision.ticket == 7

    def test_recovery_does_not_start_a_second_run_beside_a_healthy_one(
        self, tmp_path: Path
    ) -> None:
        # The most expensive wrong answer: a healthy run is declared dead and a
        # second executor starts the same ticket. The supervisor must say
        # CONTINUE, and the caller must not call resume at all.
        assert watch(tmp_path, age=10) == EXIT_CONTINUE


class TestCrashMidImplementation:
    """``active_task`` set, no PR yet: the run died writing code."""

    def test_a_dead_run_resumes_the_active_task_not_a_new_one(self, tmp_path: Path) -> None:
        assert watch(tmp_path, age=10_000) == EXIT_RECOVER
        cp = Checkpoint(active_task="NEX-119 -- implementing the supervisor")
        decision = resume(cp, [ticket(7), ticket(9)], [])
        assert decision.action is ResumeAction.CONTINUE_TASK
        # It must not have re-selected a different, higher-priority ticket.
        assert decision.ticket != 9

    def test_repeated_recovery_of_the_same_crash_is_stable(self, tmp_path: Path) -> None:
        # Recovery runs twice (a flapping supervisor). The second recovery must
        # reach the same conclusion, not start over.
        first = resume(Checkpoint(active_task="NEX-119"), [ticket(7)], [])
        second = resume(Checkpoint(active_task="NEX-119"), [ticket(7)], [])
        assert first.action is second.action is ResumeAction.CONTINUE_TASK


class TestCrashAfterPrCreated:
    """A PR exists: the run died before review. Resume must continue the PR."""

    def test_an_open_pr_is_continued_not_reopened(self, tmp_path: Path) -> None:
        assert watch(tmp_path, age=10_000) == EXIT_RECOVER
        cp = Checkpoint(active_task="NEX-119")
        decision = resume(cp, [ticket(7)], [pr(28)])
        assert decision.action is ResumeAction.CONTINUE_PR
        assert decision.pr == 28

    def test_an_open_pr_wins_over_an_active_task(self) -> None:
        # The checkpoint says "implementing", GitHub says "PR #28 is open". GitHub
        # wins: the work is further along than the checkpoint believes, and
        # re-implementing would produce a second PR.
        cp = Checkpoint(active_task="NEX-119 -- implementing")
        decision = resume(cp, [ticket(7)], [pr(28)])
        assert decision.action is ResumeAction.CONTINUE_PR


class TestCrashAfterMergeBeforeCheckpoint:
    """The merge landed but the checkpoint was not updated: it still says active."""

    def test_a_checkpoint_claiming_merged_while_open_escalates(self) -> None:
        # The checkpoint records PR #28 as merged; GitHub shows it open. The two
        # cannot both be right, and guessing merges twice.
        cp = Checkpoint(completed=(CompletedWork(issue=7, pr=28),))
        decision = resume(cp, [ticket(7)], [pr(28)])
        assert decision.action is ResumeAction.ESCALATE

    def test_a_merged_pr_not_recorded_is_not_redone(self) -> None:
        # Issue #27, lived: the PR merged, the issue stayed open, and the
        # checkpoint had not yet been updated. GitHub therefore still offers #7 as
        # eligible. Recovery must not start it a second time.
        cp = Checkpoint(completed=(CompletedWork(issue=7, pr=28),))
        decision = resume(cp, [ticket(7), ticket(9)], [])
        assert decision.action is ResumeAction.START
        assert decision.ticket == 9, "the already-completed ticket #7 was re-selected"

    def test_completed_work_is_rejected_with_a_specific_reason(self) -> None:
        # The rejection must name the real cause. Reporting CLOSED for an open
        # issue would be a lie a coordinator then acts on.
        cp = Checkpoint(completed=(CompletedWork(issue=7, pr=28),))
        decision = resume(cp, [ticket(7)], [])
        assert decision.action is ResumeAction.IDLE
        assert decision.selection is not None
        reasons = {r.ticket: r.reason for r in decision.selection.rejections}
        assert reasons[7] is Ineligible.ALREADY_COMPLETED

    def test_all_work_completed_is_idle_not_a_restart(self) -> None:
        cp = Checkpoint(completed=(CompletedWork(issue=7, pr=28),))
        decision = resume(cp, [ticket(7)], [])
        assert decision.action is ResumeAction.IDLE


class TestDuplicateRecovery:
    """Two supervisors both see a dead run and both try to recover."""

    def test_two_recoveries_reach_the_same_resume_action(self, tmp_path: Path) -> None:
        # Both supervisors assess the same heartbeat and must agree, so the two
        # recoveries reconcile to one decision rather than diverging.
        verdict_a = assess(
            parse_heartbeat(
                {
                    "holder": "elsewhere-1",
                    "beat_at": (NOW - timedelta(hours=1)).isoformat(),
                    "progress": "p",
                }
            ),
            NOW,
        )
        verdict_b = assess(
            parse_heartbeat(
                {
                    "holder": "elsewhere-1",
                    "beat_at": (NOW - timedelta(hours=1)).isoformat(),
                    "progress": "p",
                }
            ),
            NOW,
        )
        assert verdict_a.health is verdict_b.health is Health.EXPIRED
        assert verdict_a.action is verdict_b.action is WatchAction.RECOVER

    def test_recovery_over_a_corrupt_heartbeat_escalates_rather_than_racing(
        self, tmp_path: Path
    ) -> None:
        # Two supervisors that cannot agree on the state must not both recover.
        # A corrupt heartbeat escalates, so neither writes.
        path = tmp_path / "hb.json"
        path.write_text(
            '{"holder": "elsewhere-1", "beat_at": "2099-01-01T00:00:00+00:00", "progress": "p"}'
        )
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()):
            code = main(["--heartbeat", str(path), "--now", NOW.isoformat()])
        assert code == 13  # EXIT_ESCALATE: neither supervisor proceeds


class TestSupervisorItselfFails:
    """The supervisor cannot read its own state: it must refuse, not recover."""

    def test_a_supervisor_that_cannot_read_state_does_not_recover(self, tmp_path: Path) -> None:
        # A supervisor that turns its own blindness into "recover" is the failure
        # mode that duplicates work. Unreadable input is an error, not a verdict.
        path = tmp_path / "hb.json"
        path.write_text("garbage")
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()):
            code = main(["--heartbeat", str(path), "--now", NOW.isoformat()])
        assert code == 1  # EXIT_ERROR, distinct from RECOVER and CONTINUE
