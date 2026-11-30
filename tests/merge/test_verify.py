"""Verification must catch a merge that landed in the wrong place.

A failed merge is loud. A merge into ``main`` is silent: the code is correct, the
tests pass, only the destination is wrong. These cases are written as that
scenario, not as a list of enum values.
"""

from __future__ import annotations

import pytest

from nexus_merge import (
    INTEGRATION_BRANCH,
    RELEASE_BRANCH,
    CiState,
    MergeError,
    MergeFacts,
    MergeOutcome,
    verify,
)

A = "a" * 40
B = "b" * 40
M = "c" * 40


def facts(**kw: object) -> MergeFacts:
    kw.setdefault("pr", 19)
    kw.setdefault("merged", True)
    kw.setdefault("base_branch", INTEGRATION_BRANCH)
    kw.setdefault("integration_before", A)
    kw.setdefault("integration_after", B)
    kw.setdefault("release_before", M)
    kw.setdefault("release_after", M)
    kw.setdefault("ci", CiState.GREEN)
    return MergeFacts(**kw)  # type: ignore[arg-type]


class TestVerified:
    def test_a_merge_into_ai_dev_with_main_untouched_is_verified(self) -> None:
        verdict = verify(facts())
        assert verdict.outcome is MergeOutcome.VERIFIED
        assert verdict.is_success is True
        assert "ai-dev" in verdict.reason
        assert "main unchanged" in verdict.reason

    def test_the_reason_names_the_new_integration_head(self) -> None:
        # A caller should not have to re-read the ref to log where it landed.
        assert B[:7] in verify(facts()).reason


class TestNotMerged:
    def test_an_unmerged_pr_is_not_merged(self) -> None:
        assert verify(facts(merged=False)).outcome is MergeOutcome.NOT_MERGED

    def test_an_unmerged_pr_outranks_a_wrong_base(self) -> None:
        # Every later question is meaningless for an unmerged PR. Reporting
        # WRONG_BASE here would send the caller chasing a destination never used.
        verdict = verify(facts(merged=False, base_branch="main"))
        assert verdict.outcome is MergeOutcome.NOT_MERGED

    def test_merged_but_integration_did_not_move_is_not_merged(self) -> None:
        # Usually a stale ref: the PR says merged, the branch says otherwise.
        verdict = verify(facts(integration_after=A))
        assert verdict.outcome is MergeOutcome.NOT_MERGED
        assert "did not advance" in verdict.reason


class TestWrongBase:
    def test_a_merge_into_main_is_a_wrong_base(self) -> None:
        # The breach this whole module exists to catch.
        verdict = verify(facts(base_branch="main"))
        assert verdict.outcome is MergeOutcome.WRONG_BASE
        assert verdict.is_success is False
        assert "not the integration branch" in verdict.reason

    def test_a_merge_into_an_arbitrary_branch_is_a_wrong_base(self) -> None:
        assert verify(facts(base_branch="release/1.0")).outcome is MergeOutcome.WRONG_BASE

    def test_a_wrong_base_outranks_a_release_move(self) -> None:
        # Name the specific breach (merged *into* main), not the symptom (main moved).
        verdict = verify(facts(base_branch="main", release_after=B))
        assert verdict.outcome is MergeOutcome.WRONG_BASE

    def test_the_base_comparison_ignores_surrounding_space(self) -> None:
        assert verify(facts(base_branch=" ai-dev ")).outcome is MergeOutcome.VERIFIED

    def test_the_base_comparison_is_case_sensitive(self) -> None:
        # Branch names on GitHub are case-sensitive for ref purposes in this
        # project; "AI-DEV" is a different branch and must not be accepted.
        assert verify(facts(base_branch="AI-DEV")).outcome is MergeOutcome.WRONG_BASE


class TestReleaseMoved:
    def test_a_release_move_under_a_correct_base_is_reported(self) -> None:
        verdict = verify(facts(release_after=B))
        assert verdict.outcome is MergeOutcome.RELEASE_MOVED
        assert verdict.is_success is False

    def test_a_release_move_is_any_movement_not_only_a_forward_one(self) -> None:
        # Compared for equality, not ancestry: a fast-forward of main is still a
        # boundary crossing, and an ancestor check would call it "no change".
        verdict = verify(facts(release_before=B, release_after=A))
        assert verdict.outcome is MergeOutcome.RELEASE_MOVED

    def test_a_release_move_sharing_a_short_prefix_is_still_detected(self) -> None:
        # Regression: comparing abbreviated SHAs passes every earlier case because
        # the fixtures differ in the first character. Real git abbreviations can
        # collide, so the comparison must be on the full value.
        before = "abcdef1" + "0" * 33
        after = "abcdef1" + "1" * 33
        verdict = verify(facts(release_before=before, release_after=after))
        assert verdict.outcome is MergeOutcome.RELEASE_MOVED


