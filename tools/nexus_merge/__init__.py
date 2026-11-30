"""Did the merge actually land where it was allowed to land?

Issue #11 AC8 requires that NEXUS "safely merge to ``ai-dev`` and verify the
merge". Both halves were performed by hand every cycle: read the PR state, run
``git ls-remote``, compare ``main``. A habit, not a mechanism -- and this
repository has already been bitten by the specific way that habit fails.

The hazard is not "the merge failed". A failed merge is loud. The hazard is a
merge that *succeeded somewhere it was not allowed to*: a PR merged into ``main``
because the base was wrong, or an "integration" that also advanced the release
branch. Nothing in a normal gate looks at that, because the code is correct and
the tests pass; only the destination is wrong.

So verification is a decision over observed refs, and it refuses on exactly the
outcomes that a careless operator would wave through:

``NOT_MERGED``
    The PR is not merged. Nothing to verify, and pretending otherwise would let a
    closed-but-unmerged PR be recorded as delivered.

``WRONG_BASE``
    The PR merged into something other than the integration branch. This is the
    one that matters: a merge into ``main`` is precisely what the mission
    forbids, and it must be reported as a breach rather than as a success.

``RELEASE_MOVED``
    The release branch moved as part of this operation. Even if the PR's own base
    was ``ai-dev``, a ``main`` that advanced means the boundary was crossed by
    something in the same step, and the caller must look before recording
    success.

``VERIFIED``
    Merged into the integration branch, release branch untouched.

There is deliberately no "merged, base looks odd, but probably fine" outcome. The
whole point is that a plausible-looking wrong destination is the failure this
exists to catch.

This module holds no git and no network code: it is a pure decision over strings
and booleans, so every case is cheap to test and cannot pass by accident.
Resolving the refs is the caller's job (``git ls-remote``, never ``rev-parse`` on
a possibly stale ref).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

#: The only branch autonomous work may integrate into. ``main`` is owner-controlled.
INTEGRATION_BRANCH = "ai-dev"

#: The owner's release branch. No agent may merge or push here.
RELEASE_BRANCH = "main"


class MergeOutcome(StrEnum):
    """What verification concluded about one merge."""

    VERIFIED = "VERIFIED"
    NOT_MERGED = "NOT_MERGED"
    WRONG_BASE = "WRONG_BASE"
    RELEASE_MOVED = "RELEASE_MOVED"
    CI_NOT_GREEN = "CI_NOT_GREEN"


class CiState(StrEnum):
    """What was observed about the PR's CI at its head.

    Deliberately three states, not a bool. "I did not look" and "I looked and it was
    red" are different failures with different remedies -- the first is a broken
    gate, the second is a broken build -- and a bool that defaults to ``False``
    would report both as the same thing, so the operator could not tell which they
    were looking at. ``UNKNOWN`` is the default for exactly that reason: a caller
    that never asked GitHub has not observed green, and must not be able to claim
    it by saying nothing.
    """

    UNKNOWN = "UNKNOWN"
    GREEN = "GREEN"
    RED = "RED"


class MergeError(ValueError):
    """A merge record is malformed; it must not be interpreted leniently."""


@dataclass(frozen=True)
class MergeFacts:
    """Everything needed to judge one merge, all of it observable.

    ``release_before``/``release_after`` are full ref values read from the remote
    immediately either side of the merge. They are compared for equality rather
    than for ancestry: any movement at all is a boundary crossing, and an
    ancestor check would treat a fast-forward of ``main`` as "no change".
    """

    pr: int
    merged: bool
    base_branch: str
    integration_before: str
    integration_after: str
    release_before: str
    release_after: str
    #: CI observed at the PR's head. Defaults to ``UNKNOWN`` so that a caller who
    #: never checked cannot pass by omission -- the gate must be told GREEN.
    ci: CiState = CiState.UNKNOWN

    def __post_init__(self) -> None:
        if self.pr <= 0:
            raise MergeError(f"pull request number must be positive, got {self.pr}")
        if not isinstance(self.base_branch, str):
            raise MergeError(
                f"PR #{self.pr} base branch must be a string, got {type(self.base_branch).__name__}"
            )
        if not self.base_branch.strip():
            raise MergeError(f"PR #{self.pr} names no base branch")
        if not isinstance(self.ci, CiState):
            # A bare bool or a stray string here would be silently coerced by an
            # ``==`` comparison later; require the enum so "green" is unambiguous.
            raise MergeError(f"PR #{self.pr} ci must be a CiState, got {type(self.ci).__name__}")
        for name, value in (
            ("integration_before", self.integration_before),
            ("integration_after", self.integration_after),
            ("release_before", self.release_before),
            ("release_after", self.release_after),
        ):
            if not isinstance(value, str):
                raise MergeError(
                    f"PR #{self.pr} {name} must be a string, got {type(value).__name__}"
                )
            if not value.strip():
                # An empty ref is a ref that was never read. Accepting it lets a
                # merge verify against nothing: "" != <sha> reads as "advanced",
                # so an unobserved before-state becomes a VERIFIED merge.
                raise MergeError(f"PR #{self.pr} {name} is empty; the ref was not read")

    @property
    def base_is_integration(self) -> bool:
        return self.base_branch.strip() == INTEGRATION_BRANCH

    @property
    def integration_advanced(self) -> bool:
        return self.integration_before != self.integration_after

    @property
    def release_unchanged(self) -> bool:
        return self.release_before == self.release_after


@dataclass(frozen=True)
class Verdict:
    """The outcome and a reason a caller can print without re-deriving it."""

    outcome: MergeOutcome
    reason: str

    @property
    def is_success(self) -> bool:
        return self.outcome is MergeOutcome.VERIFIED


def verify(facts: MergeFacts) -> Verdict:
    """Judge one merge. Order is deliberate and tested.

    ``NOT_MERGED`` is checked first because every later question is meaningless
    for an unmerged PR -- reporting ``WRONG_BASE`` for a PR that never merged
    would send the caller chasing a destination that was never used.

    ``WRONG_BASE`` is checked before ``RELEASE_MOVED`` so the specific breach (a
    merge *into* main) is named rather than the symptom (main moved).

    ``CI_NOT_GREEN`` is checked last, after the destination questions. This is not
    an accident of ordering: a merge into ``main`` is a boundary breach and must be
    reported as one even if the build was also red, or the operator fixes the build
    and believes the destination was fine. CI is the weakest of these signals -- the
    code is correct and it arrived in the right place -- so it is reported only once
    the stronger questions are settled.
    """
    if not facts.merged:
        return Verdict(MergeOutcome.NOT_MERGED, f"PR #{facts.pr} is not merged")
    if not facts.base_is_integration:
        return Verdict(
            MergeOutcome.WRONG_BASE,
            f"PR #{facts.pr} merged into {facts.base_branch!r}, "
            f"not the integration branch {INTEGRATION_BRANCH!r}",
        )
    if not facts.release_unchanged:
        # Report the values as given. Truncating both to seven characters turns an
        # abbreviated input against a full SHA into "moved from 48ef6fc to
        # 48ef6fc", which reads as a contradiction and hides that the real problem
        # is a short SHA, not a moved branch.
        return Verdict(
            MergeOutcome.RELEASE_MOVED,
            f"PR #{facts.pr} targeted {INTEGRATION_BRANCH} but {RELEASE_BRANCH} moved "
            f"from {facts.release_before!r} to {facts.release_after!r}",
        )
    if not facts.integration_advanced:
        # Merged, correct base, release untouched -- but the integration branch did
        # not move, so the content did not actually arrive. Usually a stale ref.
        return Verdict(
            MergeOutcome.NOT_MERGED,
            f"PR #{facts.pr} reports merged but {INTEGRATION_BRANCH} did not advance; "
            "the ref is likely stale",
        )
    if facts.ci is CiState.RED:
        return Verdict(
            MergeOutcome.CI_NOT_GREEN,
            f"PR #{facts.pr} merged into {INTEGRATION_BRANCH} but CI was red at its head; "
            "the branch now carries a build that never passed",
        )
    if facts.ci is not CiState.GREEN:
        return Verdict(
            MergeOutcome.CI_NOT_GREEN,
            f"PR #{facts.pr} merged into {INTEGRATION_BRANCH} but CI was never observed; "
            "an unchecked build is not a passing one",
        )
    return Verdict(
        MergeOutcome.VERIFIED,
        f"PR #{facts.pr} merged into {INTEGRATION_BRANCH} at {facts.integration_after[:7]}, "
        f"{RELEASE_BRANCH} unchanged, CI green",
    )
