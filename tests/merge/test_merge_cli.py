"""The CLI reads real refs and real PR state; the exit code is the answer.

A caller branches on the number. ``9`` (wrong base) must never be confused with
``0``, or a merge into ``main`` gets recorded as delivered.
"""

from __future__ import annotations

import subprocess

import pytest

from nexus_merge import cli

A = "a" * 40
B = "b" * 40
M = "c" * 40


class _Fake:
    """Stands in for ``git ls-remote`` and ``gh pr view`` at the process boundary."""

    def __init__(
        self, refs: dict[str, str], pr_state: str = "MERGED", base: str = "ai-dev"
    ) -> None:
        self.refs = refs
        self.pr_state = pr_state
        self.base = base

    def __call__(self, argv: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        if argv[0] == "git":
            branch = argv[-1].removeprefix("refs/heads/")
            if branch not in self.refs:
                return subprocess.CompletedProcess(argv, 0, "", "")
            return subprocess.CompletedProcess(
                argv, 0, f"{self.refs[branch]}\trefs/heads/{branch}\n", ""
            )
        return subprocess.CompletedProcess(
            argv, 0, f'{{"state": "{self.pr_state}", "baseRefName": "{self.base}"}}', ""
        )


def run(monkeypatch: pytest.MonkeyPatch, fake: _Fake, **kw: str) -> int:
    monkeypatch.setattr(subprocess, "run", fake)
    argv = [
        "--pr",
        "19",
        "--integration-before",
        kw.get("integration_before", A),
        "--release-before",
        kw.get("release_before", M),
    ]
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
    # 9 read as 0 would record a breach as a delivery.
    codes = {
        cli.EXIT_OK,
        cli.EXIT_ERROR,
        cli.EXIT_NOT_MERGED,
        cli.EXIT_WRONG_BASE,
        cli.EXIT_RELEASE_MOVED,
    }
    assert len(codes) == 5
    assert 2 not in codes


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
