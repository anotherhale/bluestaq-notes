"""The reconciliation algorithm: pure, deterministic, and evidence-based.

The question this answers is *"is the PR's intended change actually on the
destination branch?"* -- not *"does the source commit appear in its history?"*.
Those are different questions, and the difference is the whole incident: a
squash merge makes the second question answer "no" for work that was delivered
perfectly, which trains people to stop asking it.

The method is blob-level, path by path:

1. Compute the PR's change set: ``diff(base_sha, head_sha)``. This is the
   *intention*, captured from immutable commit ids, so it does not depend on the
   source branch surviving.
2. For each changed path, read the destination's blob at the same path.
3. Decide whether the destination *contains the intended content*.

Step 3 is the subtle part, and it is why a simpler method fails. Three cases
must be told apart, and only the blob comparison can tell them apart:

* The destination blob equals the PR's head blob -- delivered. True for squash,
  merge-commit and rebase alike.
* The destination blob still equals the PR's *base* blob -- the path was left
  exactly as the PR found it. That is proof of absence, not an absence of proof,
  and it is what the four stranded security slices looked like on ``main``.
* The destination blob is neither -- someone else changed the file after the PR.
  This may be a legitimate conflict resolution or a later revert, and the guard
  cannot know which. That is ``AMBIGUOUS``, handled as INDETERMINATE, and it is
  the case that must never be silently rounded to "delivered".

A guard that collapses case 2 into case 3, or case 3 into case 1, passes on the
incident it was written for. The tests pin each case separately.
"""

from __future__ import annotations

from datetime import UTC, datetime

from .gitinspect import GitInspector
from .model import (
    ChangeKind,
    Outcome,
    PathChange,
    PathVerification,
    PostMergeCommit,
    PostMergeStatus,
    PRContext,
    ReconciliationResult,
    SourceCommitState,
    State,
)

STRATEGY_BLOB = "blob-delivery/v1"
STRATEGY_DEFERRED = "deferred-to-post-merge/v1"


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _classify_path(
    change: PathChange,
    dest_blob: str | None,
    dest_tip_label: str,
) -> PathVerification:
    """Decide one path's fate from its base, head and destination blobs."""
    intended = change.head_blob

    if change.kind is ChangeKind.DELETED:
        if dest_blob is None:
            return PathVerification(
                path=change.path,
                kind=change.kind,
                outcome=Outcome.DELIVERED,
                detail="deleted on the PR and absent on the destination",
            )
        if dest_blob == change.base_blob:
            return PathVerification(
                path=change.path,
                kind=change.kind,
                outcome=Outcome.MISSING,
                detail=f"PR deleted this path; {dest_tip_label} still has the pre-PR blob",
            )
        return PathVerification(
            path=change.path,
            kind=change.kind,
            outcome=Outcome.AMBIGUOUS,
            detail="PR deleted this path; the destination has unrelated content",
        )

    if dest_blob is not None and dest_blob == intended:
        return PathVerification(
            path=change.path,
            kind=change.kind,
            outcome=Outcome.DELIVERED,
            detail="destination blob equals the PR's intended blob",
        )

    if dest_blob is None:
        if change.kind is ChangeKind.ADDED:
            return PathVerification(
                path=change.path,
                kind=change.kind,
                outcome=Outcome.MISSING,
                detail=f"PR added this path; it is absent from {dest_tip_label}",
            )
        return PathVerification(
            path=change.path,
            kind=change.kind,
            outcome=Outcome.MISSING,
            detail=f"PR modified this path; it is absent from {dest_tip_label}",
        )

    if change.base_blob is not None and dest_blob == change.base_blob:
        return PathVerification(
            path=change.path,
            kind=change.kind,
            outcome=Outcome.MISSING,
            detail=f"{dest_tip_label} still holds the pre-PR blob",
        )

    return PathVerification(
        path=change.path,
        kind=change.kind,
        outcome=Outcome.AMBIGUOUS,
        detail="destination content differs from both the PR base and its head "
        "(conflict resolution, later change, or revert) -- cannot prove delivery",
    )


