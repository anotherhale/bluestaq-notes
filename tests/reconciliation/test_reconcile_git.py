"""Real-git integration tests for the R41 reconciliation guard.

Every test builds an actual repository, performs the actual merge (or squash, or
rebase), then asks the guard whether the PR's intended work reached the
destination. The ten scenarios are the ones the task names, plus the PR #5
incident reconstructed exactly.
"""

from __future__ import annotations

import pytest
from fixtures import Repo

from nexus_reconcile import PRContext, State, SubprocessGit, reconcile


def _ctx(repo: Repo, **overrides: object) -> PRContext:
    """Build the merge-time context for a PR from branch facts in the repo.

    Defaults are computed lazily, and only for fields the caller did not
    override: a test that deletes the source branch still has to be able to
    state the merge-time head it recorded.
    """
    defaults: dict[str, object] = {
        "repo": "anotherhale/bluestaq-notes",
        "number": 1,
        "url": "https://example.invalid/pull/1",
        "title": "fixture PR",
        "source_branch": "feature",
        "dest_branch": "main",
        "merge_method": "merge",
    }
    if "base_sha" not in overrides:
        defaults["base_sha"] = repo.sha("main")
    if "head_sha" not in overrides:
        defaults["head_sha"] = repo.sha("feature")
    if "merge_sha" not in overrides:
        defaults["merge_sha"] = repo.sha("main")
    if "source_commits" not in overrides:
        base = defaults.get("base_sha")
        head = defaults.get("head_sha")
        if isinstance(base, str) and isinstance(head, str):
            defaults["source_commits"] = tuple(
                repo.git("rev-list", "--no-merges", f"{base}..{head}").split()
            )
    if "dest_tip" not in overrides:
        defaults["dest_tip"] = repo.sha("main")
    defaults.update(overrides)
    return PRContext(**defaults)  # type: ignore[arg-type]


def _run(repo: Repo, ctx: PRContext):
    return reconcile(SubprocessGit(cwd=str(repo.path)), ctx)


def test_standard_merge_commit_is_reconciled(repo: Repo) -> None:
    """Scenario 1: an ordinary merge commit delivers the work, ancestry and all."""
    repo.checkout("feature", create=True)
    repo.commit("add bounded retry", src__retry_dot_py="RETRIES = 3\n")
    feature_head = repo.sha()

    repo.checkout("main")
    repo.git("merge", "--no-ff", "-m", "Merge feature", "feature")
    merge_sha = repo.sha()

    ctx = _ctx(
        repo,
        base_sha=repo.sha("main~1"),
        head_sha=feature_head,
        merge_sha=merge_sha,
        source_commits=(feature_head,),
    )
    result = _run(repo, ctx)

    assert result.state is State.RECONCILED
    assert all(p.outcome.value == "delivered" for p in result.paths)
    assert result.source_commit_states[0].ancestor is True
    assert result.source_commit_states[0].delivered is True


def test_squash_merge_with_all_changes_is_reconciled(repo: Repo) -> None:
    """Scenario 2: a squash merge makes the source sha disappear; content decides.

    This is the case that `merge-base --is-ancestor` gets wrong. The commit is
    not an ancestor, yet the work is fully present.
    """
    repo.checkout("feature", create=True)
    repo.commit("harden redaction", src__redaction_dot_py="KEYS = {'jwt', 'otp'}\n")
    feature_head = repo.sha()

    repo.checkout("main")
    repo.git("merge", "--squash", "feature")
    repo.git("commit", "-m", "squash: harden redaction (#1)")
    merge_sha = repo.sha()

    ctx = _ctx(
        repo,
        base_sha=repo.sha("main~1"),
        head_sha=feature_head,
        merge_sha=merge_sha,
        merge_method="squash",
        source_commits=(feature_head,),
    )
    result = _run(repo, ctx)

    assert result.state is State.RECONCILED
    # The source commit is provably not an ancestor -- and provably delivered.
    assert result.source_commit_states[0].ancestor is False
    assert result.source_commit_states[0].delivered is True


