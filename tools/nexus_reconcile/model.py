"""Domain model for merge reconciliation (risk R41).

The state set is deliberately three, not two. A guard that can only report
"fine" or "broken" must guess whenever it cannot prove either, and it will
guess "fine" -- which is precisely the failure R41 exists to stop. A squash
merge produces a destination commit that is not a descendant of any source
commit, so `merge-base --is-ancestor` says "not delivered" about work that was
delivered perfectly. The inverse guess, "assume a squash delivered everything",
is what let four security slices vanish from `main` behind a green CI run.

So the result of the algorithm is one of:

- :attr:`State.RECONCILED` -- the PR's intended change set is *demonstrably*
  present on the destination branch, path by path and blob by blob.
- :attr:`State.UNRECONCILED` -- at least one intended change is provably absent
  (the destination still holds the pre-PR content for a path the PR changed).
- :attr:`State.INDETERMINATE` -- delivery cannot be proven either way: missing
  metadata, ambiguous content, or a conflict resolution that outran the PR.

Only RECONCILED passes. ``INDETERMINATE`` fails enforcement, because "we do not
know" and "it is fine" are different answers and only one of them is true.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from enum import StrEnum

GUARD_VERSION = "nexus-reconcile/1.0.0"

# Provenance of the source-commit list. The distinction is the whole point of
# requirement 7.1: evidence captured from the merge event describes the branch
# as it was *then*, while a list rebuilt from a clone later describes it as it is
# *now*. Reporting the second as the first is a fabricated claim, and it is
# exactly how a reconstructed list would silently become "merge-time evidence".
EVIDENCE_CAPTURED = "captured"
EVIDENCE_DERIVED = "derived"

ZERO_SHA = "0" * 40


class State(StrEnum):
    """The three reconciliation states. Only ``RECONCILED`` may pass a gate."""

    RECONCILED = "RECONCILED"
    UNRECONCILED = "UNRECONCILED"
    INDETERMINATE = "INDETERMINATE"

    @property
    def passes(self) -> bool:
        """Whether this state satisfies the enforcement gate."""
        return self is State.RECONCILED


class ChangeKind(StrEnum):
    """How a path changed between a base and a head revision."""

    ADDED = "added"
    MODIFIED = "modified"
    DELETED = "deleted"


class Outcome(StrEnum):
    """The per-path verdict, which is finer grained than the overall state."""

    DELIVERED = "delivered"
    DELIVERED_LATER = "delivered_later"
    RESOLVED_AT_MERGE = "resolved_at_merge"
    MISSING = "missing"
    AMBIGUOUS = "ambiguous"
    UNVERIFIABLE = "unverifiable"


@dataclass(frozen=True)
class PathChange:
    """One entry of a diff, identified by blob rather than by filename.

    Blob identity is the point: a filename can exist on the destination while
    the intended change inside it is absent. The security slices stranded by
    PR #5 lived in files that *did* exist on ``main`` -- they simply held the
    old content. Comparing names would have called that delivered.
    """

    path: str
    kind: ChangeKind
    base_blob: str | None
    head_blob: str | None


@dataclass(frozen=True)
class PathVerification:
    """The verdict for one path of the PR's change set."""

    path: str
    kind: ChangeKind
    outcome: Outcome
    detail: str = ""


@dataclass(frozen=True)
class SourceCommitState:
    """Reconciliation of one commit that was on the source branch at merge time.

    ``ancestor`` answers a different question from ``delivered``. For a squash
    merge every source commit has ``ancestor=False`` and ``delivered=True`` at
    the same time, and reporting only the first is what made the original
    incident look like total failure or total success depending on who looked.
    """

    sha: str
    subject: str
    ancestor: bool
    delivered: bool | None
    detail: str = ""


@dataclass(frozen=True)
class PostMergeCommit:
    """A commit that reached the source branch after the PR was merged."""

    sha: str
    subject: str
    represented: bool
    paths: tuple[str, ...] = ()


@dataclass(frozen=True)
class PostMergeStatus:
    """Whether the source branch advanced past the recorded merge head.

    Captured rather than inferred from the live branch: the branch is mutable
    and may be force-pushed, rebased or deleted, so the evidence has to survive
    it (requirement 7.1).
    """

    advanced: bool
    recorded_head: str | None
    current_head: str | None
    commits: tuple[PostMergeCommit, ...] = ()
    detail: str = ""