def _reconcile_source_commits(
    git: GitInspector,
    context: PRContext,
    dest_tip: str,
    intended: tuple[PathChange, ...],
    path_outcomes: dict[str, Outcome],
) -> tuple[SourceCommitState, ...]:
    """Classify each commit that was on the source branch at merge time.

    Ancestry and delivery are reported separately because for a squash merge
    they disagree, and a report that shows only one of them is misleading in
    both directions.

    Delivery is judged with the *path verdict*, not by matching the commit's own
    blob. An intermediate commit inside a 219-commit squash can never hold the
    same blob as the destination's final file, so a blob-equality test marks
    every one of them undelivered -- 219 findings for one healthy PR, and a
    ledger that grows by 73 KB per large merge. The question worth asking is
    narrower: did any path this commit touched *vanish* (its destination content
    still equals the PR base, or it is absent)? If not, the commit's work is
    carried by whatever landed.
    """
    intended_outcomes = {change.path: change.head_blob for change in intended}

    states: list[SourceCommitState] = []
    for sha in context.source_commits:
        ancestor = git.is_ancestor(sha, dest_tip)
        if ancestor:
            states.append(
                SourceCommitState(
                    sha=sha,
                    subject=git.subject(sha),
                    ancestor=True,
                    delivered=True,
                    detail="reachable from the destination (ordinary history)",
                )
            )
            continue

        own = git.changed_paths(sha)
        if not own:
            states.append(
                SourceCommitState(
                    sha=sha,
                    subject=git.subject(sha),
                    ancestor=False,
                    delivered=None,
                    detail="no paths readable for this commit; delivery unprovable",
                )
            )
            continue

        delivered = True
        unresolved: list[str] = []
        for change in own:
            if change.path not in intended_outcomes:
                continue
            # Only paths whose work is *absent* count against the commit. A path
            # that landed with different final content (a later edit, a
            # superseding commit in the same squash) is not a loss.
            if path_outcomes.get(change.path) is Outcome.MISSING:
                delivered = False
                unresolved.append(change.path)
        if delivered:
            detail = "not an ancestor (expected for squash/rebase), but no path it touched "
            detail += "is missing from the destination"
        else:
            detail = "changed paths whose content is not on the destination: " + ", ".join(
                sorted(unresolved)
            )
        states.append(
            SourceCommitState(
                sha=sha,
                subject=git.subject(sha),
                ancestor=False,
                delivered=delivered,
                detail=detail,
            )
        )
    return tuple(states)


def _candidate_refs(context: PRContext) -> tuple[str, ...]:
    """Where the source branch's *remote* copy can be found, most specific first.

    Only remote refs are candidates. A local branch is never evidence about what
    a merged branch did: this repository's own audit had a leftover local
    ``feat/rich-demo-data`` pointing at an unrelated checkpoint while the remote
    branch still pointed at its merge head, and reading the local ref invented
    three post-merge commits that did not exist.

    Ordering matters, and it is not the same for the two cases:

    * **Same-repo** -- ``refs/remotes/origin/<branch>`` is the live branch and is
      read first, because detecting a post-merge push is the point. The pull ref
      is only a fallback, since GitHub may not advance it after the merge, and a
      stale reading here would silently report "no drift".
    * **Fork** -- the branch is not in the base repository at all, so
      ``origin/<branch>`` is never consulted; a same-named branch there belongs
      to someone else and would be read as if it were the contributor's. GitHub
      mirrors the PR head into ``refs/remotes/pull/<n>/head`` in the base clone,
      and that is the fallback when the fork is not configured as a remote.
    """
    branch = context.source_branch
    if not branch:
        return ()
    pull_ref = f"refs/remotes/pull/{context.number}/head"
    if context.is_fork:
        fork_owner = context.source_repo.split("/", 1)[0]
        return (f"refs/remotes/{fork_owner}/{branch}", pull_ref)
    return (f"refs/remotes/origin/{branch}", pull_ref)


def _resolve_source_branch(git: GitInspector, context: PRContext) -> str | None:
    """Resolve the source branch to a commit, or ``None`` when unreadable.

    ``None`` is not "no drift": the caller turns it into INDETERMINATE, because a
    branch that cannot be read is exactly where stranded work hides.
    """
    for candidate in _candidate_refs(context):
        resolved = git.resolve(candidate)
        if resolved is not None:
            return resolved
    return None


PRODUCT_PREFIXES = (
    "src/",
    "tests/",
    "migrations/",
    "tools/",
    "frontend/src/",
    "frontend/docker/",
    "docker/",
)
PRODUCT_FILES = (
    "alembic.ini",
    "pyproject.toml",
    "Dockerfile",
    "docker-compose.yml",
)


def _is_product_path(path: str) -> bool:
    """Whether a path carries product behaviour rather than prose.

    Used only to grade *post-merge* drift. A PR's own change set is judged on
    every path it touched, docs included -- a documentation-only PR must
    reconcile like any other. Drift is different: a branch that keeps receiving
    NEXUS notes after its PR merges is not stranding product work, and treating
    it as a gate failure would drown the real signal. In this repository's own
    history every post-merge docs commit was superseded by later runs, while the
    four security commits were the only thing that mattered.
    """
    return path.startswith(PRODUCT_PREFIXES) or path in PRODUCT_FILES


