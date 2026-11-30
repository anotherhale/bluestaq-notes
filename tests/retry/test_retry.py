"""A failure kind decides the response; the count only bounds it.

The failure these guard is subtle: a loop with one retry counter will happily
retry a broken test three times, or a corrupt checkpoint, and report the wasted
budget as resilience. These tests pin that the *kind* stops it.
"""

from __future__ import annotations

import sys

import pytest

from nexus_retry import (
    BASE_DELAY_SECONDS,
    DEFAULT_MAX_ATTEMPTS,
    MAX_DELAY_SECONDS,
    MIN_DELAY_SECONDS,
    RETRYABLE,
    Attempt,
    Decision,
    Failure,
    FailureKind,
    RetryError,
    backoff_seconds,
    decide,
    fingerprint_of,
)


def _failure(kind: FailureKind, fingerprint: str = "e1") -> Failure:
    return Failure(kind=kind, fingerprint=fingerprint)


class TestTheTaxonomy:
    def test_every_kind_in_the_issue_is_present(self) -> None:
        # #18 AC5 names nine categories. A missing one would silently fall to a
        # default, which is how a permanent failure gets retried forever.
        expected = {
            "TRANSIENT",
            "NETWORK",
            "COMMAND_FAILED",
            "SESSION_CRASH",
            "CONTEXT_EXHAUSTED",
            "INVALID_CHECKPOINT",
            "DUPLICATE_WORK",
            "PERSISTENT_FAILURE",
            "DESTRUCTIVE_UNCERTAIN",
        }
        assert {k.value for k in FailureKind} == expected

    def test_only_transient_and_network_are_retryable(self) -> None:
        # The small set is the design. Widening it must be a deliberate act.
        assert frozenset({FailureKind.TRANSIENT, FailureKind.NETWORK}) == RETRYABLE

    @pytest.mark.parametrize(
        "kind",
        [k for k in FailureKind if k not in RETRYABLE and k is not FailureKind.DUPLICATE_WORK],
    )
    def test_a_non_retryable_kind_escalates_on_the_first_attempt(self, kind: FailureKind) -> None:
        result = decide(Attempt(failure=_failure(kind), attempt=1))
        assert result.decision is Decision.ESCALATE
        assert result.delay_seconds == 0.0
        assert kind.value in result.reason

    def test_duplicate_work_blocks_rather_than_escalates(self) -> None:
        # Another run holding the work is not a defect. Escalating it would page
        # a human about a system that is behaving correctly.
        result = decide(Attempt(failure=_failure(FailureKind.DUPLICATE_WORK), attempt=1))
        assert result.decision is Decision.BLOCKED
        assert result.delay_seconds == 0.0

    @pytest.mark.parametrize("kind", sorted(RETRYABLE))
    def test_a_retryable_kind_retries_within_budget(self, kind: FailureKind) -> None:
        result = decide(Attempt(failure=_failure(kind), attempt=1))
        assert result.decision is Decision.RETRY
        assert result.delay_seconds > 0


class TestTheBudget:
    def test_the_budget_is_bounded(self) -> None:
        failure = _failure(FailureKind.TRANSIENT)
        result = decide(Attempt(failure=failure, attempt=DEFAULT_MAX_ATTEMPTS))
        assert result.decision is Decision.ESCALATE
        assert "budget" in result.reason

    def test_a_custom_budget_is_respected(self) -> None:
        failure = _failure(FailureKind.NETWORK)
        assert (
            decide(Attempt(failure=failure, attempt=1), max_attempts=2).decision is Decision.RETRY
        )
        assert (
            decide(Attempt(failure=failure, attempt=2), max_attempts=2).decision
            is Decision.ESCALATE
        )

    def test_an_unchanged_repeat_escalates_even_with_budget_left(self) -> None:
        # This is the important one. The count says "try again"; the world says
        # nothing changed. The world wins, so the budget is not spent for nothing.
        failure = _failure(FailureKind.TRANSIENT, "same")
        result = decide(Attempt(failure=failure, attempt=1), previous=failure)
        assert result.decision is Decision.ESCALATE
        assert "unchanged" in result.reason

    def test_a_different_fingerprint_may_still_retry(self) -> None:
        # A *different* transient failure is a genuinely new event, so it retries.
        previous = _failure(FailureKind.TRANSIENT, "first")
        current = _failure(FailureKind.TRANSIENT, "second")
        assert (
            decide(Attempt(failure=current, attempt=1), previous=previous).decision
            is Decision.RETRY
        )

    def test_a_different_kind_with_the_same_fingerprint_may_retry(self) -> None:
        # Kind and fingerprint together identify "the same failure".
        previous = _failure(FailureKind.NETWORK, "x")
        current = _failure(FailureKind.TRANSIENT, "x")
        assert (
            decide(Attempt(failure=current, attempt=1), previous=previous).decision
            is Decision.RETRY
        )

    def test_a_budget_below_one_is_refused(self) -> None:
        with pytest.raises(RetryError, match="at least 1"):
            decide(Attempt(failure=_failure(FailureKind.TRANSIENT), attempt=1), max_attempts=0)