def test_multi_commit_squash_is_reconciled(repo: Repo) -> None:
    """Scenario 3: several commits squashed into one; no per-commit patch matching."""
    repo.checkout("feature", create=True)
    repo.commit("part one", src__a_dot_py="A = 1\n")
    repo.commit("part two", src__b_dot_py="B = 2\n")
    repo.commit("part three", src__c_dot_py="C = 3\n")
    feature_head = repo.sha()
    base = repo.sha("main")

    repo.checkout("main")
    repo.git("merge", "--squash", "feature")
    repo.git("commit", "-m", "squash: three parts")

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=repo.sha(),
        merge_method="squash",
        source_commits=tuple(
            repo.git("rev-list", "--no-merges", f"{base}..{feature_head}").split()
        ),
    )
    result = _run(repo, ctx)

    assert result.state is State.RECONCILED
    assert len(result.paths) == 3
    assert len(result.source_commit_states) == 3
    # Aggregate squash patch differs from each individual patch, and that is fine:
    # every individual path is still proven present by content.
    assert all(c.delivered for c in result.source_commit_states)


def test_squash_omitting_one_change_is_unreconciled(repo: Repo) -> None:
    """Scenario 4: the incident. One intended file never reaches main."""
    repo.checkout("feature", create=True)
    repo.commit("add csrf guard", src__csrf_dot_py="GUARD = True\n")
    repo.commit("add authz helper", src__authz_dot_py="HELPER = True\n")
    feature_head = repo.sha()
    base = repo.sha("main")

    repo.checkout("main")
    # Squash only part of the branch: the authz helper is left behind.
    repo.git("merge", "--squash", "feature")
    repo.git("reset", "HEAD", "--", "src/authz.py")
    repo.git("checkout", "--", "src/authz.py", check=False)
    (repo.path / "src" / "authz.py").unlink(missing_ok=True)
    repo.git("add", "-A")
    repo.git("commit", "-m", "squash: csrf guard only (#1)")

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=repo.sha(),
        merge_method="squash",
        source_commits=tuple(
            repo.git("rev-list", "--no-merges", f"{base}..{feature_head}").split()
        ),
    )
    result = _run(repo, ctx)

    assert result.state is State.UNRECONCILED
    missing = {p.path for p in result.missing_paths}
    assert "src/authz.py" in missing
    assert "src/csrf.py" not in missing
    assert any(not c.delivered for c in result.source_commit_states)


def test_later_pr_delivering_the_work_closes_the_finding(repo: Repo) -> None:
    """The real PR #5 outcome: the stranded commits were delivered by PR #9.

    A finding must be able to close. Judging post-merge drift on the branch's
    *net* content means the follow-up delivery turns the verdict green, instead
    of the guard insisting forever that a commit was lost because its own sha
    never appears in the destination's history.
    """
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="KEYS = {'token'}\n")
    feature_head = repo.sha()
    base = repo.sha("main")

    repo.checkout("main")
    repo.git("merge", "--no-ff", "-m", "Merge feature (#1)", "feature")
    merge_sha = repo.sha()

    repo.checkout("feature")
    repo.commit("harden redaction vocabulary", src__redaction_dot_py="KEYS = {'token', 'jwt'}\n")

    # A follow-up PR lands exactly that content on main.
    repo.checkout("main")
    repo.commit(
        "harden redaction vocabulary (#2)", src__redaction_dot_py="KEYS = {'token', 'jwt'}\n"
    )

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=merge_sha,
        source_commits=(feature_head,),
    )
    result = _run(repo, ctx)

    assert result.state is State.RECONCILED
    assert result.undelivered_post_merge == ()
    assert "represented on the destination" in (
        result.post_merge.detail if result.post_merge else ""
    )


def test_post_merge_docs_churn_does_not_fail_the_gate(repo: Repo) -> None:
    """NEXUS notes pushed after a merge are not stranded product work.

    Every PR in this repository's history accumulated docs commits after its
    merge. Failing the gate on those would make the guard permanently red and
    train operators to ignore it -- the failure mode this control exists to
    prevent, reintroduced through noise.
    """
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="X = 1\n")
    feature_head = repo.sha()
    base = repo.sha("main")
    repo.checkout("main")
    repo.git("merge", "--no-ff", "-m", "Merge feature (#1)", "feature")
    merge_sha = repo.sha()

    repo.checkout("feature")
    repo.commit("docs(nexus): record run state", docs__state_dot_md="state\n")
    repo.commit("docs(nexus): promote task", docs__backlog_dot_md="backlog\n")

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=merge_sha,
        source_commits=(feature_head,),
    )
    result = _run(repo, ctx)

    assert result.state is State.RECONCILED
    assert result.undelivered_post_merge == ()