class TestShape:
    def test_the_branches_are_the_expected_ones(self) -> None:
        assert INTEGRATION_BRANCH == "ai-dev"
        assert RELEASE_BRANCH == "main"

    def test_a_pr_number_must_be_positive(self) -> None:
        with pytest.raises(MergeError, match="must be positive"):
            facts(pr=0)

    def test_a_base_must_be_a_string(self) -> None:
        # Regression shape: a non-string base used to crash at property access in
        # the sibling selector, escaping the decision entirely.
        with pytest.raises(MergeError, match="base branch must be a string"):
            facts(base_branch=None)

    def test_a_base_must_not_be_blank(self) -> None:
        with pytest.raises(MergeError, match="names no base branch"):
            facts(base_branch="   ")

    @pytest.mark.parametrize(
        "field",
        ["integration_before", "integration_after", "release_before", "release_after"],
    )
    def test_every_ref_must_be_a_string(self, field: str) -> None:
        with pytest.raises(MergeError, match=f"{field} must be a string"):
            facts(**{field: None})

    @pytest.mark.parametrize(
        "field",
        ["integration_before", "integration_after", "release_before", "release_after"],
    )
    def test_an_empty_ref_is_refused(self, field: str) -> None:
        # Regression: "" != <sha> reads as "advanced", so an unobserved before
        # state produced a VERIFIED merge against a ref that was never read.
        with pytest.raises(MergeError, match=f"{field} is empty"):
            facts(**{field: ""})


class TestEveryOutcomeIsReachable:
    def test_each_outcome_can_be_produced(self) -> None:
        # A verdict nobody can reach is a verdict nobody tests. This assertion is
        # what caught the unreachable BLOCKED branch in nexus_retry: the set
        # comparison fails when an outcome is added without a way to reach it.
        observed = {
            verify(facts()).outcome,
            verify(facts(merged=False)).outcome,
            verify(facts(base_branch="main")).outcome,
            verify(facts(release_after=B)).outcome,
            verify(facts(ci=CiState.RED)).outcome,
        }
        assert observed == set(MergeOutcome)


class TestCiGate:
    """A merge can be in the right place and still be unsafe to record.

    PRs #22 and #23 merged into ``ai-dev`` with ``main`` untouched while the
    backend job was failing. Every destination check passed. Nothing asked whether
    the build was green, so both were recorded as delivered.
    """

    def test_a_green_build_at_the_right_destination_is_verified(self) -> None:
        verdict = verify(facts(ci=CiState.GREEN))
        assert verdict.outcome is MergeOutcome.VERIFIED
        assert "CI green" in verdict.reason

    def test_a_red_build_is_not_verified_even_at_the_right_destination(self) -> None:
        verdict = verify(facts(ci=CiState.RED))
        assert verdict.outcome is MergeOutcome.CI_NOT_GREEN
        assert "red" in verdict.reason

    def test_an_unobserved_build_is_not_treated_as_green(self) -> None:
        # The default is UNKNOWN, so a caller that never asked GitHub cannot pass
        # by saying nothing. "I did not look" must not read as "it passed".
        verdict = verify(facts(ci=CiState.UNKNOWN))
        assert verdict.outcome is MergeOutcome.CI_NOT_GREEN
        assert "never observed" in verdict.reason

    def test_the_default_ci_is_unknown_so_omission_fails_closed(self) -> None:
        # Bypass the helper: construct without naming ci at all.
        bare = MergeFacts(
            pr=19,
            merged=True,
            base_branch=INTEGRATION_BRANCH,
            integration_before=A,
            integration_after=B,
            release_before=M,
            release_after=M,
        )
        assert bare.ci is CiState.UNKNOWN
        assert verify(bare).outcome is MergeOutcome.CI_NOT_GREEN

    def test_red_and_unknown_are_reported_differently(self) -> None:
        # They are different failures with different remedies -- a broken gate
        # versus a broken build -- so the reasons must not collapse into one.
        red = verify(facts(ci=CiState.RED)).reason
        unknown = verify(facts(ci=CiState.UNKNOWN)).reason
        assert red != unknown

    def test_a_wrong_destination_outranks_a_red_build(self) -> None:
        # A merge into main is a boundary breach. Reporting CI first would let the
        # operator fix the build and believe the destination was fine.
        verdict = verify(facts(base_branch="main", ci=CiState.RED))
        assert verdict.outcome is MergeOutcome.WRONG_BASE

    def test_a_moved_release_outranks_a_red_build(self) -> None:
        verdict = verify(facts(release_after=B, ci=CiState.RED))
        assert verdict.outcome is MergeOutcome.RELEASE_MOVED

    def test_a_non_enum_ci_is_refused(self) -> None:
        # A bare True or "GREEN" string would be coerced by comparison later.
        with pytest.raises(MergeError, match="ci must be a CiState"):
            facts(ci="GREEN")

    def test_an_abbreviated_release_ref_is_reported_honestly(self) -> None:
        # Passing a short SHA against a full one trips RELEASE_MOVED (fail-safe),
        # but truncating both to 7 chars once produced "moved from 48ef6fc to
        # 48ef6fc", which reads as a contradiction. Report the values as given.
        short = "48ef6fc"
        verdict = verify(facts(release_before=short, release_after=M))
        assert verdict.outcome is MergeOutcome.RELEASE_MOVED
        assert f"{short!r}" in verdict.reason
        assert f"{M!r}" in verdict.reason
        assert "from 48ef6fc to 48ef6fc" not in verdict.reason
