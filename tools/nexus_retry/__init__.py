"""Whether to try a failed phase again, or stop and say why.

A loop that retries everything is not resilient; it is a loop that burns its
budget on a permanent failure and calls the noise "recovery". A loop that
retries nothing stops at the first transient blip. The decision needs the
*failure kind*, not just a count, and that is what this module exists to supply.

Issue #18 asks for two things that did not exist after the resume work landed:

* a **taxonomy** (AC5) -- transient tool error, network/API, command/test
  failure, session crash, context exhaustion, invalid checkpoint, duplicate
  work, persistent task failure, destructive/security uncertainty -- each with
  an *appropriate* response rather than one shared retry count;
* **bounded retries with backoff and jitter** (AC7), plus a refusal to retry an
  unchanged failure, because "the same thing failed the same way" is evidence
  that retrying is not the answer.

The design decisions worth knowing:

- **Only two kinds are retryable.** ``TRANSIENT`` and ``NETWORK`` describe the
  world failing momentarily. Everything else is a statement about *this work*
  -- a broken test, a corrupt checkpoint, an ambiguous destructive action -- and
  retrying it unchanged cannot help. ``SESSION_CRASH`` is deliberately *not*
  retryable by this ledger: a crashed run resumes through ``nexus_resume``,
  which reconciles against GitHub, not by replaying the phase that died.
- **A repeat of an unchanged failure exhausts immediately.** The attempt count
  is a budget, not a permission slip. If the same category fails with the same
  fingerprint as last time, the world did not change, so neither will the
  outcome; the caller is told to escalate instead of spending the budget.
- **Exhaustion is a first-class outcome, not an exception.** ``ESCALATE`` and
  ``BLOCKED`` are values the caller must handle, so a loop cannot accidentally
  treat "stop" as "try again".
- **Backoff is deterministic given the jitter.** The caller supplies the
  randomness; this module never reads the clock or an RNG, so a decision is
  reproducible in a test and auditable in a log.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from enum import StrEnum

#: How many attempts a retryable failure gets before the budget is spent. Three
#: matches ``nexus_review.MAX_REMEDIATION_CYCLES``: the loop should not retry a
#: blip more times than it would let a reviewer ask for a fix.
DEFAULT_MAX_ATTEMPTS = 3

#: Base delay in seconds for the first retry. Doubles per attempt.
BASE_DELAY_SECONDS = 2.0

#: Upper bound on a single delay, so a long budget cannot sleep for hours.
MAX_DELAY_SECONDS = 60.0

#: A retry must actually wait. Downward jitter is a fraction of the delay, so at
#: jitter -> 1 the delay approaches zero; a "retry" that returns immediately is a
#: busy loop wearing the word backoff. This floor keeps a RETRY a real pause.
MIN_DELAY_SECONDS = 0.25

#: Beyond this attempt the delay is already at the cap, so the exponent is
#: clamped before it is computed. Without the clamp ``2 ** (attempt - 1)`` is a
#: huge int and ``float * int`` raises OverflowError -- a raw crash on
#: caller-controlled input, not the bounded answer this module promises.
_MAX_EXPONENT = 32


class FailureKind(StrEnum):
    """The category of a failure, which decides whether retrying can help."""

    #: A tool call failed in a way that may not recur (a flaky subprocess, a
    #: momentarily held lock). Retryable.
    TRANSIENT = "TRANSIENT"
    #: A network or API call failed. Retryable -- the remote may be back.
    NETWORK = "NETWORK"
    #: A command or test failed. The code is wrong; retrying the same code is not
    #: a fix. Not retryable.
    COMMAND_FAILED = "COMMAND_FAILED"
    #: The executor or session died. Resumes through ``nexus_resume``, not here.
    SESSION_CRASH = "SESSION_CRASH"
    #: The context window filled. Re-running the same prompt fails the same way.
    CONTEXT_EXHAUSTED = "CONTEXT_EXHAUSTED"
    #: The checkpoint is corrupt or unreadable. A human or a repair step, not a retry.
    INVALID_CHECKPOINT = "INVALID_CHECKPOINT"
    #: Another run holds the work. Not a failure to retry; it is not ours to retry.
    DUPLICATE_WORK = "DUPLICATE_WORK"
    #: The same work has failed repeatedly with real attempts. Stop.
    PERSISTENT_FAILURE = "PERSISTENT_FAILURE"
    #: The next action is destructive or security-sensitive and ambiguous. A
    #: human decides; retrying is how an irreversible mistake gets made twice.
    DESTRUCTIVE_UNCERTAIN = "DESTRUCTIVE_UNCERTAIN"


#: The kinds where the world, not the work, is the problem. Only these consume a
#: retry budget. Membership is a deliberate, small set.
RETRYABLE: frozenset[FailureKind] = frozenset({FailureKind.TRANSIENT, FailureKind.NETWORK})


class Decision(StrEnum):
    """What the caller should do with a failure."""

    #: Retry after ``delay_seconds``.
    RETRY = "RETRY"
    #: Stop. The failure will not fix itself; a human or a different action is needed.
    ESCALATE = "ESCALATE"
    #: Stop and record a blocker, but the work is not ours to continue (e.g. a
    #: duplicate claim). Distinct from ESCALATE: nothing is broken.
    BLOCKED = "BLOCKED"


class RetryError(ValueError):
    """The retry input is malformed and must not be guessed at."""


@dataclass(frozen=True)
class Failure:
    """One failure observation, with a fingerprint to detect "the same failure"."""

    kind: FailureKind
    #: A stable description of *what* failed, used to detect an unchanged repeat.
    #: A traceback's last line or an error code; not the whole message, which may
    #: carry a timestamp or a path and would make every failure look different.
    fingerprint: str

    def __post_init__(self) -> None:
        if not isinstance(self.kind, FailureKind):
            raise RetryError(f"unknown failure kind: {self.kind!r}")
        if not self.fingerprint.strip():
            raise RetryError("a failure needs a fingerprint; a blank one hides repeats")


@dataclass(frozen=True)
class Attempt:
    """The outcome of one attempt: what failed, and how."""

    failure: Failure
    #: How many attempts have been made *including* this one.
    attempt: int

    def __post_init__(self) -> None:
        if self.attempt < 1:
            raise RetryError(f"attempt numbers start at 1, got {self.attempt}")


@dataclass(frozen=True)
class RetryDecision:
    """The verdict on one failure, with the reason a log reader will need."""

    decision: Decision
    reason: str
    #: Zero unless ``decision is RETRY``.
    delay_seconds: float = 0.0

    def __post_init__(self) -> None:
        if self.decision is Decision.RETRY and self.delay_seconds <= 0:
            raise RetryError("a RETRY must carry a positive delay")
        if self.decision is not Decision.RETRY and self.delay_seconds != 0:
            raise RetryError("only a RETRY may carry a delay")


def fingerprint_of(text: str) -> str:
    """A short, stable fingerprint for an error line.

    Hashing rather than storing the line keeps the ledger small and avoids
    copying stack traces (which can contain paths and tokens) into state.
    """
    if not text.strip():
        raise RetryError("cannot fingerprint an empty error")
    return hashlib.sha256(text.strip().encode()).hexdigest()[:16]


def backoff_seconds(attempt: int, jitter: float = 0.0) -> float:
    """Exponential backoff for ``attempt``, with optional downward-only jitter.

    ``jitter`` is a fraction in ``[0, 1)`` supplied by the caller (from a seeded
    RNG, so tests are reproducible). Jitter is subtracted, never added, so the
    delay never exceeds the cap: a herd of retriers spreads out, but none sleeps
    longer than ``MAX_DELAY_SECONDS``. The result is floored at
    ``MIN_DELAY_SECONDS`` so an extreme jitter cannot turn a retry into a busy
    loop.
    """
    if attempt < 1:
        raise RetryError(f"attempt numbers start at 1, got {attempt}")
    if not 0.0 <= jitter < 1.0:
        raise RetryError(f"jitter must be in [0, 1), got {jitter}")
    # Clamp the exponent before computing: a large attempt must yield the cap,
    # not an OverflowError from 2 ** attempt on a caller-supplied number.
    exponent = min(attempt - 1, _MAX_EXPONENT)
    delay: float = min(BASE_DELAY_SECONDS * (2**exponent), MAX_DELAY_SECONDS)
    return max(delay * (1.0 - jitter), MIN_DELAY_SECONDS)


def decide(
    attempt: Attempt,
    previous: Failure | None = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    jitter: float = 0.0,
) -> RetryDecision:
    """Decide whether ``attempt`` may be retried.

    ``previous`` is the failure from the attempt before this one, if any. It is
    what lets an unchanged repeat be caught: the same kind with the same
    fingerprint means the world did not move, so the budget would be spent for
    nothing.
    """
    if max_attempts < 1:
        raise RetryError(f"max_attempts must be at least 1, got {max_attempts}")

    failure = attempt.failure

    # A non-retryable kind stops immediately, whatever the budget says. This is
    # the whole point of the taxonomy: the count must not override the kind.
    if failure.kind not in RETRYABLE:
        # DUPLICATE_WORK is the one "stop" that is not a defect: another run
        # legitimately holds this work, so the loop should leave it alone and
        # move on rather than treat it as a failure to escalate.
        if failure.kind is FailureKind.DUPLICATE_WORK:
            return RetryDecision(
                decision=Decision.BLOCKED,
                reason="another run holds this work; it is not ours to retry or escalate",
            )
        return RetryDecision(
            decision=Decision.ESCALATE,
            reason=f"{failure.kind} is not retryable; retrying it unchanged cannot help",
        )

    if attempt.attempt >= max_attempts:
        return RetryDecision(
            decision=Decision.ESCALATE,
            reason=(
                f"{failure.kind} has failed {attempt.attempt} time(s), "
                f"reaching the budget of {max_attempts}; escalating rather than looping"
            ),
        )

    if previous is not None and previous == failure:
        return RetryDecision(
            decision=Decision.ESCALATE,
            reason=(
                f"{failure.kind} repeated unchanged ({failure.fingerprint}); "
                "the world did not move, so another attempt would fail the same way"
            ),
        )

    return RetryDecision(
        decision=Decision.RETRY,
        reason=f"{failure.kind} is transient; attempt {attempt.attempt + 1} of {max_attempts}",
        delay_seconds=backoff_seconds(attempt.attempt, jitter),
    )