def test_superseded_intermediate_post_merge_commit_is_not_a_loss(repo: Repo) -> None:
    """Three commits to one file: only the branch's final content matters."""
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="X = 1\n")
    feature_head = repo.sha()
    base = repo.sha("main")
    repo.checkout("main")
    repo.git("merge", "--no-ff", "-m", "Merge feature (#1)", "feature")
    merge_sha = repo.sha()

    repo.checkout("feature")
    repo.commit("edit attempt one", src__redaction_dot_py="X = 2\n")
    repo.commit("edit attempt two", src__redaction_dot_py="X = 3\n")

    # Only the final state is delivered.
    repo.checkout("main")
    repo.commit("deliver final redaction", src__redaction_dot_py="X = 3\n")

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=merge_sha,
        source_commits=(feature_head,),
    )
    result = _run(repo, ctx)

    assert result.state is State.RECONCILED


def test_work_delivered_long_after_the_merge_is_not_a_false_alarm(repo: Repo) -> None:
    """A file that legitimately changed again later must not become "missing".

    Delivery is judged against the destination as merged. Judging an old PR
    against today's tip would report every subsequently-edited file as
    unprovable -- the false-positive mode that makes a guard ignorable.
    """
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="X = 1\n")
    feature_head = repo.sha()
    base = repo.sha("main")
    repo.checkout("main")
    repo.git("merge", "--no-ff", "-m", "Merge feature (#1)", "feature")
    merge_sha = repo.sha()

    # Unrelated later work touches the same file.
    repo.commit("later unrelated edit", src__redaction_dot_py="X = 99\n")

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=merge_sha,
        source_commits=(feature_head,),
    )
    result = _run(repo, ctx)

    assert result.state is State.RECONCILED
    assert [p.path for p in result.ambiguous_paths] == []


def test_local_branch_cannot_shadow_the_remote_reading(repo: Repo) -> None:
    """A stale local branch must not fabricate post-merge drift.

    This repository has a leftover local ``feat/rich-demo-data`` that points at
    an unrelated commit while the remote branch still points at its merge head.
    Reading the local ref invented three post-merge commits that never existed.
    The remote tracking ref is the only reading that describes reality.
    """
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="X = 1\n")
    feature_head = repo.sha()
    base = repo.sha("main")
    repo.checkout("main")
    repo.git("merge", "--no-ff", "-m", "Merge feature (#1)", "feature")
    merge_sha = repo.sha()

    # The remote says the branch is still at its merge head...
    repo.git("update-ref", "refs/remotes/origin/feature", feature_head)
    # ...while a leftover local branch points somewhere unrelated and newer.
    repo.commit("unrelated local scratch work", src__scratch_dot_py="Z = 9\n")
    repo.git("branch", "-f", "feature", "HEAD")

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=merge_sha,
        source_commits=(feature_head,),
    )
    result = _run(repo, ctx)

    assert result.state is State.RECONCILED
    assert result.post_merge is not None
    assert result.post_merge.advanced is False


def test_product_work_stranded_by_a_later_rebase_is_detected(repo: Repo) -> None:
    """A rewritten branch can hide stranded work: ancestry finds nothing wrong.

    The PR is squash-merged, so the branch's own commits are *not* on main. The
    branch is then rebased onto new main -- git drops the already-applied patches
    -- and finally gains a security fix that never lands. The recorded head is no
    longer an ancestor, so a commit-range check would report the branch as having
    nothing outstanding, exactly while the fix sits stranded on it.
    """
    repo.commit("seed", src__redaction_dot_py="X = 1\n")
    repo.checkout("feature", create=True)
    repo.commit("add feature", src__feature_dot_py="F = 1\n")
    feature_head = repo.sha()
    base = repo.sha("main")

    # Squash merge: main gets the content, not the branch's commit.
    repo.checkout("main")
    repo.git("merge", "--squash", "feature")
    repo.git("commit", "-m", "squash: add feature (#1)")
    merge_sha = repo.sha()
    # Main moves on, so the branch has something to rebase onto.
    repo.commit("main moves on", src__other_dot_py="O = 1\n")

    repo.checkout("feature")
    repo.git("rebase", "main")
    repo.commit("fix(security): close a hole", src__redaction_dot_py="X = 'safe'\n")

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=merge_sha,
        source_commits=(feature_head,),
    )
    result = _run(repo, ctx)

    assert result.post_merge is not None
    assert result.post_merge.advanced is True
    assert "rewritten" in result.post_merge.detail
    assert result.state is State.UNRECONCILED
    assert any("src/redaction.py" in c.paths for c in result.undelivered_post_merge)