@dataclass(frozen=True)
class PRContext:
    """Immutable merge-time evidence for one pull request.

    Every field that can be ``None`` is genuinely optional in the GitHub API or
    in a hand-built invocation, and ``None`` must never be read as "nothing to
    deliver". The reconciler converts incomplete context into INDETERMINATE.
    """

    repo: str
    number: int
    url: str
    title: str
    source_branch: str
    dest_branch: str
    base_sha: str | None
    head_sha: str | None
    merge_sha: str | None
    merge_method: str
    merged_at: str | None = None
    source_commits: tuple[str, ...] = ()
    dest_tip: str | None = None
    # ``owner/name`` of the repository the source branch lives in. Empty means
    # "same repository as ``repo``", which is the ordinary case. A fork PR keeps
    # its branch in a different repository, so a base-repo ref cannot describe
    # it and the drift evidence has to be fetched from the fork. Recorded rather
    # than inferred: guessing "same repo" for a fork would read a missing branch
    # as a deleted one.
    source_repo: str = ""
    # Where ``source_commits`` came from. ``EVIDENCE_CAPTURED`` means the list was
    # supplied by the merge event, so it is what the branch held *at merge time*.
    # ``EVIDENCE_DERIVED`` means it was reconstructed later from a clone, so it
    # describes the branch as it is *now* -- which is a weaker claim and must not
    # be reported as merge-time evidence. Empty means unknown (old records).
    source_commits_origin: str = ""

    @property
    def is_fork(self) -> bool:
        """Whether the source branch lives outside the destination repository."""
        return bool(self.source_repo) and self.source_repo != self.repo

    @property
    def missing_metadata(self) -> tuple[str, ...]:
        """The metadata fields whose absence makes reconciliation unprovable."""
        required = {
            "base_sha": self.base_sha,
            "head_sha": self.head_sha,
            "merge_sha": self.merge_sha,
        }
        return tuple(name for name, value in required.items() if not value)

    @property
    def resolved_dest_tip(self) -> str | None:
        """The destination revision to test later delivery against.

        This is the *current* destination tip, used only to ask whether work
        pushed after a merge eventually landed. It is deliberately not the
        revision delivery is proven against -- that is ``merge_sha``. See
        :func:`nexus_reconcile.reconcile.reconcile` for why the distinction
        matters.
        """
        return self.dest_tip or self.merge_sha


@dataclass(frozen=True)
class ReconciliationResult:
    """The complete, ledgerable outcome of reconciling one PR."""

    context: PRContext
    state: State
    strategy: str
    summary: str
    paths: tuple[PathVerification, ...] = ()
    source_commit_states: tuple[SourceCommitState, ...] = ()
    post_merge: PostMergeStatus | None = None
    diagnostics: tuple[str, ...] = ()
    guard_version: str = GUARD_VERSION
    reconciled_at: str = ""
    extra: dict[str, str] = field(default_factory=dict)

    @property
    def record_id(self) -> str:
        """A stable idempotency key for this verdict.

        Derived from *what was judged*, not from when. Re-running the guard on
        an unchanged merge therefore produces the same id and the ledger treats
        it as a duplicate rather than appending a second, competing record.
        Re-running it after the destination or the branch moved produces a
        different id, because the judgement genuinely changed.
        """
        ctx = self.context
        material = "\x1f".join(
            [
                self.guard_version,
                self.strategy,
                self.state.value,
                ctx.repo,
                str(ctx.number),
                ctx.merge_sha or "",
                ctx.head_sha or "",
                ctx.dest_tip or "",
                str(len(self.paths)),
                *sorted(f"{v.path}:{v.outcome.value}" for v in self.paths),
                *sorted(f"{c.sha}:{c.delivered}" for c in self.source_commit_states),
                "" if self.post_merge is None else str(self.post_merge.current_head),
            ]
        )
        return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]

    @property
    def missing_paths(self) -> tuple[PathVerification, ...]:
        """Paths proven absent from the destination."""
        return tuple(p for p in self.paths if p.outcome is Outcome.MISSING)

    @property
    def ambiguous_paths(self) -> tuple[PathVerification, ...]:
        """Paths whose delivery cannot be proven either way."""
        return tuple(
            p for p in self.paths if p.outcome in (Outcome.AMBIGUOUS, Outcome.UNVERIFIABLE)
        )

    @property
    def undelivered_post_merge(self) -> tuple[PostMergeCommit, ...]:
        """Post-merge commits whose changes are absent from the destination."""
        if self.post_merge is None:
            return ()
        return tuple(c for c in self.post_merge.commits if not c.represented)
