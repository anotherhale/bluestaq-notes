"""Tests for SHA-bound review verdicts (issue #11 AC5).

The property under test is narrow and absolute: a verdict authorises integration
only at the commit it names. Every case here is an attempt to integrate at a
different commit, or with a verdict that does not permit it, and each must be
refused.

These are pure decision tests -- no git, no network, no mocks. The only injected
dependency is the subprocess runner behind the CLI, which is a real boundary
rather than a mocked-away implementation detail.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from nexus_ci import CiObservation, CiState
from nexus_review import (
    MAX_REMEDIATION_CYCLES,
    Check,
    Decision,
    Finding,
    Requirement,
    Review,
    ReviewError,
    ReviewLedger,
    Verdict,
    cli,
    evaluate,
    remediation_state,
)

SHA_A = "a" * 40
SHA_B = "b" * 40
SHA_C = "c" * 40

#: The CI premise for tests about the *review* axis. ``evaluate`` defaults to
#: UNKNOWN and blocks, so a test that asserts approval must say the build was
#: green -- the same way it says the verdict was APPROVE. CI has its own tests
#: below; these hold it fixed so they keep testing one thing.
GREEN = CiState.GREEN


def _review(sha: str = SHA_A, verdict: Verdict = Verdict.APPROVE, **kw: object) -> Review:
    # A REJECT must carry a finding (enforced by Review.__post_init__); supply one
    # unless the case is specifically about findings.
    if verdict is Verdict.REJECT and "findings" not in kw:
        kw["findings"] = (Finding(severity="HIGH", title="blocks integration"),)
    # AC7 requires validation evidence to integrate, so the default review carries
    # a passing check. Cases about the evidence itself pass their own.
    if "validation" not in kw:
        kw["validation"] = (Check(command="pytest", exit_code=0),)
    return Review(sha=sha, verdict=verdict, reviewer="themis", **kw)  # type: ignore[arg-type]


class TestBinding:
    def test_approval_at_the_same_sha_is_approved(self) -> None:
        decision, reason = evaluate(_review(SHA_A), SHA_A, ci=GREEN)
        assert decision is Decision.APPROVED
        assert SHA_A[:12] in reason

    def test_approval_does_not_transfer_to_a_new_head(self) -> None:
        decision, reason = evaluate(_review(SHA_A), SHA_B, ci=GREEN)
        assert decision is Decision.STALE
        assert SHA_A[:12] in reason and SHA_B[:12] in reason

    def test_approve_with_notes_is_acceptable(self) -> None:
        decision, _ = evaluate(_review(SHA_A, Verdict.APPROVE_WITH_NOTES), SHA_A, ci=GREEN)
        assert decision is Decision.APPROVED

    def test_reject_blocks_even_at_the_reviewed_sha(self) -> None:
        review = _review(SHA_A, Verdict.REJECT, findings=(Finding("HIGH", "leaks a count"),))
        decision, reason = evaluate(review, SHA_A, ci=GREEN)
        assert decision is Decision.BLOCKED
        assert "REJECT" in reason

    def test_a_reject_with_only_minor_findings_still_blocks(self) -> None:
        # Separate from the case above on purpose: there the HIGH finding alone
        # would block, so it does not prove the *verdict* is consulted. Here every
        # finding is non-blocking and the only thing left that can refuse the
        # merge is REJECT not being an acceptable verdict.
        review = _review(SHA_A, Verdict.REJECT, findings=(Finding("LOW", "naming"),))
        decision, reason = evaluate(review, SHA_A, ci=GREEN)
        assert decision is Decision.BLOCKED
        assert "REJECT" in reason

    def test_commits_sharing_a_twelve_character_prefix_are_not_the_same(self) -> None:
        # The reason abbreviated shas are refused: two different commits can share
        # a prefix, and any prefix comparison would treat the second as reviewed.
        reviewed = "abcdef123456" + "0" * 28
        head = "abcdef123456" + "f" * 28
        decision, _ = evaluate(_review(reviewed), head, ci=GREEN)
        assert decision is Decision.STALE

    def test_no_review_blocks(self) -> None:
        decision, reason = evaluate(None, SHA_A, ci=GREEN)
        assert decision is Decision.BLOCKED
        assert "no review" in reason

    def test_an_earlier_commit_is_not_the_same_review(self) -> None:
        # The ancestor case is the one a stale approval tries to smuggle through:
        # SHA_A was reviewed, the branch moved on to SHA_B which *contains* it.
        # Ancestry must not be consulted -- equality is the only test.
        decision, _ = evaluate(_review(SHA_A), SHA_B, ci=GREEN)
        assert decision is Decision.STALE

    @pytest.mark.parametrize("severity", ["CRITICAL", "HIGH"])
    def test_accepting_verdict_with_a_blocking_finding_does_not_integrate(
        self, severity: str
    ) -> None:
        # A reviewer may write APPROVE_WITH_NOTES and still record a HIGH finding.
        # The verdict word alone must not be enough.
        review = _review(
            SHA_A, Verdict.APPROVE_WITH_NOTES, findings=(Finding(severity, "unresolved"),)
        )
        decision, reason = evaluate(review, SHA_A, ci=GREEN)
        assert decision is Decision.BLOCKED
        assert severity in reason

    @pytest.mark.parametrize("severity", ["MEDIUM", "LOW"])
    def test_accepting_verdict_with_a_non_blocking_finding_integrates(self, severity: str) -> None:
        review = _review(SHA_A, Verdict.APPROVE_WITH_NOTES, findings=(Finding(severity, "note"),))
        decision, _ = evaluate(review, SHA_A, ci=GREEN)
        assert decision is Decision.APPROVED


class TestRecordIntegrity:
    def test_abbreviated_sha_is_refused(self) -> None:
        # A 7-char sha compares as a prefix; two different commits can share one.
        with pytest.raises(ReviewError, match="full 40-character"):
            _review(SHA_A[:7])

    def test_reject_without_a_finding_is_refused(self) -> None:
        # Bypass the helper: this case is precisely about a bare REJECT.
        with pytest.raises(ReviewError, match="at least one finding"):
            Review(sha=SHA_A, verdict=Verdict.REJECT, reviewer="themis")

    def test_unknown_severity_is_refused(self) -> None:
        with pytest.raises(ReviewError, match="unknown severity"):
            Finding("SEVERE", "x")

    def test_anonymous_review_is_refused(self) -> None:
        with pytest.raises(ReviewError, match="name its reviewer"):
            Review(sha=SHA_A, verdict=Verdict.APPROVE, reviewer="  ")

    def test_roundtrip_preserves_every_field(self) -> None:
        review = _review(
            SHA_A,
            Verdict.APPROVE_WITH_NOTES,
            pr=13,
            requirements=(Requirement(text="AC5", satisfied=True),),
            validation=(Check(command="pytest", exit_code=0), Check("ruff", exit_code=2)),
            findings=(Finding("LOW", "tidy", location="a.py:1"),),
            notes=("follow up",),
        )
        assert Review.from_dict(review.to_dict()) == review


class TestCiIsItsOwnAxis:
    """CI is independent of every other check ``evaluate`` makes (issue #27).

    The failure these guard against: at ``4a655f2`` the review was honest and
    every check below passed, while the backend job was red. A verdict can be
    truthful on every axis ``evaluate`` inspected and still describe a broken
    build, so CI has to be observed rather than inferred from the review.
    """

    def test_an_honest_approval_at_a_red_build_is_refused(self) -> None:
        # The 4a655f2 scenario in miniature: APPROVE, same SHA, passing local
        # checks, criteria met -- and CI red. This is the case the old gate
        # approved.
        decision, reason = evaluate(_review(SHA_A), SHA_A, ci=CiState.RED)
        assert decision is Decision.CI_NOT_GREEN
        assert "RED" in reason

    def test_unobserved_ci_is_refused(self) -> None:
        # The default. A caller that never asked GitHub has not observed green.
        decision, reason = evaluate(_review(SHA_A), SHA_A, ci=CiState.UNKNOWN)
        assert decision is Decision.CI_NOT_GREEN
        assert "UNKNOWN" in reason

    def test_the_default_is_unobserved_and_blocks(self) -> None:
        # Not passing ``ci`` at all must not be a way to integrate. This is the
        # omission hole: a caller that forgets to observe cannot pass by silence.
        decision, _ = evaluate(_review(SHA_A), SHA_A)
        assert decision is Decision.CI_NOT_GREEN

    def test_green_ci_is_what_permits_approval(self) -> None:
        decision, _ = evaluate(_review(SHA_A), SHA_A, ci=GREEN)
        assert decision is Decision.APPROVED

    def test_ci_is_distinct_from_blocked(self) -> None:
        # Different remedy: blocked needs a review, this needs a green build.
        # Collapsing them would send a coordinator to look for a review that
        # already exists and is fine.
        assert Decision.CI_NOT_GREEN is not Decision.BLOCKED
        assert Decision.CI_NOT_GREEN.value != Decision.BLOCKED.value

    def test_an_unreviewed_head_is_reported_as_unreviewed_not_as_ci(self) -> None:
        # Ordering: with no review *and* red CI, the missing review is the more
        # actionable fact, so it is reported first.
        decision, _ = evaluate(None, SHA_A, ci=CiState.RED)
        assert decision is Decision.BLOCKED

    def test_a_stale_review_is_reported_as_stale_not_as_ci(self) -> None:
        decision, _ = evaluate(_review(SHA_A), SHA_B, ci=CiState.RED)
        assert decision is Decision.STALE

    def test_failing_local_checks_are_reported_before_ci(self) -> None:
        # Both are problems; the local failure is the one the reviewer can act on
        # without another GitHub round trip, so it is named first.
        review = _review(SHA_A, validation=(Check(command="pytest", exit_code=1),))
        decision, reason = evaluate(review, SHA_A, ci=CiState.RED)
        assert decision is Decision.BLOCKED
        assert "pytest" in reason


class TestValidationEvidenceIsRequired:
    """AC7: a verdict with no checks behind it cannot authorise integration.

    The property is that the *evidence* is load-bearing, not that the reviewer is
    trusted. Each case below removes or corrupts one piece of evidence while
    leaving the verdict acceptable, and every one must be refused.
    """

    def test_a_verdict_with_no_evidence_is_blocked(self) -> None:
        decision, reason = evaluate(_review(validation=()), SHA_A, ci=GREEN)
        assert decision is Decision.BLOCKED
        assert "no validation evidence" in reason

    def test_a_failing_check_blocks_even_though_the_verdict_approves(self) -> None:
        review = _review(validation=(Check("pytest", exit_code=1),))
        decision, reason = evaluate(review, SHA_A, ci=GREEN)
        assert decision is Decision.BLOCKED
        assert "pytest" in reason and "exit 1" in reason

    def test_a_check_that_never_ran_blocks(self) -> None:
        # The dangerous case: evidence-shaped, but nothing happened. It must not
        # be able to pass by looking like a check.
        review = _review(validation=(Check("pytest", exit_code=1, ran=False),))
        decision, reason = evaluate(review, SHA_A, ci=GREEN)
        assert decision is Decision.BLOCKED
        assert "not run" in reason

    def test_an_unmet_requirement_blocks(self) -> None:
        review = _review(requirements=(Requirement(text="AC7", satisfied=False),))
        decision, reason = evaluate(review, SHA_A, ci=GREEN)
        assert decision is Decision.BLOCKED
        assert "AC7" in reason

    def test_one_failing_check_among_passing_ones_blocks(self) -> None:
        # Passing checks must not outvote a failing one. Averaging evidence is
        # how a real failure gets buried under green neighbours.
        review = _review(
            validation=(
                Check("ruff"),
                Check("mypy"),
                Check("pytest", exit_code=1),
            )
        )
        decision, _ = evaluate(review, SHA_A, ci=GREEN)
        assert decision is Decision.BLOCKED

    def test_evidence_and_requirements_together_authorise(self) -> None:
        # The positive control: with real evidence and met criteria, the merge is
        # allowed. Without this, "block everything" would pass the suite above.
        review = _review(
            requirements=(Requirement(text="AC7", satisfied=True),),
            validation=(Check("pytest"), Check("ruff")),
        )
        decision, _ = evaluate(review, SHA_A, ci=GREEN)
        assert decision is Decision.APPROVED

    def test_staleness_is_reported_before_missing_evidence(self) -> None:
        # Ordering matters for the operator: a stale verdict must be re-reviewed,
        # not merely topped up with checks. Telling them "no evidence" would send
        # them to fix the wrong thing.
        decision, reason = evaluate(_review(SHA_A, validation=()), SHA_B, ci=GREEN)
        assert decision is Decision.STALE
        assert "head is now" in reason


class TestCheckShape:
    def test_a_check_needs_a_command(self) -> None:
        with pytest.raises(ReviewError, match="needs the command"):
            Check(command="   ")

    def test_an_unrun_check_cannot_claim_success(self) -> None:
        with pytest.raises(ReviewError, match="not run but with exit_code 0"):
            Check(command="pytest", exit_code=0, ran=False)

    def test_an_unrun_check_may_record_a_failure(self) -> None:
        # Not running a check is not itself a shape error -- it is an outcome the
        # evaluator must be able to see and refuse. Forbidding the record would
        # push callers to just omit the check, which hides it.
        check = Check(command="pytest", exit_code=1, ran=False)
        assert check.passed is False

    def test_a_requirement_needs_text(self) -> None:
        with pytest.raises(ReviewError, match="needs its text"):
            Requirement(text=" ")

    def test_a_requirement_defaults_to_unmet(self) -> None:
        # The default is the safety property, not a convenience: a criterion the
        # reviewer forgot to mark is unmet, so the merge is refused. Defaulting to
        # satisfied would grant integration to whatever nobody remembered to check.
        assert Requirement("AC7").satisfied is False


class TestLegacyRecords:
    """The ledger predates this shape; old records must not silently pass.

    A record written when ``validation`` was a string must not be read as
    satisfying AC7. The safe direction for a format change is to *lose* the
    approval, not to inherit it.
    """

    def test_a_legacy_string_validation_is_read_as_not_run(self) -> None:
        raw = _review().to_dict()
        raw["validation"] = "pytest, ruff, mypy -- all green"
        loaded = Review.from_dict(raw)
        assert loaded.validation == (
            Check(command="pytest, ruff, mypy -- all green", exit_code=1, ran=False),
        )
        decision, _ = evaluate(loaded, SHA_A, ci=GREEN)
        assert decision is Decision.BLOCKED

    def test_a_legacy_string_requirement_is_read_as_unmet(self) -> None:
        raw = _review().to_dict()
        raw["requirements"] = "AC7"
        loaded = Review.from_dict(raw)
        assert loaded.requirements == (Requirement(text="AC7", satisfied=False),)
        decision, _ = evaluate(loaded, SHA_A, ci=GREEN)
        assert decision is Decision.BLOCKED

    def test_an_empty_legacy_string_is_no_evidence(self) -> None:
        raw = _review().to_dict()
        raw["validation"] = ""
        loaded = Review.from_dict(raw)
        assert loaded.validation == ()
        decision, _ = evaluate(loaded, SHA_A, ci=GREEN)
        assert decision is Decision.BLOCKED


class TestLedger:
    def test_missing_ledger_reads_as_empty(self, tmp_path: Path) -> None:
        assert ReviewLedger(tmp_path / "none.json").load() == []

    def test_append_then_read(self, tmp_path: Path) -> None:
        ledger = ReviewLedger(tmp_path / "reviews.json")
        ledger.append(_review(SHA_A, pr=13))
        assert [r.sha for r in ledger.load()] == [SHA_A]

    def test_latest_for_pr_returns_the_newest_recorded(self, tmp_path: Path) -> None:
        ledger = ReviewLedger(tmp_path / "reviews.json")
        ledger.append(_review(SHA_A, pr=13))
        ledger.append(_review(SHA_B, Verdict.REJECT, pr=13, findings=(Finding("HIGH", "x"),)))
        latest = ledger.latest_for(13)
        assert latest is not None and latest.sha == SHA_B

    def test_a_later_rejection_supersedes_an_earlier_approval(self, tmp_path: Path) -> None:
        # This is the whole reason order matters: an approval must not survive a
        # subsequent rejection of the same PR.
        ledger = ReviewLedger(tmp_path / "reviews.json")
        ledger.append(_review(SHA_A, pr=13))
        ledger.append(_review(SHA_A, Verdict.REJECT, pr=13, findings=(Finding("HIGH", "x"),)))
        decision, _ = evaluate(ledger.latest_for(13), SHA_A, ci=GREEN)
        assert decision is Decision.BLOCKED

    def test_latest_for_unknown_pr_is_none(self, tmp_path: Path) -> None:
        ledger = ReviewLedger(tmp_path / "reviews.json")
        ledger.append(_review(SHA_A, pr=13))
        assert ledger.latest_for(99) is None

    def test_non_array_ledger_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "reviews.json"
        path.write_text(json.dumps({"reviews": []}))
        with pytest.raises(ReviewError, match="JSON array"):
            ReviewLedger(path).load()


class _FakeRun:
    """A stand-in for ``subprocess.run`` at the CLI's process boundary.

    The CLI shells out twice: ``git ls-remote`` for the head and ``gh pr view``
    for the CI rollup. The fake answers each by argv rather than returning one
    blob for every call, so a test can hold one axis fixed while varying the
    other -- otherwise a test of the CI gate would silently depend on the ref
    parsing, and vice versa.

    Records the argv it was asked to run, so a test can assert the CLI asks the
    *server* for the head rather than trusting a local ref.
    """

    #: A single successful CheckRun -- the default premise for tests about the
    #: review axis. CI has its own tests; those that care pass ``ci_stdout``.
    GREEN_ROLLUP = json.dumps(
        {"statusCheckRollup": [{"status": "COMPLETED", "conclusion": "SUCCESS"}]}
    )

    def __init__(
        self,
        stdout: str = "",
        returncode: int = 0,
        stderr: str = "",
        *,
        ci_stdout: str | None = None,
        ci_returncode: int = 0,
    ) -> None:
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = stderr
        self.ci_stdout = self.GREEN_ROLLUP if ci_stdout is None else ci_stdout
        self.ci_returncode = ci_returncode
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        self.calls.append(argv)
        if argv and argv[0] == "gh":
            return subprocess.CompletedProcess(argv, self.ci_returncode, self.ci_stdout, "")
        return subprocess.CompletedProcess(argv, self.returncode, self.stdout, self.stderr)


class TestCli:
    def _ledger_with(self, tmp_path: Path, sha: str = SHA_A) -> Path:
        path = tmp_path / "reviews.json"
        ReviewLedger(path).append(_review(sha, pr=13))
        return path

    def test_check_returns_0_when_head_matches(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _FakeRun(stdout=f"{SHA_A}\trefs/heads/topic\n")
        monkeypatch.setattr(cli.subprocess, "run", fake)
        code = cli.main(
            [
                "--ledger",
                str(self._ledger_with(tmp_path)),
                "check",
                "--branch",
                "topic",
                "--pr",
                "13",
            ]
        )
        assert code == cli.EXIT_OK
        # The head must come from ls-remote, not a local ref.
        assert fake.calls[0][:3] == ["git", "ls-remote", "--heads"]

    def test_check_returns_4_when_head_moved(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _FakeRun(stdout=f"{SHA_B}\trefs/heads/topic\n")
        monkeypatch.setattr(cli.subprocess, "run", fake)
        code = cli.main(
            [
                "--ledger",
                str(self._ledger_with(tmp_path)),
                "check",
                "--branch",
                "topic",
                "--pr",
                "13",
            ]
        )
        assert code == cli.EXIT_STALE

    def test_check_returns_5_when_never_reviewed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _FakeRun(stdout=f"{SHA_A}\trefs/heads/topic\n")
        monkeypatch.setattr(cli.subprocess, "run", fake)
        code = cli.main(
            [
                "--ledger",
                str(tmp_path / "empty.json"),
                "check",
                "--branch",
                "topic",
                "--pr",
                "13",
            ]
        )
        assert code == cli.EXIT_BLOCKED

    def test_check_returns_1_when_ls_remote_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _FakeRun(returncode=128, stderr="fatal: not a git repository")
        monkeypatch.setattr(cli.subprocess, "run", fake)
        code = cli.main(
            [
                "--ledger",
                str(self._ledger_with(tmp_path)),
                "check",
                "--branch",
                "topic",
                "--pr",
                "13",
            ]
        )
        assert code == cli.EXIT_ERROR

    def test_record_then_check_round_trips(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        path = tmp_path / "reviews.json"
        assert (
            cli.main(
                [
                    "--ledger",
                    str(path),
                    "record",
                    "--sha",
                    SHA_A,
                    "--verdict",
                    "APPROVE",
                    "--reviewer",
                    "themis",
                    "--pr",
                    "13",
                    "--check",
                    "pytest",
                ]
            )
            == cli.EXIT_OK
        )
        fake = _FakeRun(stdout=f"{SHA_A}\trefs/heads/topic\n")
        monkeypatch.setattr(cli.subprocess, "run", fake)
        assert (
            cli.main(["--ledger", str(path), "check", "--branch", "topic", "--pr", "13"])
            == cli.EXIT_OK
        )

    def test_record_refuses_an_abbreviated_sha(self, tmp_path: Path) -> None:
        code = cli.main(
            [
                "--ledger",
                str(tmp_path / "reviews.json"),
                "record",
                "--sha",
                "abc1234",
                "--verdict",
                "APPROVE",
                "--reviewer",
                "themis",
            ]
        )
        assert code == cli.EXIT_ERROR

    def test_record_parses_a_finding_spec(self, tmp_path: Path) -> None:
        path = tmp_path / "reviews.json"
        assert (
            cli.main(
                [
                    "--ledger",
                    str(path),
                    "record",
                    "--sha",
                    SHA_A,
                    "--verdict",
                    "REJECT",
                    "--reviewer",
                    "themis",
                    "--finding",
                    "HIGH:leaks a count:api/notes.py:44",
                ]
            )
            == cli.EXIT_OK
        )
        review = ReviewLedger(path).load()[0]
        assert review.findings[0].severity == "HIGH"
        assert review.findings[0].location == "api/notes.py:44"

    def test_record_parses_check_and_requirement_specs(self, tmp_path: Path) -> None:
        path = tmp_path / "reviews.json"
        assert (
            cli.main(
                [
                    "--ledger",
                    str(path),
                    "record",
                    "--sha",
                    SHA_A,
                    "--verdict",
                    "APPROVE",
                    "--reviewer",
                    "themis",
                    "--check",
                    "pytest -q",
                    "--check",
                    "ruff=2",
                    "--check",
                    "mypy=1:notrun",
                    "--requirement",
                    "AC7=met",
                    "--requirement",
                    "AC8",
                ]
            )
            == cli.EXIT_OK
        )
        review = ReviewLedger(path).load()[0]
        assert review.validation == (
            Check("pytest -q", exit_code=0),
            Check("ruff", exit_code=2),
            Check("mypy", exit_code=1, ran=False),
        )
        assert review.requirements == (
            Requirement("AC7", satisfied=True),
            Requirement("AC8", satisfied=False),
        )

    def test_a_command_containing_an_equals_sign_keeps_its_full_text(self) -> None:
        # `pytest -k a=b` must not be truncated to `pytest -k a`. Splitting on the
        # first '=' would corrupt the one field whose accuracy matters most.
        check = cli._check_from_spec("pytest -k a=b=0")
        assert check.command == "pytest -k a=b"
        assert check.exit_code == 0

    def test_a_non_integer_exit_code_is_refused(self) -> None:
        with pytest.raises(ReviewError, match="integer exit code"):
            cli._check_from_spec("pytest=green")

    def test_notrun_cannot_carry_a_passing_exit_code(self) -> None:
        with pytest.raises(ReviewError, match="cannot carry exit code 0"):
            cli._check_from_spec("pytest=0:notrun")

    def test_record_without_evidence_cannot_be_checked_through(self, tmp_path: Path) -> None:
        # End to end through the CLI: record an approval with no --check, and the
        # merge decision must still refuse it. This is the AC7 guarantee at the
        # only boundary an automated caller touches.
        path = tmp_path / "reviews.json"
        assert (
            cli.main(
                [
                    "--ledger",
                    str(path),
                    "record",
                    "--sha",
                    SHA_A,
                    "--verdict",
                    "APPROVE",
                    "--reviewer",
                    "themis",
                ]
            )
            == cli.EXIT_OK
        )
        fake = _FakeRun(stdout=f"{SHA_A}\trefs/heads/topic\n")
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(cli.subprocess, "run", fake)
            assert (
                cli.main(["--ledger", str(path), "check", "--branch", "topic"]) == cli.EXIT_BLOCKED
            )


def test_module_entry_point_exists() -> None:
    # The THEMIS skill documents `python -m nexus_review`. Without a __main__ the
    # documented command fails, so the skill would point at an invocation that
    # does not work -- the exact drift the architecture test exists to prevent.
    import nexus_review.__main__ as entry

    assert callable(entry.main)


class TestCliCiGate:
    """The CLI observes CI itself and reports it in its own exit code (issue #27)."""

    def _ledger(self, tmp_path: Path, sha: str = SHA_A) -> Path:
        path = tmp_path / "reviews.json"
        ReviewLedger(path).append(_review(sha, pr=13))
        return path

    def test_a_red_build_blocks_with_its_own_exit_code(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        red = json.dumps({"statusCheckRollup": [{"status": "COMPLETED", "conclusion": "FAILURE"}]})
        fake = _FakeRun(stdout=f"{SHA_A}\trefs/heads/topic\n", ci_stdout=red)
        monkeypatch.setattr(cli.subprocess, "run", fake)
        code = cli.main(
            ["--ledger", str(self._ledger(tmp_path)), "check", "--branch", "topic", "--pr", "13"]
        )
        out = json.loads(capsys.readouterr().out)
        assert code == cli.EXIT_CI_NOT_GREEN
        assert out["decision"] == "CI_NOT_GREEN"
        assert out["ci"] == "RED"

    def test_a_green_build_permits_exit_zero(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        fake = _FakeRun(stdout=f"{SHA_A}\trefs/heads/topic\n")
        monkeypatch.setattr(cli.subprocess, "run", fake)
        code = cli.main(
            ["--ledger", str(self._ledger(tmp_path)), "check", "--branch", "topic", "--pr", "13"]
        )
        out = json.loads(capsys.readouterr().out)
        assert code == cli.EXIT_OK
        assert out["ci"] == "GREEN"

    def test_the_report_carries_the_observed_ci(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        fake = _FakeRun(stdout=f"{SHA_A}\trefs/heads/topic\n")
        monkeypatch.setattr(cli.subprocess, "run", fake)
        cli.main(
            ["--ledger", str(self._ledger(tmp_path)), "check", "--branch", "topic", "--pr", "13"]
        )
        out = json.loads(capsys.readouterr().out)
        assert out["ci"] == "GREEN"

    def test_a_green_build_of_a_different_commit_does_not_authorise(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        # The head comes from ``git ls-remote`` and the rollup from ``gh pr view``;
        # they are two calls, so a push between them can leave green CI describing
        # an older commit than the head being merged. A passing build of commit Y is
        # not evidence for commit X.
        older = "b" * 40
        green_at_older = json.dumps(
            {
                "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "SUCCESS"}],
                "headRefOid": older,
            }
        )
        fake = _FakeRun(stdout=f"{SHA_A}\trefs/heads/topic\n", ci_stdout=green_at_older)
        monkeypatch.setattr(cli.subprocess, "run", fake)
        code = cli.main(
            ["--ledger", str(self._ledger(tmp_path)), "check", "--branch", "topic", "--pr", "13"]
        )
        out = json.loads(capsys.readouterr().out)
        assert code == cli.EXIT_CI_NOT_GREEN
        assert out["decision"] == "CI_NOT_GREEN"
        assert out["ci"] == "GREEN"
        assert out["ci_head"] == older

    def test_a_green_build_at_the_head_permits_exit_zero(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        green_at_head = json.dumps(
            {
                "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "SUCCESS"}],
                "headRefOid": SHA_A,
            }
        )
        fake = _FakeRun(stdout=f"{SHA_A}\trefs/heads/topic\n", ci_stdout=green_at_head)
        monkeypatch.setattr(cli.subprocess, "run", fake)
        code = cli.main(
            ["--ledger", str(self._ledger(tmp_path)), "check", "--branch", "topic", "--pr", "13"]
        )
        assert code == cli.EXIT_OK

    def test_a_sha_only_check_has_no_ci_and_blocks(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        # Without a PR there is nothing to ask GitHub about. UNKNOWN blocks, so a
        # sha-only check cannot authorise a merge on its own.
        fake = _FakeRun(stdout=f"{SHA_A}\trefs/heads/topic\n")
        monkeypatch.setattr(cli.subprocess, "run", fake)
        path = self._ledger(tmp_path)
        code = cli.main(["--ledger", str(path), "check", "--branch", "topic", "--sha", SHA_A])
        out = json.loads(capsys.readouterr().out)
        assert code == cli.EXIT_CI_NOT_GREEN
        assert out["ci"] == "UNKNOWN"

    def test_a_broken_observation_is_an_error_not_a_pass(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        fake = _FakeRun(stdout=f"{SHA_A}\trefs/heads/topic\n", ci_returncode=1)
        monkeypatch.setattr(cli.subprocess, "run", fake)
        code = cli.main(
            ["--ledger", str(self._ledger(tmp_path)), "check", "--branch", "topic", "--pr", "13"]
        )
        out = json.loads(capsys.readouterr().out)
        assert code == cli.EXIT_ERROR
        assert "error" in out

    def test_the_ci_exit_code_does_not_collide(self) -> None:
        # Hand-listed distinctness is how a previous run let an aliased code
        # through, so derive the set from the mapping itself.
        codes = list(cli._DECISION_EXIT.values())
        assert len(codes) == len(set(codes))
        assert cli.EXIT_CI_NOT_GREEN not in {
            cli.EXIT_OK,
            cli.EXIT_ERROR,
            cli.EXIT_STALE,
            cli.EXIT_BLOCKED,
            cli.EXIT_EXHAUSTED,
        }


class TestTheTwoGatesAgree:
    """AC5: the review gate and the merge gate must not disagree about green."""

    def test_both_gates_use_the_same_ci_state_type(self) -> None:
        # Not a string comparison: the same class, so a mapping added to one is
        # visible to the other. If either grew its own enum they would drift.
        import nexus_merge
        import nexus_review

        assert nexus_merge.CiState is nexus_review.CiState
        assert nexus_review.CiState.__module__ == "nexus_ci"


class TestRemediatedFindings:
    """Regressions for the two MEDIUM findings THEMIS raised on PR #14."""

    def test_usage_error_does_not_exit_2(self) -> None:
        # 2 is nexus_coord's EXIT_LEASE_HELD. A shared wrapper mapping 2 to
        # "lease held" would misread a typo as a lease conflict.
        with pytest.raises(SystemExit) as exc:
            cli.main(["check"])  # --branch is required
        assert exc.value.code == cli.EXIT_ERROR
        assert exc.value.code != 2

    def test_ledger_write_leaves_no_temp_file(self, tmp_path: Path) -> None:
        path = tmp_path / "reviews.json"
        ReviewLedger(path).append(_review(SHA_A, pr=1))
        leftovers = [p.name for p in tmp_path.iterdir() if p.name != "reviews.json"]
        assert leftovers == [], f"temp file left behind: {leftovers}"

    def test_a_failed_write_does_not_truncate_the_existing_ledger(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The dangerous direction: a lost REJECT lets a surviving APPROVE become
        # the ledger's latest record for that PR. Write-then-rename means a crash
        # leaves the previous ledger readable rather than half-written.
        path = tmp_path / "reviews.json"
        ledger = ReviewLedger(path)
        ledger.append(_review(SHA_A, pr=1))

        real_replace = Path.replace

        def boom(self: Path, target: Path) -> Path:
            raise OSError("disk full")

        monkeypatch.setattr(Path, "replace", boom)
        with pytest.raises(OSError):
            ledger.append(_review(SHA_B, pr=1))
        monkeypatch.setattr(Path, "replace", real_replace)

        surviving = ledger.load()
        assert [r.sha for r in surviving] == [SHA_A], "the prior record must survive"


class TestRemediationIsBounded:
    """Issue #11 AC6: remediation is bounded, and the bound is enforced.

    The rule was prose in the directive. A prose limit is applied until someone
    is tired, which is precisely when thrashing happens. These cases pin the
    counting rule so the limit cannot be argued with at the moment it binds.
    """

    def test_first_review_is_not_a_cycle(self) -> None:
        state = remediation_state([_review(SHA_A, pr=7)], 7)
        assert state.cycles == 0
        assert state.remaining == MAX_REMEDIATION_CYCLES

    def test_approval_on_the_first_look_is_not_a_cycle(self) -> None:
        state = remediation_state([_review(SHA_A, Verdict.APPROVE, pr=7)], 7)
        assert state.cycles == 0

    def test_rejection_alone_is_not_a_completed_cycle(self) -> None:
        # A PR waiting on NEXUS has not remediated anything yet. Counting the
        # rejection as a cycle would spend the budget before any work is done.
        state = remediation_state([_review(SHA_A, Verdict.REJECT, pr=7)], 7)
        assert state.cycles == 0
        assert state.exhausted is False

    def test_rejection_then_re_review_is_one_cycle(self) -> None:
        history = [
            _review(SHA_A, Verdict.REJECT, pr=7),
            _review(SHA_B, Verdict.APPROVE, pr=7),
        ]
        state = remediation_state(history, 7)
        assert state.cycles == 1
        assert state.remaining == MAX_REMEDIATION_CYCLES - 1

    def test_the_limit_binds_at_exactly_three_cycles(self) -> None:
        shas = [c * 40 for c in "abcdef"]
        history = [_review(shas[i], Verdict.REJECT, pr=7) for i in range(4)]
        state = remediation_state(history, 7)
        assert state.cycles == 3
        assert state.exhausted is True
        assert state.remaining == 0

    def test_two_cycles_are_not_exhausted(self) -> None:
        history = [
            _review(SHA_A, Verdict.REJECT, pr=7),
            _review(SHA_B, Verdict.REJECT, pr=7),
            _review(SHA_C, Verdict.REJECT, pr=7),
        ]
        state = remediation_state(history, 7)
        assert state.cycles == 2
        assert state.exhausted is False

    def test_history_of_another_pr_does_not_count(self) -> None:
        # A busy PR must not exhaust a quiet one's budget.
        history = [
            _review(SHA_A, Verdict.REJECT, pr=7),
            _review(SHA_B, Verdict.REJECT, pr=7),
            _review(SHA_C, Verdict.REJECT, pr=7),
            _review(SHA_A, Verdict.APPROVE, pr=8),
        ]
        assert remediation_state(history, 8).cycles == 0
        assert remediation_state(history, 7).cycles == 2

    def test_limit_is_three(self) -> None:
        # Pinned deliberately: raising it to keep going is the exact move the
        # bound exists to prevent.
        assert MAX_REMEDIATION_CYCLES == 3

    def test_remaining_never_goes_negative(self) -> None:
        # A PR can exceed the limit if reviews were recorded before the bound
        # existed. "minus two cycles remaining" is nonsense a reader would have
        # to reason about; zero is the honest floor.
        shas = [c * 40 for c in "abcdef"]
        history = [_review(shas[i], Verdict.REJECT, pr=7) for i in range(6)]
        state = remediation_state(history, 7)
        assert state.cycles > MAX_REMEDIATION_CYCLES
        assert state.remaining == 0

    def test_check_reports_exhaustion_even_when_approved(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        # A PR at the limit that happens to look approvable is the case a reader
        # would not think to check, so the payload must say so unprompted.
        ledger_path = tmp_path / "reviews.json"
        ledger = ReviewLedger(ledger_path)
        shas = [c * 40 for c in "abcd"]
        for sha in shas:
            ledger.append(_review(sha, Verdict.REJECT, pr=7))
        head = shas[3]
        ledger.append(_review(head, Verdict.APPROVE, pr=7))

        monkeypatch.setattr(cli, "_live_head", lambda *a, **k: head)
        monkeypatch.setattr(cli, "_observe_ci", lambda pr: CiObservation(CiState.GREEN, None))
        code = cli.main(["--ledger", str(ledger_path), "check", "--branch", "x", "--pr", "7"])
        out = json.loads(capsys.readouterr().out)
        assert out["decision"] == "APPROVED"
        assert out["remediation_exhausted"] is True
        assert "escalate" in out
        # The escalation must reach the exit code. A caller that reads only the
        # exit status would otherwise merge a PR the payload says to stop on.
        assert code == cli.EXIT_EXHAUSTED
        assert code != cli.EXIT_OK

    def test_an_approved_pr_within_the_limit_still_exits_zero(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        # The counterpart to the test above: raising the alarm everywhere is as
        # useless as raising it nowhere. A healthy PR must still read as a green
        # light, or the escalation code loses its meaning.
        ledger_path = tmp_path / "reviews.json"
        ledger = ReviewLedger(ledger_path)
        shas = [c * 40 for c in "ab"]
        ledger.append(_review(shas[0], Verdict.REJECT, pr=7))
        ledger.append(_review(shas[1], Verdict.APPROVE, pr=7))
        head = shas[1]

        monkeypatch.setattr(cli, "_live_head", lambda *a, **k: head)
        monkeypatch.setattr(cli, "_observe_ci", lambda pr: CiObservation(CiState.GREEN, None))
        code = cli.main(["--ledger", str(ledger_path), "check", "--branch", "x", "--pr", "7"])
        out = json.loads(capsys.readouterr().out)
        assert code == cli.EXIT_OK
        assert "remediation_exhausted" not in out
        assert out["remediation_remaining"] == MAX_REMEDIATION_CYCLES - 1