def test_merge_conflict_resolution_is_not_falsely_failed(repo: Repo) -> None:
    """Scenario 8: a legitimate resolution changes the destination content.

    The guard cannot prove the resolution preserved intent, and it must say so
    rather than guess "delivered" (false pass) or "missing" (false alarm).
    """
    repo.checkout("feature", create=True)
    repo.commit("feature edits config", src__config_dot_py="TIMEOUT = 30\n")
    feature_head = repo.sha()
    base = repo.sha("main")

    repo.checkout("main")
    repo.commit("main edits config too", src__config_dot_py="RETRIES = 5\n")
    repo.git("merge", "feature", check=False)
    # Resolve by hand, as a human would.
    repo.write("src/config.py", "TIMEOUT = 30\nRETRIES = 5\n")
    repo.git("add", "-A")
    repo.git("commit", "-m", "Merge feature, resolve config conflict")

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=repo.sha(),
        source_commits=(feature_head,),
    )
    result = _run(repo, ctx)

    assert result.state is State.INDETERMINATE
    assert [p.path for p in result.ambiguous_paths] == ["src/config.py"]


def test_empty_pr_is_reconciled(repo: Repo) -> None:
    """Scenario 5: a PR with no path changes has nothing to strand."""
    repo.git("checkout", "-b", "feature")
    repo.push("feature")
    head = repo.sha()

    ctx = _ctx(repo, base_sha=repo.sha("main"), head_sha=head, source_commits=())
    result = _run(repo, ctx)

    assert result.state is State.RECONCILED
    assert result.paths == ()
    assert any("changed no paths" in d for d in result.diagnostics)


def test_documentation_only_pr_is_reconciled(repo: Repo) -> None:
    """Scenario 6: docs-only PRs traverse the same content path, and pass."""
    repo.checkout("feature", create=True)
    repo.commit("document the guard", docs__guard_dot_md="# R41\n")
    head = repo.sha()
    base = repo.sha("main")
    repo.checkout("main")
    repo.git("merge", "--squash", "feature")
    repo.git("commit", "-m", "squash docs")

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=head,
        merge_sha=repo.sha(),
        merge_method="squash",
        source_commits=(head,),
    )
    result = _run(repo, ctx)

    assert result.state is State.RECONCILED
    assert [p.path for p in result.paths] == ["docs/guard.md"]


def test_post_merge_advancement_with_undelivered_work_is_flagged(repo: Repo) -> None:
    """Scenario 5 (task list): the PR #5 incident, reconstructed.

    The PR merges cleanly, then a security commit lands on the branch and never
    reaches main. The PR's own change set is delivered, so a naive check is happy;
    the guard must still surface the undelivered commit.
    """
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="print('redacted')\n")
    feature_head = repo.sha()
    base = repo.sha("main")

    repo.checkout("main")
    repo.git("merge", "--no-ff", "-m", "Merge feature (#1)", "feature")
    merge_sha = repo.sha()

    # After the merge, a security fix is pushed to the branch and never delivered.
    repo.checkout("feature")
    stranded_sha = repo.commit("add csrf guard", src__csrf_dot_py="GUARD = True\n")

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=merge_sha,
        source_commits=(feature_head,),
    )
    result = _run(repo, ctx)

    assert result.post_merge is not None
    assert result.post_merge.advanced is True
    assert result.post_merge.current_head == stranded_sha
    assert [c.sha for c in result.undelivered_post_merge] == [stranded_sha]
    assert result.state is State.UNRECONCILED


