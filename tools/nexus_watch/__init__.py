"""Is the run still making progress, and what should a watcher do about it?

Issue #18 AC6 asks for an independent supervisor: something that can tell that the
executor stopped, and that starts recovery in a *fresh* session. This module is
the decision half of that supervisor. It is deliberately a pure function over an
observed heartbeat and a clock the caller supplies, because a watchdog that reads
its own clock and its own process table cannot be tested at the moments that
matter -- the crash, the stall, the takeover.

Three things this module refuses to do, each of which is the obvious wrong
answer:

- **It never starts work.** The only recovery verb it can emit is ``RECOVER``,
  which means "run ``nexus_resume``". ``nexus_resume`` reconciles the checkpoint
  against GitHub and is the only thing allowed to decide what to do next. A
  watchdog that could select a ticket would be a second planner, and two planners
  racing is how the same ticket gets implemented twice.
- **It never reads a failed probe as death.** A heartbeat whose holder cannot be
  classified on this host is ``UNKNOWN``, and the verdict falls back to the
  time bound. Declaring a live run dead is worse than waiting a little longer:
  the successor and the original then both write.
- **It never reads the clock.** ``now`` is an argument. A supervisor that cannot
  be told "pretend an hour passed" cannot be tested for expiry, and an untested
  expiry is a watchdog that either never fires or fires immediately in production.

The heartbeat is a small record, kept beside the checkpoint:

    {"holder": "host-pid", "beat_at": "<iso8601>", "progress": "<token>",
     "phase": "<phase name>"}

``progress`` is a token that must *change* when the run advances -- the PR number
it is working on, the count of completed steps, a hash of the working set. A run
that beats on schedule but whose progress token never moves is not healthy; it is
a run stuck in a retry loop, and beating is exactly what a stuck loop does.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from nexus_coord.liveness import HolderLiveness, classify

#: How long a heartbeat stays believable. Longer than any single phase is meant
#: to take, short enough that a dead run is noticed within a working session.
DEFAULT_TTL_SECONDS = 900

#: How many TTLs progress may stand still before the run is called stalled. A
#: stall is "several beats with no movement", not "one slow step".
DEFAULT_STALL_FACTOR = 3


class WatchError(ValueError):
    """The heartbeat is malformed; it must not be read leniently.

    A corrupt heartbeat is not "probably fine". Reading it as fresh hides a dead
    run; reading it as expired recovers over a live one. Both are worse than
    refusing, so the caller is told to escalate instead.
    """


class Health(StrEnum):
    """What the heartbeat says about the run right now."""

    #: Beating within the TTL and the progress token has moved. Nothing to do.
    FRESH = "FRESH"
    #: Beating within the TTL, but the progress token has not moved for longer
    #: than the stall window. The run is alive and stuck.
    STALLED = "STALLED"
    #: No beat within the TTL. The run may be dead or merely slow; either way the
    #: lease it holds is past its bound and a successor may look.
    EXPIRED = "EXPIRED"
    #: The holder's process is gone on this host. The run is definitely dead.
    DEAD = "DEAD"
    #: No heartbeat exists at all. Either the run never started or its state was
    #: lost; a checkpoint decides which.
    ABSENT = "ABSENT"
    #: The heartbeat contradicts itself or cannot be read (bad timestamp, beat in
    #: the future, unparseable holder). A human looks; guessing duplicates work.
    CORRUPT = "CORRUPT"


class WatchAction(StrEnum):
    """What the watcher should do next."""

    #: The run is healthy. Do nothing; do not start a second one.
    CONTINUE = "CONTINUE"
    #: The run is not healthy but the state is consistent. Start a fresh session
    #: and run ``nexus_resume`` -- never ``nexus_cycle`` directly, because only
    #: resume reconciles the checkpoint against GitHub.
    RECOVER = "RECOVER"
    #: Stop and escalate. The state is ambiguous or self-contradictory, and any
    #: automatic action risks duplicating or losing work.
    ESCALATE = "ESCALATE"


@dataclass(frozen=True)
class Heartbeat:
    """One observation of a run's liveness, as written beside the checkpoint.

    ``progress_since`` is when the *current* progress token was first set, which
    is what makes a stall measurable. A stuck run keeps beating, so ``beat_at``
    is always fresh for it; the only clock that can show a wedge is the one on
    the token. When the writer does not record it, it defaults to ``beat_at`` --
    the most conservative reading, since it says "this token is at least as new
    as the last beat" and so cannot manufacture a stall.
    """

    holder: str
    beat_at: datetime
    progress: str
    phase: str = ""
    progress_since: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.beat_at, datetime):
            raise WatchError("beat_at must be a datetime")
        if self.beat_at.tzinfo is None:
            # A naive timestamp is ambiguous across time zones, and "is this beat
            # an hour old" then depends on where the watcher runs. Refuse it.
            raise WatchError("beat_at must be timezone-aware")
        if not self.progress.strip():
            raise WatchError("a heartbeat needs a progress token; a blank one hides a stall")
        if self.progress_since is not None and self.progress_since.tzinfo is None:
            raise WatchError("progress_since must be timezone-aware")


@dataclass(frozen=True)
class Verdict:
    """The supervisor's answer, with the evidence a log reader will need."""

    health: Health
    action: WatchAction
    reason: str
    #: Seconds since the last beat, for an operator reading the report. ``None``
    #: when there was no beat to measure from.
    age_seconds: float | None = None


