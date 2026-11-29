"""Unit tests for input handling and the enforcement exit codes.

The trust boundary matters more here than in ordinary code. This guard is
invoked from a GitHub Actions workflow with values that originate in a repository
event -- branch names, commit shas, a PR title. Those reach ``git`` as argv, so
a value shaped like an option would be read as one. The tests below assert that
such values are rejected at the parser, before any subprocess exists.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fixtures import Repo

from nexus_reconcile.cli import (
    EXIT_INDETERMINATE,
    EXIT_OK,
    EXIT_UNRECONCILED,
    InputError,
    _check_branch,
    _check_repo,
    _check_sha,
    _enrich,
    context_from_payload,
    main,
)
from nexus_reconcile.model import (
    EVIDENCE_CAPTURED,
    EVIDENCE_DERIVED,
    PRContext,
    ReconciliationResult,
    SourceCommitState,
    State,
)
from nexus_reconcile.report import render_markdown


def _result_with_commits(origin: str) -> ReconciliationResult:
    """A minimal RECONCILED result carrying one source commit.

    Only the fields the summary reads are populated; the point under test is the
    provenance sentence, not the verdict.
    """
    return ReconciliationResult(
        context=PRContext(
            repo="a/b",
            number=1,
            url="https://example.invalid/pull/1",
            title="fixture",
            source_branch="f",
            dest_branch="main",
            base_sha="a" * 40,
            head_sha="b" * 40,
            merge_sha="c" * 40,
            merge_method="squash",
            source_commits=("d" * 40,),
            source_commits_origin=origin,
        ),
        state=State.RECONCILED,
        strategy="blob",
        summary="fixture",
        source_commit_states=(
            SourceCommitState(
                sha="d" * 40,
                subject="fixture commit",
                ancestor=False,
                delivered=True,
            ),
        ),
        reconciled_at="2026-01-01T00:00:00Z",
    )


def test_sha_accepts_full_and_abbreviated() -> None:
    assert _check_sha("a" * 40, "sha") == "a" * 40
    assert _check_sha("abc1234", "sha") == "abc1234"


@pytest.mark.parametrize("bad", ["--upload-pack=x", "-c", "HEAD", "zzz", "a" * 41 + "!", ""])
def test_sha_rejects_option_like_and_malformed_values(bad: str) -> None:
    with pytest.raises(InputError):
        _check_sha(bad, "sha")


def test_sha_optional_allows_absent() -> None:
    assert _check_sha(None, "sha", required=False) is None
    assert _check_sha("", "sha", required=False) is None


@pytest.mark.parametrize("bad", ["--help", "-D", "has space", "a;rm -rf /", ""])
def test_branch_rejects_option_like_and_malformed_values(bad: str) -> None:
    with pytest.raises(InputError):
        _check_branch(bad, "branch")


def test_branch_accepts_normal_names() -> None:
    for good in ("main", "feature/x", "release-1.2", "a_b.c"):
        assert _check_branch(good, "branch") == good


@pytest.mark.parametrize("bad", ["", "nope", "a/b/c", "a/b;rm"])
def test_repo_requires_owner_name(bad: str) -> None:
    with pytest.raises(InputError):
        _check_repo(bad)


def test_context_from_payload_reads_a_real_event_shape() -> None:
    payload = {
        "repository": {"full_name": "anotherhale/bluestaq-notes"},
        "pull_request": {
            "number": 9,
            "html_url": "https://github.com/anotherhale/bluestaq-notes/pull/9",
            "title": "land stranded hardening",
            "merged_at": "2026-11-29T00:00:00Z",
            "merge_commit_sha": "d" * 40,
            "base": {"ref": "main", "sha": "a" * 40},
            "head": {"ref": "security/land-stranded", "sha": "b" * 40},
        },
    }
    ctx = context_from_payload(payload)
    assert ctx.repo == "anotherhale/bluestaq-notes"
    assert ctx.number == 9
    assert ctx.source_branch == "security/land-stranded"
    assert ctx.dest_branch == "main"
    assert ctx.merge_sha == "d" * 40


def test_context_from_payload_rejects_hostile_branch_name() -> None:
    payload = {
        "repository": {"full_name": "a/b"},
        "pull_request": {
            "number": 1,
            "base": {"ref": "main", "sha": "a" * 40},
            "head": {"ref": "--upload-pack=/tmp/x", "sha": "b" * 40},
        },
    }
    with pytest.raises(InputError):
        context_from_payload(payload)


def test_missing_merge_sha_in_payload_is_tolerated_as_indeterminate() -> None:
    """A payload without a merge sha must parse, then be judged INDETERMINATE."""
    payload = {
        "repository": {"full_name": "a/b"},
        "pull_request": {
            "number": 1,
            "base": {"ref": "main", "sha": "a" * 40},
            "head": {"ref": "f", "sha": "b" * 40},
        },
    }
    ctx = context_from_payload(payload)
    assert ctx.merge_sha is None
    assert "merge_sha" in ctx.missing_metadata


def test_payload_captured_commits_are_recorded_as_captured_evidence() -> None:
    """Commits written by the workflow are merge-time evidence, and say so."""
    payload = {
        "repository": {"full_name": "a/b"},
        "pull_request": {
            "number": 1,
            "base": {"ref": "main", "sha": "a" * 40},
            "head": {
                "ref": "f",
                "sha": "b" * 40,
                "repo": {"full_name": "a/b"},
            },
        },
        "source_commits": ["c" * 40, "d" * 40],
    }
    ctx = context_from_payload(payload)
    assert ctx.source_commits == ("c" * 40, "d" * 40)
    assert ctx.source_commits_origin == EVIDENCE_CAPTURED


def test_payload_without_commits_leaves_provenance_unclaimed() -> None:
    """No captured list means no claim; the CLI later labels it derived."""
    payload = {
        "repository": {"full_name": "a/b"},
        "pull_request": {
            "number": 1,
            "base": {"ref": "main", "sha": "a" * 40},
            "head": {"ref": "f", "sha": "b" * 40},
        },
    }
    ctx = context_from_payload(payload)
    assert ctx.source_commits == ()
    assert ctx.source_commits_origin == ""


def test_payload_with_a_malformed_commit_fails_closed() -> None:
    """A hostile commit entry must be rejected, not passed through to git."""
    payload = {
        "repository": {"full_name": "a/b"},
        "pull_request": {
            "number": 1,
            "base": {"ref": "main", "sha": "a" * 40},
            "head": {"ref": "f", "sha": "b" * 40},
        },
        "source_commits": ["--upload-pack=/tmp/x"],
    }
    with pytest.raises(InputError):
        context_from_payload(payload)


def test_report_does_not_call_derived_commits_merge_time_evidence() -> None:
    """A list rebuilt from a later clone must not be described as captured.

    This is the fabrication the guard exists to prevent, one level up: the
    verdict can be right while the evidence claim is false. ``_enrich`` labels a
    rebuilt list ``derived``; the summary has to say so instead of repeating
    "captured at merge time" for it.
    """
    captured = _result_with_commits(EVIDENCE_CAPTURED)
    derived = _result_with_commits(EVIDENCE_DERIVED)

    captured_md = render_markdown(captured)
    derived_md = render_markdown(derived)

    assert "captured from the merge event" in captured_md
    assert "not captured at merge time" in derived_md
    assert "captured from the merge event" not in derived_md
    assert "Captured at merge time" not in derived_md


def test_enrich_labels_a_rebuilt_commit_list_as_derived(repo: Repo) -> None:
    """The one place a commit list is invented must label it as invented.

    ``_enrich`` reconstructs ``source_commits`` from the clone when the caller
    supplied none. That list is read from the branch as it is *now*, so it is
    derived evidence, and saying so is what keeps the summary honest.
    """
    repo.checkout("feature", create=True)
    repo.commit("add work", src__a_dot_py="A = 1\n")

    ctx = PRContext(
        repo="a/b",
        number=1,
        url="https://example.invalid/pull/1",
        title="fixture",
        source_branch="feature",
        dest_branch="main",
        base_sha=repo.sha("main"),
        head_sha=repo.sha("feature"),
        merge_sha="c" * 40,
        merge_method="squash",
    )
    enriched = _enrich(ctx, str(repo.path))

    assert enriched.source_commits
    assert enriched.source_commits_origin == EVIDENCE_DERIVED


def test_enrich_does_not_promote_an_operator_claim_to_captured_evidence(repo: Repo) -> None:
    """A ``--source-commit`` list is an assertion, not an event capture.

    The CLI cannot distinguish commits an operator typed from commits the merge
    event recorded, so claiming "captured" for them would fabricate provenance.
    Unknown is the honest answer, and the summary says so.
    """
    repo.checkout("feature", create=True)
    head = repo.commit("add work", src__a_dot_py="A = 1\n")
    repo.checkout("main")

    ctx = PRContext(
        repo="a/b",
        number=1,
        url="https://example.invalid/pull/1",
        title="fixture",
        source_branch="feature",
        dest_branch="main",
        base_sha=repo.sha("main"),
        head_sha=head,
        merge_sha="c" * 40,
        merge_method="squash",
        source_commits=(head,),
    )
    enriched = _enrich(ctx, str(repo.path))

    assert enriched.source_commits == (head,)
    assert enriched.source_commits_origin == ""
    assert "origin not recorded" in render_markdown(
        ReconciliationResult(
            context=enriched,
            state=State.RECONCILED,
            strategy="blob",
            summary="fixture",
            source_commit_states=(
                SourceCommitState(sha=head, subject="add work", ancestor=False, delivered=True),
            ),
            reconciled_at="2026-01-01T00:00:00Z",
        )
    )


def test_report_admits_an_unknown_provenance_rather_than_assuming_one() -> None:
    """An old record predates the field; say so instead of guessing."""
    md = render_markdown(_result_with_commits(""))
    assert "origin not recorded" in md
    assert "captured from the merge event" not in md


def test_status_on_empty_ledger_exits_ok(tmp_path: Path) -> None:
    ledger = tmp_path / "l.jsonl"
    assert main(["--ledger", str(ledger), "status"]) == EXIT_OK


def test_status_fails_when_findings_are_open(tmp_path: Path) -> None:
    from nexus_reconcile import Ledger, PRContext, ReconciliationResult, State

    ledger_path = tmp_path / "l.jsonl"
    ctx = PRContext(
        repo="a/b",
        number=1,
        url="u",
        title="t",
        source_branch="f",
        dest_branch="main",
        base_sha="a" * 40,
        head_sha="b" * 40,
        merge_sha="c" * 40,
        merge_method="squash",
    )
    Ledger(ledger_path).append(
        ReconciliationResult(
            context=ctx,
            state=State.UNRECONCILED,
            strategy="s",
            summary="missing src/x.py",
            reconciled_at="2026-01-01T00:00:00Z",
        )
    )
    code = main(["--ledger", str(ledger_path), "status", "--fail-on-unresolved"])
    assert code == EXIT_UNRECONCILED


def _seed(tmp_path: Path, state: str, number: int = 1) -> Path:
    from nexus_reconcile import Ledger, PRContext, ReconciliationResult, State

    ledger_path = tmp_path / "l.jsonl"
    Ledger(ledger_path).append(
        ReconciliationResult(
            context=PRContext(
                repo="a/b",
                number=number,
                url="u",
                title="t",
                source_branch="f",
                dest_branch="main",
                base_sha="a" * 40,
                head_sha="b" * 40,
                merge_sha="c" * 40,
                merge_method="squash",
            ),
            state=State(state),
            strategy="s",
            summary="finding",
            reconciled_at="2026-01-01T00:00:00Z",
        )
    )
    return ledger_path


def test_an_unproven_finding_exits_differently_from_a_proven_loss(
    tmp_path: Path,
) -> None:
    """Exit 1 says "missing"; exit 2 says "cannot prove". Collapsing them hides
    which failure the operator is looking at."""
    ledger = _seed(tmp_path, "INDETERMINATE")
    assert main(["--ledger", str(ledger), "status", "--fail-on-unresolved"]) == (EXIT_INDETERMINATE)
    assert EXIT_INDETERMINATE != EXIT_UNRECONCILED


def test_acceptance_makes_the_gate_green_and_is_reported(tmp_path: Path) -> None:
    import json

    ledger = _seed(tmp_path, "INDETERMINATE")
    record_id = json.loads(ledger.read_text().splitlines()[0])["record_id"]
    accepted = tmp_path / "accepted.json"
    accepted.write_text(
        json.dumps(
            {
                "acceptances": [
                    {
                        "record_id": record_id,
                        "reason": "reviewed: docs only",
                        "accepted_by": "reviewer",
                        "accepted_at": "2026-01-01T00:00:00Z",
                    }
                ]
            }
        )
    )
    assert main(["--ledger", str(ledger), "status", "--fail-on-unresolved"]) == (
        EXIT_INDETERMINATE
    )  # no acceptance beside it yet
    assert (
        main(
            [
                "--ledger",
                str(ledger),
                "status",
                "--fail-on-unresolved",
                "--accepted",
                str(accepted),
            ]
        )
        == EXIT_OK
    )


def test_an_acceptance_for_an_unknown_record_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A stale acceptance must fail the gate, not quietly excuse nothing.

    This is the rot path: acceptances are copy-pasted, records are superseded,
    ids drift. An entry that matches no verdict is either a typo or an exemption
    aimed at a finding that no longer exists -- both mean the register is no
    longer describing this ledger.
    """
    import json

    ledger = _seed(tmp_path, "INDETERMINATE")
    accepted = tmp_path / "accepted.json"
    accepted.write_text(
        json.dumps(
            {
                "acceptances": [
                    {
                        "record_id": "f" * 32,
                        "reason": "stale",
                        "accepted_by": "someone",
                        "accepted_at": "2026-01-01T00:00:00Z",
                    }
                ]
            }
        )
    )
    code = main(
        ["--ledger", str(ledger), "status", "--fail-on-unresolved", "--accepted", str(accepted)]
    )
    assert code == EXIT_INDETERMINATE
    assert "unknown record" in capsys.readouterr().err