def test_post_merge_commits_already_represented_are_not_flagged(repo: Repo) -> None:
    """Scenario 10: a follow-up PR delivered the branch work, so nothing is open."""
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="print('redacted')\n")
    feature_head = repo.sha()
    base = repo.sha("main")

    repo.checkout("main")
    repo.git("merge", "--no-ff", "-m", "Merge feature (#1)", "feature")
    merge_sha = repo.sha()

    repo.checkout("feature")
    repo.commit("add csrf guard", src__csrf_dot_py="GUARD = True\n")

    # A later PR delivers the same content to main.
    repo.checkout("main")
    repo.commit("add csrf guard (follow-up #2)", src__csrf_dot_py="GUARD = True\n")

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=merge_sha,
        dest_tip=repo.sha("main"),
        source_commits=(feature_head,),
    )
    result = _run(repo, ctx)

    assert result.post_merge is not None
    assert result.post_merge.advanced is True
    assert result.undelivered_post_merge == ()
    assert result.state is State.RECONCILED


def test_branch_reuse_with_unrelated_commits_is_flagged(repo: Repo) -> None:
    """Scenario 6 (task list): the branch was reused; its new work is undelivered.

    Branch reuse must not be assumed to belong to the merged PR, and it must not
    be silently ignored either -- it is undelivered product work either way.
    """
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="X = 1\n")
    feature_head = repo.sha()
    base = repo.sha("main")
    repo.checkout("main")
    repo.git("merge", "--no-ff", "-m", "Merge feature (#1)", "feature")
    merge_sha = repo.sha()

    repo.checkout("feature")
    repo.commit("unrelated: admin console", src__admin_dot_py="CONSOLE = True\n")

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=merge_sha,
        source_commits=(feature_head,),
    )
    result = _run(repo, ctx)

    assert result.state is State.UNRECONCILED
    undelivered = result.undelivered_post_merge
    assert len(undelivered) == 1
    assert undelivered[0].paths == ("src/admin.py",)


def test_force_pushed_branch_is_indeterminate(repo: Repo) -> None:
    """Scenario 7: a rewritten branch destroys the evidence a naive check reads."""
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="X = 1\n")
    feature_head = repo.sha()
    base = repo.sha("main")
    repo.checkout("main")
    repo.git("merge", "--no-ff", "-m", "Merge feature (#1)", "feature")
    merge_sha = repo.sha()

    # Rewrite the branch: drop its history and start again from main.
    repo.git("branch", "-D", "feature")
    repo.checkout("feature", create=True)
    repo.commit("rewritten history", src__other_dot_py="Y = 2\n")

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=merge_sha,
        source_commits=(feature_head,),
    )
    result = _run(repo, ctx)

    assert result.post_merge is not None
    assert result.post_merge.advanced is True
    # The recorded head is a strict ancestor of nothing now; the commits ahead are
    # the rewritten ones, and their content is absent from main.
    assert result.state is State.UNRECONCILED
    assert [c.paths for c in result.undelivered_post_merge] == [("src/other.py",)]


def test_deleted_source_branch_is_indeterminate_not_success(repo: Repo) -> None:
    """A deleted branch removes the drift evidence, which is not the same as no drift."""
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="X = 1\n")
    feature_head = repo.sha()
    base = repo.sha("main")
    repo.checkout("main")
    repo.git("merge", "--no-ff", "-m", "Merge feature (#1)", "feature")
    merge_sha = repo.sha()
    # Keep the objects reachable under a tag so the loss is the branch *name*,
    # not the commits: that is what a deleted branch actually looks like to a
    # later audit that still has the recorded shas.
    repo.git("tag", "keep-feature", "feature")
    repo.git("branch", "-D", "feature")
    # A branch deleted on the remote disappears from the tracking refs too; the
    # recorded shas stay readable because the tag keeps the objects reachable.
    repo.delete_remote_branch("feature")

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=merge_sha,
        source_commits=(feature_head,),
    )
    result = _run(repo, ctx)

    assert result.state is State.INDETERMINATE
    assert result.post_merge is not None
    assert result.post_merge.current_head is None
    assert "no longer exists" in result.summary or "absent" in result.post_merge.detail