def assess(
    beat: Heartbeat | None,
    now: datetime,
    *,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    stall_factor: int = DEFAULT_STALL_FACTOR,
    local_host: str | None = None,
    process_exists: Callable[[int], bool | None] | None = None,
    previous_progress: str | None = None,
) -> Verdict:
    """Decide whether the run behind ``beat`` is healthy, and what to do.

    ``previous_progress`` is the progress token from an earlier observation. It
    is what separates "alive and working" from "alive and stuck": a run that
    keeps beating the same token is not progressing. ``None`` means this is the
    first observation, so only the time bound applies -- a fresh run has not had
    time to advance yet, and calling it stalled would be wrong.
    """
    if ttl_seconds <= 0:
        raise WatchError(f"ttl_seconds must be positive, got {ttl_seconds}")
    if stall_factor < 1:
        raise WatchError(f"stall_factor must be at least 1, got {stall_factor}")
    if now.tzinfo is None:
        raise WatchError("now must be timezone-aware")

    if beat is None:
        # Nothing to measure. Whether that is "never started" or "state lost" is a
        # question for the checkpoint, so the watcher's answer is to recover --
        # ``nexus_resume`` reconciles and will say START or CONTINUE_TASK.
        return Verdict(
            health=Health.ABSENT,
            action=WatchAction.RECOVER,
            reason="no heartbeat recorded; recover through nexus_resume to reconcile",
        )

    age = now - beat.beat_at
    if age < timedelta(0):
        # A beat from the future means the clock moved backwards or the record was
        # written by something other than a clock. Either way the age is not a
        # fact, so no time-based verdict is safe.
        return Verdict(
            health=Health.CORRUPT,
            action=WatchAction.ESCALATE,
            reason=(
                f"heartbeat is {abs(age.total_seconds()):.0f}s in the future; "
                "clock or record is wrong"
            ),
            age_seconds=age.total_seconds(),
        )

    # A dead holder outranks the clock. A run whose process is gone is dead even
    # if its last beat was a moment ago -- it died right after beating, which is
    # the commonest crash. Checking expiry first would wait out the whole TTL for
    # no reason on a single host.
    probe: Callable[..., HolderLiveness] = classify
    liveness = (
        probe(beat.holder, local_host=local_host)
        if process_exists is None
        else probe(beat.holder, local_host=local_host, process_exists=process_exists)
    )
    if liveness is HolderLiveness.DEAD:
        return Verdict(
            health=Health.DEAD,
            action=WatchAction.RECOVER,
            reason=f"holder {beat.holder!r} is gone on this host; recover through nexus_resume",
            age_seconds=age.total_seconds(),
        )

    if age > timedelta(seconds=ttl_seconds):
        return Verdict(
            health=Health.EXPIRED,
            action=WatchAction.RECOVER,
            reason=(
                f"no beat for {age.total_seconds():.0f}s (ttl {ttl_seconds}s); "
                "recover through nexus_resume"
            ),
            age_seconds=age.total_seconds(),
        )

    if previous_progress is not None and previous_progress == beat.progress:
        # Beating, but not moving. A stuck run keeps beating, so the beat age is
        # fresh by definition; the wedge is only visible on the token's own clock.
        # The stall window is a multiple of the TTL so a single slow step cannot
        # trip it; only a token that has outlived several beats is called stuck.
        since = beat.progress_since if beat.progress_since is not None else beat.beat_at
        stalled_for = now - since
        stall_after = timedelta(seconds=ttl_seconds * stall_factor)
        if stalled_for > stall_after:
            return Verdict(
                health=Health.STALLED,
                action=WatchAction.RECOVER,
                reason=(
                    f"progress token unchanged for {stalled_for.total_seconds():.0f}s "
                    f"(stall window {stall_after.total_seconds():.0f}s); "
                    "recover through nexus_resume, do not start a second run"
                ),
                age_seconds=age.total_seconds(),
            )

    return Verdict(
        health=Health.FRESH,
        action=WatchAction.CONTINUE,
        reason=f"last beat {age.total_seconds():.0f}s ago, within ttl {ttl_seconds}s",
        age_seconds=age.total_seconds(),
    )


def parse_heartbeat(raw: object) -> Heartbeat:
    """Read a heartbeat from its stored shape, or raise :class:`WatchError`.

    Kept strict for the same reason the checkpoint reader is strict: a heartbeat
    that is half-readable is a heartbeat whose age is not a fact.
    """
    if not isinstance(raw, dict):
        raise WatchError("heartbeat must be an object")
    holder = raw.get("holder")
    beat_at = raw.get("beat_at")
    progress = raw.get("progress")
    if not isinstance(holder, str) or not holder.strip():
        raise WatchError("heartbeat 'holder' must be a non-empty string")
    if not isinstance(beat_at, str):
        raise WatchError("heartbeat 'beat_at' must be an ISO-8601 string")
    if not isinstance(progress, str) or not progress.strip():
        raise WatchError("heartbeat 'progress' must be a non-empty string")
    try:
        parsed = datetime.fromisoformat(beat_at)
    except ValueError as exc:
        raise WatchError(f"heartbeat 'beat_at' is not ISO-8601: {beat_at!r}") from exc
    phase = raw.get("phase", "")
    if not isinstance(phase, str):
        raise WatchError("heartbeat 'phase' must be a string")
    raw_since = raw.get("progress_since")
    if raw_since is None:
        progress_since = None
    elif not isinstance(raw_since, str):
        raise WatchError("heartbeat 'progress_since' must be an ISO-8601 string")
    else:
        try:
            progress_since = datetime.fromisoformat(raw_since)
        except ValueError as exc:
            raise WatchError(f"heartbeat 'progress_since' is not ISO-8601: {raw_since!r}") from exc
    return Heartbeat(
        holder=holder,
        beat_at=parsed,
        progress=progress,
        phase=phase,
        progress_since=progress_since,
    )