def _post_merge_status(
    git: GitInspector,
    context: PRContext,
    dest_tip: str,
) -> PostMergeStatus:
    """Compare the immutable merge head against the source branch as it is now.

    The branch may have been deleted, force-pushed or reused. Deletion and
    divergence are reported as INDETERMINATE-worthy detail rather than as
    "nothing to see", because a rewritten branch is exactly where a stranded
    change can hide: the commits are gone from the branch, so a naive check
    finds nothing wrong.

    Drift is measured on the *net* delta between the merge head and the branch
    tip, not commit by commit. A branch with three docs commits in a row ends
    with the third's content; the first two were superseded, and judging them
    individually would report two phantom losses for every real one.
    """
    recorded = context.head_sha
    current = _resolve_source_branch(git, context)

    if recorded is None:
        return PostMergeStatus(
            advanced=False,
            recorded_head=None,
            current_head=current,
            detail="no recorded merge head; branch advancement cannot be judged",
        )
    if current is None:
        where = (
            f"the fork {context.source_repo}"
            if context.is_fork
            else f"origin/{context.source_branch}"
        )
        return PostMergeStatus(
            advanced=False,
            recorded_head=recorded,
            current_head=None,
            detail=f"source branch is unreadable at {where} (deleted, renamed, or never "
            "fetched); post-merge drift cannot be judged from the branch",
        )
    if current == recorded:
        return PostMergeStatus(
            advanced=False,
            recorded_head=recorded,
            current_head=current,
            detail="source branch still points at the merge head it had when the PR merged",
        )

    new_commits = git.commits_between(recorded, current)
    # A rebase or force-push makes the recorded head non-ancestral. Then "which
    # commits came after the merge" is not answerable from ancestry at all -- the
    # range would include the destination's own commits, which the branch merely
    # inherited by rebasing onto it. Only the *net content* question survives a
    # rewrite, so that is the only one asked.
    rewritten = not git.is_ancestor(recorded, current)
    if not new_commits or rewritten:
        net = git.diff(recorded, current)
        net_blobs = git.blobs_at(dest_tip, tuple(c.path for c in net)) if net else {}
        stranded = sorted(
            change.path
            for change in net
            if _is_product_path(change.path) and net_blobs.get(change.path) != change.head_blob
        )
        detail = "source branch history was rewritten after the merge (rebase or force-push); " + (
            f"{len(stranded)} product path(s) from the rewritten branch are absent "
            "from the destination"
            if stranded
            else "its net product content is present on the destination"
        )
        return PostMergeStatus(
            advanced=True,
            recorded_head=recorded,
            current_head=current,
            commits=tuple(
                PostMergeCommit(sha=path, subject="", represented=False, paths=(path,))
                for path in stranded
            ),
            detail=detail,
        )

    # The net effect of everything the branch accumulated after the merge.
    net = git.diff(recorded, current)
    net_blobs = git.blobs_at(dest_tip, tuple(c.path for c in net)) if net else {}
    product_paths = tuple(c.path for c in net if _is_product_path(c.path))
    # Exact blob equality at the tip is too strict once the destination has kept
    # moving: a path that landed and was then legitimately edited no longer
    # matches the branch. Its content having *ever* existed on the destination is
    # the precise question -- "did this work arrive at all" -- and it is what
    # tells a superseded edit apart from a change that never landed.
    ever_seen = git.blobs_seen(dest_tip, product_paths) if product_paths else {}
    delivered: dict[str, bool] = {
        change.path: net_blobs.get(change.path) == change.head_blob
        or change.head_blob in ever_seen.get(change.path, frozenset())
        for change in net
    }

    commits: list[PostMergeCommit] = []
    for sha in new_commits:
        own = git.changed_paths(sha)
        paths = tuple(c.path for c in own)
        product = [c.path for c in own if _is_product_path(c.path)]
        # A path with no net change between the merge head and the branch tip is
        # not stranded by definition: whatever the commit did was superseded.
        represented = all(delivered.get(p, True) for p in product) if product else True
        commits.append(
            PostMergeCommit(
                sha=sha,
                subject=git.subject(sha),
                represented=represented,
                paths=paths,
            )
        )

    undelivered_product = sorted(
        path for path in delivered if not delivered[path] and _is_product_path(path)
    )
    if undelivered_product:
        detail = (
            f"source branch advanced by {len(new_commits)} commit(s) after the merge; "
            f"{len(undelivered_product)} product path(s) are still absent from the destination"
        )
    else:
        detail = (
            f"source branch advanced by {len(new_commits)} commit(s) after the merge; "
            "all product changes are represented on the destination"
        )
    return PostMergeStatus(
        advanced=True,
        recorded_head=recorded,
        current_head=current,
        commits=tuple(commits),
        detail=detail,
    )