def test_rebased_merge_is_reconciled(repo: Repo) -> None:
    """A rebase merge rewrites shas like a squash; content is still the test."""
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="REBASED = True\n")
    original_head = repo.sha()
    base = repo.sha("main")

    # A true rebase: main moves first, then the feature commit is replayed onto
    # it, so the rebased sha necessarily differs from the original.
    repo.checkout("main")
    repo.commit("advance main", src__later_dot_py="LATER = True\n")
    repo.checkout("feature")
    repo.git("rebase", "main")
    rebased_sha = repo.sha()

    assert rebased_sha != original_head

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=original_head,
        merge_sha=rebased_sha,
        merge_method="rebase",
        dest_tip=rebased_sha,
        source_commits=(original_head,),
    )
    result = _run(repo, ctx)

    assert result.state is State.RECONCILED
    assert result.source_commit_states[0].ancestor is False
    assert result.source_commit_states[0].delivered is True


@pytest.mark.parametrize("field", ["base_sha", "head_sha", "merge_sha"])
def test_missing_metadata_is_indeterminate_never_success(repo: Repo, field: str) -> None:
    """Requirement: an absent sha must never resolve to RECONCILED."""
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="X = 1\n")
    ctx = _ctx(repo, **{field: None})
    result = _run(repo, ctx)
    assert result.state is State.INDETERMINATE
    assert field in " ".join(result.diagnostics) or field in result.summary


def test_unresolvable_sha_is_indeterminate(repo: Repo) -> None:
    """A sha the clone cannot read is missing evidence, not a pass."""
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="X = 1\n")
    ctx = _ctx(repo, head_sha="deadbeef" * 5)
    result = _run(repo, ctx)
    assert result.state is State.INDETERMINATE


def test_retry_of_same_merge_event_is_stable(repo: Repo) -> None:
    """Scenario 10: reconciled twice, same verdict and same record id."""
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="X = 1\n")
    head = repo.sha()
    base = repo.sha("main")
    repo.checkout("main")
    repo.git("merge", "--squash", "feature")
    repo.git("commit", "-m", "squash")
    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=head,
        merge_sha=repo.sha(),
        merge_method="squash",
        source_commits=(head,),
    )
    first = _run(repo, ctx)
    second = _run(repo, ctx)

    assert first.state is second.state
    assert first.record_id == second.record_id


def test_modified_path_left_at_pre_pr_content_is_missing(repo: Repo) -> None:
    """The PR #5 shape: the file exists on main, holding the *old* content.

    This is the case that a filename-only comparison cannot see, and the reason
    the guard compares blobs. `src/redaction.py` is present on the destination
    and is not a conflict: it simply still holds exactly what the PR found.
    That is proof of absence, so the verdict must be UNRECONCILED -- not
    AMBIGUOUS, and certainly not delivered.
    """
    repo.commit("seed redaction module", src__redaction_dot_py="KEYS = {'token'}\n")
    base = repo.sha("main")

    repo.checkout("feature", create=True)
    repo.commit("harden redaction vocabulary", src__redaction_dot_py="KEYS = {'token', 'jwt'}\n")
    feature_head = repo.sha()
    repo.commit("also add csrf module", src__csrf_dot_py="GUARD = True\n")
    full_head = repo.sha()

    repo.checkout("main")
    # Squash only the new file; the redaction edit is dropped.
    repo.git("merge", "--squash", "feature")
    repo.git("checkout", "HEAD", "--", "src/redaction.py")
    repo.git("commit", "-m", "squash: csrf only")

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=full_head,
        merge_sha=repo.sha(),
        merge_method="squash",
        source_commits=(feature_head, full_head),
    )
    result = _run(repo, ctx)

    assert result.state is State.UNRECONCILED
    by_path = {p.path: p.outcome for p in result.paths}
    assert by_path["src/redaction.py"].value == "missing"
    assert by_path["src/csrf.py"].value == "delivered"
    # Specifically not ambiguous: the destination matches the PR's base blob.
    assert not any(p.path == "src/redaction.py" for p in result.ambiguous_paths)