def test_input_error_exits_indeterminate_not_success(tmp_path: Path) -> None:
    """Bad input is a refusal to judge, which is a failure, not a pass."""
    payload = tmp_path / "bad.json"
    payload.write_text(json.dumps({"repository": {"full_name": "x"}}), encoding="utf-8")
    code = main(["--ledger", str(tmp_path / "l.jsonl"), "merge", "--payload", str(payload)])
    assert code == EXIT_INDETERMINATE


def test_indeterminate_is_not_a_pass() -> None:
    from nexus_reconcile import State

    assert State.RECONCILED.passes is True
    assert State.UNRECONCILED.passes is False
    assert State.INDETERMINATE.passes is False


def test_merge_without_a_source_branch_judges_delivery_honestly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``--source-branch`` is optional in the workflow contract, and a branch is
    usually already gone when an operator reaches for ``workflow_dispatch``.

    Rejecting the invocation outright made the documented manual path unusable:
    it exited 2 on every call with "source_branch is required". The guard already
    models a missing branch -- ``missing_metadata`` requires only the three shas,
    and ``_post_merge_status`` reports an absent branch as drift it cannot rule
    out -- so the CLI must pass the absence through instead of inventing a
    requirement the rest of the system does not have.
    """
    work = tmp_path / "repo"
    work.mkdir()
    repo = Repo(work)
    repo.git("init", "-b", "main")
    (work / "src").mkdir()
    repo.write("src/app.py", "VALUE = 1\n")
    repo.commit("initial", src__app_py="VALUE = 1\n")
    base = repo.sha()
    repo.commit("deliver the feature", src__app_py="VALUE = 2\n")
    head = repo.sha()

    ledger = tmp_path / "l.jsonl"
    code = main(
        [
            "--ledger",
            str(ledger),
            "--repo-dir",
            str(work),
            "merge",
            "--repo",
            "a/b",
            "--pr",
            "1",
            "--base-sha",
            base,
            "--head-sha",
            head,
            "--merge-sha",
            head,
            # deliberately no --source-branch
        ]
    )
    err = capsys.readouterr().err
    assert "source_branch is required" not in err
    # Delivery is provable, so this is not a refusal to judge. The absent branch
    # is reported as unruled-out drift, which keeps the verdict out of "clean".
    assert code in (EXIT_OK, EXIT_INDETERMINATE)


def test_a_missing_destination_branch_is_still_required(tmp_path: Path) -> None:
    """Only the *source* branch is optional. Without a destination there is no
    question to answer at all."""
    code = main(
        [
            "--ledger",
            str(tmp_path / "l.jsonl"),
            "merge",
            "--repo",
            "a/b",
            "--pr",
            "1",
            "--base-sha",
            "a" * 40,
            "--head-sha",
            "b" * 40,
            "--merge-sha",
            "c" * 40,
        ]
    )
    assert code == EXIT_INDETERMINATE


def test_status_on_a_corrupt_ledger_exits_indeterminate(tmp_path: Path) -> None:
    """A ledger the guard cannot read is unproven evidence, so it must exit 2.

    Exiting 0 here would be the whole defect: a clean bill of health from a file
    that was never fully read.
    """
    ledger = _seed(tmp_path, "RECONCILED")
    with ledger.open("a", encoding="utf-8") as handle:
        handle.write("{ truncated\n")

    code = main(["--ledger", str(ledger), "status", "--fail-on-unresolved"])
    assert code == EXIT_INDETERMINATE


def test_status_on_a_corrupt_ledger_fails_even_without_fail_on_unresolved(
    tmp_path: Path,
) -> None:
    """Corruption is not a finding to be opted into; the file is unusable.

    ``--fail-on-unresolved`` governs whether *open findings* fail the run. A
    corrupt ledger means no verdict can be trusted at all, so it fails either
    way rather than reporting a tidy 'nothing to see'.
    """
    ledger = _seed(tmp_path, "RECONCILED")
    ledger.write_text("not json\n", encoding="utf-8")

    assert main(["--ledger", str(ledger), "status"]) == EXIT_INDETERMINATE


def test_merge_on_a_corrupt_ledger_exits_indeterminate(tmp_path: Path) -> None:
    """The merge path also refuses to extend a ledger it could not read."""
    ledger = tmp_path / "l.jsonl"
    ledger.write_text("garbage\n", encoding="utf-8")
    payload = tmp_path / "payload.json"
    payload.write_text(
        json.dumps(
            {
                "repository": {"full_name": "a/b"},
                "pull_request": {
                    "number": 1,
                    "title": "t",
                    "html_url": "u",
                    "merged_at": "2026-01-01T00:00:00Z",
                    "merge_commit_sha": "c" * 40,
                    "base": {"ref": "main", "sha": "a" * 40},
                    "head": {"ref": "f", "sha": "b" * 40},
                },
            }
        ),
        encoding="utf-8",
    )

    code = main(
        [
            "--ledger",
            str(ledger),
            "--repo-dir",
            str(tmp_path),
            "merge",
            "--payload",
            str(payload),
        ]
    )
    assert code == EXIT_INDETERMINATE
    assert ledger.read_text(encoding="utf-8") == "garbage\n"