def reconcile(git: GitInspector, context: PRContext) -> ReconciliationResult:
    """Reconcile one merged PR against its destination branch.

    Deterministic: the same evidence always yields the same verdict and the same
    :attr:`ReconciliationResult.record_id`, which is what makes re-running the
    workflow idempotent instead of duplicating ledger entries.
    """
    diagnostics: list[str] = []

    if context.missing_metadata:
        return ReconciliationResult(
            context=context,
            state=State.INDETERMINATE,
            strategy=STRATEGY_BLOB,
            summary=(
                "Merge metadata is incomplete ("
                + ", ".join(context.missing_metadata)
                + "). Delivery cannot be proven, and an absent sha is not evidence "
                "that nothing was delivered."
            ),
            diagnostics=("INDETERMINATE by policy: missing metadata never resolves to success.",),
            reconciled_at=_now(),
        )

    assert context.base_sha and context.head_sha  # narrowed by missing_metadata
    base = git.resolve(context.base_sha)
    head = git.resolve(context.head_sha)
    merge_rev = git.resolve(context.merge_sha or "")
    dest_tip = git.resolve(context.resolved_dest_tip or "")

    if base is None or head is None:
        absent = []
        if base is None:
            absent.append(f"base_sha {context.base_sha[:12]}")
        if head is None:
            absent.append(f"head_sha {context.head_sha[:12]}")
        return ReconciliationResult(
            context=context,
            state=State.INDETERMINATE,
            strategy=STRATEGY_BLOB,
            summary="Cannot read " + " and ".join(absent) + " from this clone.",
            diagnostics=("INDETERMINATE: referenced commits are not present locally.",),
            reconciled_at=_now(),
        )

    if merge_rev is None:
        return ReconciliationResult(
            context=context,
            state=State.INDETERMINATE,
            strategy=STRATEGY_BLOB,
            summary=f"Cannot resolve the merge commit {(context.merge_sha or '')[:12]}.",
            diagnostics=("INDETERMINATE: the merge commit is not readable in this clone.",),
            reconciled_at=_now(),
        )

    # Delivery is judged against the destination *as merged*, never against
    # today's tip. Comparing an old PR with the current tip turns every file
    # that later changed legitimately into "cannot prove delivery"; on this
    # repository's real history that mislabelled dozens of unrelated paths and
    # would have taught operators to ignore the guard. The current tip has one
    # job -- deciding whether post-merge branch work eventually landed.
    intended = git.diff(base, head)
    delivered_blobs = git.blobs_at(merge_rev, tuple(c.path for c in intended))
    verifications = tuple(
        _classify_path(change, delivered_blobs.get(change.path), "the merge result")
        for change in intended
    )
    path_outcomes = {v.path: v.outcome for v in verifications}
    source_states = _reconcile_source_commits(git, context, merge_rev, intended, path_outcomes)
    post_merge = _post_merge_status(git, context, dest_tip or merge_rev)

    missing = [v for v in verifications if v.outcome is Outcome.MISSING]
    ambiguous = [v for v in verifications if v.outcome in (Outcome.AMBIGUOUS, Outcome.UNVERIFIABLE)]
    undelivered_post = tuple(c for c in post_merge.commits if not c.represented)
    branch_unreadable = post_merge.current_head is None

    if missing:
        state = State.UNRECONCILED
        summary = (
            f"{len(missing)} of {len(verifications)} intended path change(s) are not on "
            f"{context.dest_branch}."
        )
    elif ambiguous:
        state = State.INDETERMINATE
        summary = (
            f"{len(ambiguous)} of {len(verifications)} path change(s) cannot be proven "
            "delivered (content differs from both the PR base and the PR head)."
        )
    elif undelivered_post:
        state = State.UNRECONCILED
        summary = (
            f"The PR's own change set is delivered, but {len(undelivered_post)} commit(s) "
            "pushed to the source branch after the merge are not on "
            f"{context.dest_branch}."
        )
    elif branch_unreadable:
        state = State.INDETERMINATE
        summary = (
            "The PR's change set appears delivered, but the source branch no longer exists, "
            "so post-merge drift cannot be ruled out."
        )
    else:
        state = State.RECONCILED
        summary = (
            f"All {len(verifications)} intended path change(s) are present on "
            f"{context.dest_branch}."
        )

    if not intended:
        diagnostics.append("the PR changed no paths (empty or metadata-only PR)")
    if context.merge_method:
        diagnostics.append(f"merge method recorded as {context.merge_method!r}")
    not_ancestor = [s for s in source_states if not s.ancestor]
    if not_ancestor:
        diagnostics.append(
            f"{len(not_ancestor)} source commit(s) are not ancestors of "
            f"{context.dest_branch}; expected for squash or rebase merges, and judged on "
            "content instead"
        )

    return ReconciliationResult(
        context=context,
        state=state,
        strategy=STRATEGY_BLOB,
        summary=summary,
        paths=verifications,
        source_commit_states=source_states,
        post_merge=post_merge,
        diagnostics=tuple(diagnostics),
        reconciled_at=_now(),
    )