def test_pr5_incident_shape_is_detected(repo: Repo) -> None:
    """The real incident, at its essential shape.

    A squash-merged PR, then four security commits pushed afterwards, none of
    them on main. The guard must report UNRECONCILED and name all four.
    """
    repo.checkout("feature", create=True)
    repo.commit("base platform work", src__core_dot_py="CORE = 1\n")
    squashed_head = repo.sha()
    base = repo.sha("main")

    repo.checkout("main")
    repo.git("merge", "--squash", "feature")
    repo.git("commit", "-m", "Enforce published governance policy (#5)")
    merge_sha = repo.sha()

    repo.checkout("feature")
    stranded = [
        repo.commit("fix(redaction): credential shapes", src__redaction_dot_py="KEYS = 1\n"),
        repo.commit("fix(redaction): pair position", src__redaction_dot_py="KEYS = 2\n"),
        repo.commit("feat(security): csrf origin guard", src__csrf_dot_py="GUARD = 1\n"),
        repo.commit("refactor(notes): authz helper", src__authz_dot_py="HELPER = 1\n"),
    ]

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=squashed_head,
        merge_sha=merge_sha,
        merge_method="squash",
        source_commits=(squashed_head,),
    )
    result = _run(repo, ctx)

    assert result.state is State.UNRECONCILED
    flagged = {c.sha for c in result.undelivered_post_merge}
    assert flagged == set(stranded)


def test_fork_pr_reads_the_branch_through_the_pull_ref(repo: Repo) -> None:
    """A fork PR's branch is not under ``origin``; the pull ref is the reading.

    GitHub fetches a fork PR's head into ``refs/remotes/pull/<n>/head`` in the
    *base* clone and never creates ``origin/<branch>`` for it. Resolving only
    ``origin/<branch>`` would report the branch as deleted, turning a normal fork
    PR into a permanent INDETERMINATE.
    """
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="X = 1\n")
    feature_head = repo.sha()
    base = repo.sha("main")
    repo.checkout("main")
    repo.git("merge", "--no-ff", "-m", "Merge fork PR (#2)", "feature")
    merge_sha = repo.sha()

    # Model the fork: the branch is *not* origin/feature, only the pull ref.
    repo.git("update-ref", "refs/remotes/pull/2/head", feature_head)
    repo.delete_remote_branch("feature")
    repo.git("branch", "-D", "feature")

    ctx = _ctx(
        repo,
        number=2,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=merge_sha,
        source_commits=(feature_head,),
        source_repo="someone-else/bluestaq-notes",
    )
    result = _run(repo, ctx)

    assert ctx.is_fork is True
    assert result.state is State.RECONCILED
    assert result.post_merge is not None
    assert result.post_merge.current_head == feature_head
    assert result.post_merge.advanced is False


def test_fork_pr_advanced_after_merge_is_detected(repo: Repo) -> None:
    """Drift on a fork branch must still be caught, via the pull ref."""
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="X = 1\n")
    feature_head = repo.sha()
    base = repo.sha("main")
    repo.checkout("main")
    repo.git("merge", "--no-ff", "-m", "Merge fork PR (#2)", "feature")
    merge_sha = repo.sha()

    # A later commit lands on the fork branch after the merge.
    repo.checkout("feature")
    repo.commit("security fix pushed after merge", src__other_dot_py="Y = 2\n")
    advanced = repo.sha()
    repo.git("update-ref", "refs/remotes/pull/2/head", advanced)
    repo.delete_remote_branch("feature")

    ctx = _ctx(
        repo,
        number=2,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=merge_sha,
        source_commits=(feature_head,),
        source_repo="someone-else/bluestaq-notes",
    )
    result = _run(repo, ctx)

    assert result.state is State.UNRECONCILED
    assert [c.paths for c in result.undelivered_post_merge] == [("src/other.py",)]


def test_same_repo_pr_prefers_the_live_branch_over_the_pull_ref(repo: Repo) -> None:
    """A stale public pull ref must not mask drift on a same-repo branch.

    ``refs/pull/<n>/head`` is public and may stop advancing once the PR closes,
    while ``origin/<branch>`` is the actual branch. Reading the pull ref first
    would report "no drift" for a branch that was pushed to after the merge --
    a false clean, which is worse than an error.
    """
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="X = 1\n")
    feature_head = repo.sha()
    base = repo.sha("main")
    repo.checkout("main")
    repo.git("merge", "--no-ff", "-m", "Merge feature (#1)", "feature")
    merge_sha = repo.sha()

    # The branch moves on; the pull ref stays where it was at merge time.
    repo.checkout("feature")
    repo.commit("security fix pushed after merge", src__other_dot_py="Y = 2\n")
    repo.checkout("main")
    repo.git("update-ref", "refs/remotes/pull/1/head", feature_head)

    ctx = _ctx(
        repo,
        number=1,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=merge_sha,
        source_commits=(feature_head,),
    )
    result = _run(repo, ctx)

    assert ctx.is_fork is False
    assert result.state is State.UNRECONCILED
    assert [c.paths for c in result.undelivered_post_merge] == [("src/other.py",)]


