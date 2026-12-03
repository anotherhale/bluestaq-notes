"""The CLI reads real refs and real PR state; the exit code is the answer.

A caller branches on the number. ``9`` (wrong base) must never be confused with
``0``, or a merge into ``main`` gets recorded as delivered.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

import pytest

from nexus_merge import CiState, cli

A = "a" * 40
B = "b" * 40
M = "c" * 40


class _Fake:
    """Stands in for ``git ls-remote``, ``gh pr view`` and ``gh api`` at the process boundary."""

    def __init__(
        self,
        refs: dict[str, str],
        pr_state: str = "MERGED",
        base: str = "ai-dev",
        checks: list[dict[str, str]] | None = None,
        merge_commit: str | None = "d" * 40,
        parents: list[str] | None = None,
    ) -> None:
        self.refs = refs
        self.pr_state = pr_state
        self.base = base
        # The PR head the rollup describes. ``nexus_merge`` reads the head from
        # ``ls-remote`` and the CI from ``gh``, so this must agree with the ref the
        # merge tests set up or the observation is about a different commit.
        self.head = next(iter(refs.values())) if refs else ""
        # Default to a green rollup so the destination tests below isolate the
        # destination question; CI cases pass their own.
        self.checks = checks if checks is not None else [{"conclusion": "SUCCESS"}]
        # What GitHub reports about the merge commit. The default parent is A, the
        # "before" the merge tests use, so a merge looks like it advanced A -> B.
        self.merge_commit = merge_commit
        self.parents = parents if parents is not None else [A]

    def __call__(self, argv: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        if argv[0] == "git":
            branch = argv[-1].removeprefix("refs/heads/")
            if branch not in self.refs:
                return subprocess.CompletedProcess(argv, 0, "", "")
            return subprocess.CompletedProcess(
                argv, 0, f"{self.refs[branch]}\trefs/heads/{branch}\n", ""
            )
        if argv[1:2] == ["api"]:
            payload = {"sha": self.merge_commit, "parents": [{"sha": s} for s in self.parents]}
            return subprocess.CompletedProcess(argv, 0, json.dumps(payload), "")
        if any("statusCheckRollup" in arg for arg in argv):
            return subprocess.CompletedProcess(
                argv,
                0,
                f'{{"statusCheckRollup": {json.dumps(self.checks)}, "headRefOid": "{self.head}"}}',
                "",
            )
        merge = f'{{"oid": "{self.merge_commit}"}}' if self.merge_commit else "null"
        return subprocess.CompletedProcess(
            argv,
            0,
            f'{{"state": "{self.pr_state}", "baseRefName": "{self.base}", "mergeCommit": {merge}}}',
            "",
        )


def run(
    monkeypatch: pytest.MonkeyPatch, fake: _Fake, tmp_path: Path | None = None, **kw: str
) -> int:
    monkeypatch.setattr(subprocess, "run", fake)
    argv = ["--pr", "19"]
    if kw.get("integration_before") is not None:
        argv += ["--integration-before", kw["integration_before"]]
    if kw.get("release_before") is not None:
        argv += ["--release-before", kw["release_before"]]
    checkpoint = kw.get("checkpoint")
    if checkpoint is None:
        # The release comparison is anchored to recorded state, so every case needs
        # a checkpoint. Default it to the head the fakes report for main.
        base = Path(tmp_path) if tmp_path is not None else Path(tempfile.mkdtemp())
        path = base / "CHECKPOINT.json"
        path.write_text(json.dumps({"release_head": kw.get("release_head", M)}))
        checkpoint = str(path)
    argv += ["--checkpoint", checkpoint]
    return cli.main(argv)


def test_a_clean_merge_exits_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _Fake({"ai-dev": B, "main": M})
    assert run(monkeypatch, fake) == cli.EXIT_OK


def test_a_merge_into_main_exits_wrong_base(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _Fake({"ai-dev": A, "main": B}, base="main")
    assert run(monkeypatch, fake) == cli.EXIT_WRONG_BASE


def test_an_unmerged_pr_exits_not_merged(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _Fake({"ai-dev": A, "main": M}, pr_state="OPEN")
    assert run(monkeypatch, fake) == cli.EXIT_NOT_MERGED


def test_a_moved_main_exits_release_moved(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _Fake({"ai-dev": B, "main": A})
    assert run(monkeypatch, fake) == cli.EXIT_RELEASE_MOVED


def test_the_codes_are_all_distinct() -> None:
    # 9 read as 0 would record a breach as a delivery, and 11 read as 0 would
    # record a red build as a pass. Derive the set from the outcome enum so a new
    # outcome cannot be added without its code being checked here -- the previous
    # hand-listed version silently omitted CI_NOT_GREEN.
    from nexus_merge import MergeOutcome

    codes = {cli._OUTCOME_CODES[outcome] for outcome in MergeOutcome}
    assert len(codes) == len(MergeOutcome)
    assert cli.EXIT_OK in codes
    # EXIT_ERROR and EXIT_OK are not outcome codes, but must not collide either.
    assert cli.EXIT_ERROR not in codes
    assert 2 not in codes | {cli.EXIT_ERROR}


def test_a_missing_branch_is_an_error_not_a_silent_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Treating an unreadable ref as "unchanged" is how a moved main gets missed.
    fake = _Fake({"ai-dev": B})
    assert run(monkeypatch, fake) == cli.EXIT_ERROR


def test_a_failed_ref_read_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(argv: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(argv, 128, "", "fatal: no such remote")

    monkeypatch.setattr(subprocess, "run", boom)
    assert cli.main(["--pr", "19", "--integration-before", A, "--release-before", M]) == (
        cli.EXIT_ERROR
    )


def test_a_non_positive_pr_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", _Fake({"ai-dev": B, "main": M}))
    assert cli.main(["--pr", "0", "--integration-before", A, "--release-before", M]) == (
        cli.EXIT_ERROR
    )


def test_a_usage_error_exits_one_not_two() -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["--nonsense"])
    assert exc.value.code == cli.EXIT_ERROR


def test_the_report_names_the_outcome(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import json

    run(monkeypatch, _Fake({"ai-dev": B, "main": M}))
    payload = json.loads(capsys.readouterr().out)
    assert payload["outcome"] == "VERIFIED"
    assert payload["integration_after"] == B
    assert payload["release_after"] == M


def test_module_entry_point_exists() -> None:
    from nexus_merge import __main__ as entry

    assert entry.main is cli.main


class TestTheBeforeRefIsObservedNotAsserted:
    """``integration_advanced`` is ``before != after``, so an unchecked before ref
    made the check unfalsifiable: any SHA that differed from the new head read as
    "the branch advanced". A fabricated value once produced ``VERIFIED`` for a real
    merge, so the value is now read from the merge commit's parent.
    """

    def test_a_fabricated_before_sha_is_refused(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        fake = _Fake({"ai-dev": B, "main": M}, parents=[A])
        assert run(monkeypatch, fake, integration_before="e" * 40) == cli.EXIT_ERROR
        assert "not the parent of PR #19's merge commit" in capsys.readouterr().out

    def test_the_observed_parent_is_used_when_nothing_is_supplied(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert run(monkeypatch, _Fake({"ai-dev": B, "main": M}, parents=[A])) == cli.EXIT_OK

    def test_a_supplied_before_that_matches_the_merge_parent_is_accepted(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _Fake({"ai-dev": B, "main": M}, parents=[A])
        assert run(monkeypatch, fake, integration_before=A) == cli.EXIT_OK

    def test_the_caller_cannot_manufacture_an_advance(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The merge commit's parent is the head the branch already had, so nothing
        # arrived. Claiming an older before-state must not turn that into a pass.
        fake = _Fake({"ai-dev": B, "main": M}, parents=[B])
        assert run(monkeypatch, fake, integration_before=A) == cli.EXIT_ERROR

    def test_a_stale_ref_is_still_reported_as_not_merged(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _Fake({"ai-dev": B, "main": M}, parents=[B])
        assert run(monkeypatch, fake) == cli.EXIT_NOT_MERGED

    def test_a_merged_pr_with_no_merge_commit_is_an_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Rebase merges leave no commit to take ancestry from, so there is no
        # observable before-state. Refusing beats inventing one.
        fake = _Fake({"ai-dev": B, "main": M}, merge_commit=None)
        assert run(monkeypatch, fake) == cli.EXIT_ERROR

    def test_a_merge_commit_without_parents_is_an_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _Fake({"ai-dev": B, "main": M}, parents=[])
        assert run(monkeypatch, fake) == cli.EXIT_ERROR


class TestTheReleaseRefIsAnchoredToRecordedState:
    """``release_before`` cannot be derived after the fact, so it is compared with
    the head the previous verification recorded. A caller who copies the observed
    ``main`` therefore proves nothing, and a ``main`` that moved between runs
    surfaces as ``RELEASE_MOVED``.
    """

    def test_the_recorded_head_is_what_main_is_compared_with(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert run(monkeypatch, _Fake({"ai-dev": B, "main": M}), release_head=M) == cli.EXIT_OK

    def test_a_main_that_moved_since_the_record_is_release_moved(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        fake = _Fake({"ai-dev": B, "main": A})
        assert run(monkeypatch, fake, release_head=M) == cli.EXIT_RELEASE_MOVED
        assert "main moved" in capsys.readouterr().out

    def test_copying_the_observed_head_does_not_override_the_record(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # The old hole: pass the live main as "before" and the equality check can
        # never fail. The record wins now.
        fake = _Fake({"ai-dev": B, "main": A})
        code = run(monkeypatch, fake, release_head=M, release_before=A)
        assert code == cli.EXIT_ERROR
        assert "not the main head recorded" in capsys.readouterr().out

    def test_a_checkpoint_without_a_recorded_head_is_an_error(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        path = tmp_path / "CHECKPOINT.json"
        path.write_text(json.dumps({"run_id": "x"}))
        code = run(monkeypatch, _Fake({"ai-dev": B, "main": M}), checkpoint=str(path))
        assert code == cli.EXIT_ERROR

    def test_a_missing_checkpoint_is_an_error(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        code = run(
            monkeypatch,
            _Fake({"ai-dev": B, "main": M}),
            checkpoint=str(tmp_path / "absent.json"),
        )
        assert code == cli.EXIT_ERROR


def test_a_red_build_exits_ci_not_green(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _Fake({"ai-dev": B, "main": M}, checks=[{"conclusion": "FAILURE"}])
    assert run(monkeypatch, fake) == cli.EXIT_CI_NOT_GREEN


def test_a_pending_build_is_not_green(monkeypatch: pytest.MonkeyPatch) -> None:
    # A run still in progress has not passed. Treating it as green is how a merge
    # lands on a build that later fails.
    fake = _Fake({"ai-dev": B, "main": M}, checks=[{"status": "IN_PROGRESS", "conclusion": None}])
    assert run(monkeypatch, fake) == cli.EXIT_CI_NOT_GREEN


def test_a_skipped_check_is_not_green(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _Fake({"ai-dev": B, "main": M}, checks=[{"conclusion": "SKIPPED"}])
    assert run(monkeypatch, fake) == cli.EXIT_CI_NOT_GREEN


def test_no_configured_checks_is_not_green(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _Fake({"ai-dev": B, "main": M}, checks=[])
    assert run(monkeypatch, fake) == cli.EXIT_CI_NOT_GREEN


def test_all_successful_checks_are_green(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _Fake(
        {"ai-dev": B, "main": M},
        checks=[{"conclusion": "SUCCESS"}, {"state": "SUCCESS"}],
    )
    assert run(monkeypatch, fake) == cli.EXIT_OK


def test_the_report_includes_the_observed_ci(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    run(monkeypatch, _Fake({"ai-dev": B, "main": M}))
    payload = json.loads(capsys.readouterr().out)
    assert payload["ci"] == CiState.GREEN.value


class TestCiObservation:
    """``_ci_state`` maps GitHub's rollup to a decision without guessing."""

    def test_a_failure_anywhere_is_red(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _Fake({"x": A}, checks=[{"conclusion": "SUCCESS"}, {"conclusion": "FAILURE"}])
        monkeypatch.setattr(subprocess, "run", fake)
        assert cli._ci_state(1) is CiState.RED

    def test_a_cancelled_check_is_red_not_unknown(self, monkeypatch: pytest.MonkeyPatch) -> None:
        fake = _Fake({"x": A}, checks=[{"conclusion": "CANCELLED"}])
        monkeypatch.setattr(subprocess, "run", fake)
        assert cli._ci_state(1) is CiState.RED

    def test_a_missing_rollup_is_unknown(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _fake(argv: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(argv, 0, "{}", "")

        monkeypatch.setattr(subprocess, "run", _fake)
        assert cli._ci_state(1) is CiState.UNKNOWN

    def test_a_malformed_entry_is_an_error_not_a_guess(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake = _Fake({"x": A}, checks=[{"something_else": "SUCCESS"}])
        monkeypatch.setattr(subprocess, "run", fake)
        with pytest.raises(OSError, match="neither a conclusion nor a state"):
            cli._ci_state(1)