class TestBackoff:
    def test_it_doubles(self) -> None:
        assert backoff_seconds(1) == BASE_DELAY_SECONDS
        assert backoff_seconds(2) == BASE_DELAY_SECONDS * 2
        assert backoff_seconds(3) == BASE_DELAY_SECONDS * 4

    def test_it_is_capped(self) -> None:
        assert backoff_seconds(50) == MAX_DELAY_SECONDS

    def test_jitter_only_shortens_so_the_cap_still_holds(self) -> None:
        # Jitter that could *add* time would let a herd of retriers exceed the cap.
        assert backoff_seconds(50, jitter=0.5) == MAX_DELAY_SECONDS * 0.5
        assert backoff_seconds(1, jitter=0.9) < BASE_DELAY_SECONDS

    def test_extreme_jitter_cannot_make_a_retry_immediate(self) -> None:
        # Found by adversarial probing: jitter -> 1 gave a delay of 2.2e-16, so
        # RETRY returned at once and the "backoff" was a busy loop. A retry must
        # actually wait.
        assert backoff_seconds(1, jitter=0.9999999999999999) == MIN_DELAY_SECONDS

    @pytest.mark.parametrize("attempt", [10**6, 10**18, sys.maxsize])
    def test_a_huge_attempt_yields_the_cap_not_a_crash(self, attempt: int) -> None:
        # Found by adversarial probing: 2 ** (attempt - 1) overflowed and raised
        # OverflowError. Caller-controlled input must get a bounded answer, not a
        # raw crash -- the same fail-open-by-crash shape seen elsewhere here.
        assert backoff_seconds(attempt) == MAX_DELAY_SECONDS

    @pytest.mark.parametrize("jitter", [-0.1, 1.0, 1.5])
    def test_an_out_of_range_jitter_is_refused(self, jitter: float) -> None:
        with pytest.raises(RetryError, match=r"\[0, 1\)"):
            backoff_seconds(1, jitter=jitter)

    def test_a_zero_attempt_is_refused(self) -> None:
        with pytest.raises(RetryError, match="start at 1"):
            backoff_seconds(0)


class TestTheValueObjects:
    def test_a_blank_fingerprint_is_refused(self) -> None:
        # A blank fingerprint makes every failure look identical, or none do.
        with pytest.raises(RetryError, match="fingerprint"):
            Failure(kind=FailureKind.TRANSIENT, fingerprint="   ")

    def test_a_zero_attempt_is_refused(self) -> None:
        with pytest.raises(RetryError, match="start at 1"):
            Attempt(failure=_failure(FailureKind.TRANSIENT), attempt=0)

    def test_a_retry_must_carry_a_delay(self) -> None:
        from nexus_retry import RetryDecision

        with pytest.raises(RetryError, match="positive delay"):
            RetryDecision(decision=Decision.RETRY, reason="r")

    def test_only_a_retry_may_carry_a_delay(self) -> None:
        from nexus_retry import RetryDecision

        with pytest.raises(RetryError, match="only a RETRY"):
            RetryDecision(decision=Decision.ESCALATE, reason="r", delay_seconds=5.0)

    def test_fingerprinting_is_stable_and_trims(self) -> None:
        assert fingerprint_of("boom ") == fingerprint_of("boom")
        assert fingerprint_of("boom") != fingerprint_of("bang")

    def test_an_empty_error_cannot_be_fingerprinted(self) -> None:
        with pytest.raises(RetryError, match="empty"):
            fingerprint_of("  ")


class TestFailureInjection:
    """#18 AC8: crash at each phase boundary, and prove the response differs.

    The phase does not change the answer; the *kind* does. These are the cases a
    real run hits, each asserted to take the safe path.
    """

    @pytest.mark.parametrize(
        ("kind", "expected"),
        [
            # A session crash resumes via nexus_resume, so the retry ledger stops.
            (FailureKind.SESSION_CRASH, Decision.ESCALATE),
            # A crash before PR creation is still a crash; resume reconciles it.
            (FailureKind.SESSION_CRASH, Decision.ESCALATE),
            # A corrupt checkpoint must not be retried into a second write.
            (FailureKind.INVALID_CHECKPOINT, Decision.ESCALATE),
            # Another holder means it is not ours to retry.
            (FailureKind.DUPLICATE_WORK, Decision.BLOCKED),
            # An ambiguous destructive action must never be retried automatically.
            (FailureKind.DESTRUCTIVE_UNCERTAIN, Decision.ESCALATE),
            # A failing test is a defect, not a blip.
            (FailureKind.COMMAND_FAILED, Decision.ESCALATE),
            # A momentary tool failure is the one case that retries.
            (FailureKind.TRANSIENT, Decision.RETRY),
        ],
    )
    def test_each_injected_failure_takes_the_safe_path(
        self, kind: FailureKind, expected: Decision
    ) -> None:
        assert decide(Attempt(failure=_failure(kind), attempt=1)).decision is expected