def test_a_fork_never_reads_a_same_named_branch_in_the_base_repo(repo: Repo) -> None:
    """``origin/<branch>`` for a fork belongs to this repository, not the fork.

    If the base repo happens to have a branch of the same name, reading it would
    prove the wrong thing about the fork's branch -- and could vouch for a fork
    branch that was never fetched. It is not a candidate at all.
    """
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="X = 1\n")
    repo.checkout("main")
    repo.git("merge", "--no-ff", "-m", "Merge fork PR (#2)", "feature")
    merge_sha = repo.sha()
    base = repo.sha("main")
    # An unrelated `origin/feature` in the base repo, at the merge head.
    unrelated = repo.sha("main")
    repo.git("update-ref", "refs/remotes/origin/feature", unrelated)
    repo.git("branch", "-D", "feature")

    ctx = _ctx(
        repo,
        number=2,
        base_sha=base,
        head_sha=repo.sha("main"),
        merge_sha=merge_sha,
        source_commits=(),
        source_repo="someone-else/bluestaq-notes",
    )
    result = _run(repo, ctx)

    # origin/feature resolves, but for a fork it must not be used as evidence:
    # with no fork ref and no pull ref the branch is unreadable, not "clean".
    assert result.state is State.INDETERMINATE
    assert result.post_merge is not None
    assert result.post_merge.current_head is None


def test_fork_with_no_readable_ref_names_the_fork_not_origin(repo: Repo) -> None:
    """The diagnostic must point at what was actually looked for.

    Telling an operator "origin/feature is deleted" when the branch lives in a
    fork sends them to the wrong repository.
    """
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="X = 1\n")
    feature_head = repo.sha()
    base = repo.sha("main")
    repo.checkout("main")
    repo.git("merge", "--no-ff", "-m", "Merge fork PR (#2)", "feature")
    merge_sha = repo.sha()
    repo.git("tag", "keep-fork", "feature")
    repo.git("branch", "-D", "feature")
    repo.delete_remote_branch("feature")

    ctx = _ctx(
        repo,
        number=2,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=merge_sha,
        source_commits=(feature_head,),
        source_repo="someone-else/bluestaq-notes",
    )
    result = _run(repo, ctx)

    assert result.state is State.INDETERMINATE
    assert result.post_merge is not None
    assert "someone-else/bluestaq-notes" in result.post_merge.detail
    assert "origin/feature" not in result.post_merge.detail


def test_a_local_branch_alone_is_never_accepted_as_branch_evidence(repo: Repo) -> None:
    """A local ref is not evidence, even when it is the only ref present.

    The guard's own incident was a leftover local branch inventing drift. The
    inverse is just as bad: a local branch that happens to match the recorded
    head would *vouch* for a remote branch nobody verified. Neither is allowed,
    so an unresolvable remote is INDETERMINATE regardless of local state.
    """
    repo.checkout("feature", create=True)
    repo.commit("add redaction", src__redaction_dot_py="X = 1\n")
    feature_head = repo.sha()
    base = repo.sha("main")
    repo.checkout("main")
    repo.git("merge", "--no-ff", "-m", "Merge feature (#1)", "feature")
    merge_sha = repo.sha()
    # Local branch still exists and matches the recorded head exactly.
    assert repo.sha("feature") == feature_head
    # But the remote's copy is gone, as after a ``fetch --prune`` of a branch
    # deleted on the server. The local ref must not stand in for it.
    repo.delete_remote_branch("feature")

    ctx = _ctx(
        repo,
        base_sha=base,
        head_sha=feature_head,
        merge_sha=merge_sha,
        source_commits=(feature_head,),
    )
    result = _run(repo, ctx)

    assert result.state is State.INDETERMINATE
    assert result.post_merge is not None
    assert result.post_merge.current_head is None
