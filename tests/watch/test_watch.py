"""A watchdog that cannot be tested at the crash cannot be trusted at the crash.

Each test here is one way a run dies or wedges. The point is not that the code
runs; it is that the *verdict* is right in the case where the wrong verdict costs
work -- recovering over a live run (duplicate work) or continuing beside a dead
one (a stalled mission).

``process_exists`` and ``local_host`` are injected rather than probed, so a test
does not depend on the host's process table or hostname. That is the only seam;
the classification and the time logic are the real ones.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from nexus_watch import (
    DEFAULT_STALL_FACTOR,
    DEFAULT_TTL_SECONDS,
    Health,
    Heartbeat,
    WatchAction,
    WatchError,
    assess,
    parse_heartbeat,
)

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)
HOST = "testhost"


def beat(
    *,
    age: float = 0.0,
    progress: str = "p1",
    holder: str = "otherhost-99999",
    progress_age: float | None = None,
) -> Heartbeat:
    """A heartbeat ``age`` seconds before ``NOW`` on a *foreign* host by default.

    Foreign host so the default test isolates the time logic: a local holder would
    let ``process_exists`` decide the verdict, which is a different test.

    ``progress_age`` is when the current token was set. Omitted means it was set
    at the last beat, which is the fresh-token case.
    """
    since = NOW - timedelta(seconds=age if progress_age is None else progress_age)
    return Heartbeat(
        holder=holder,
        beat_at=NOW - timedelta(seconds=age),
        progress=progress,
        progress_since=since,
    )


def alive(_pid: int) -> bool:
    return True


def dead(_pid: int) -> bool:
    return False


def unknown(_pid: int) -> None:
    return None


class TestHealthyRun:
    def test_a_fresh_beat_with_moving_progress_is_left_alone(self) -> None:
        verdict = assess(beat(age=10, progress="p2"), NOW, previous_progress="p1")
        assert verdict.health is Health.FRESH
        assert verdict.action is WatchAction.CONTINUE

    def test_a_first_observation_cannot_be_called_stalled(self) -> None:
        # With no previous token there is nothing to compare, so a run that has
        # not moved *yet* is not stuck -- even holding a token for a long time.
        # Calling it stalled would kill every run at startup. Killed by the
        # mutation "a first observation can be called stalled".
        verdict = assess(
            beat(age=0, progress_age=DEFAULT_TTL_SECONDS * 10),
            NOW,
            previous_progress=None,
        )
        assert verdict.health is Health.FRESH
        assert verdict.action is WatchAction.CONTINUE

    def test_a_live_local_holder_is_not_declared_dead(self) -> None:
        verdict = assess(
            beat(age=5, holder=f"{HOST}-4242"),
            NOW,
            local_host=HOST,
            process_exists=alive,
        )
        assert verdict.health is Health.FRESH
        assert verdict.action is WatchAction.CONTINUE


class TestTerminatedRun:
    def test_a_dead_local_holder_recovers_immediately(self) -> None:
        # The run died right after beating: the beat is fresh, the process is
        # gone. Waiting out the TTL would be waiting for nothing.
        verdict = assess(
            beat(age=1, holder=f"{HOST}-4242"),
            NOW,
            local_host=HOST,
            process_exists=dead,
        )
        assert verdict.health is Health.DEAD
        assert verdict.action is WatchAction.RECOVER
        assert "nexus_resume" in verdict.reason

    def test_a_dead_holder_outranks_the_clock(self) -> None:
        # Even far past the TTL, the reason names the death, not the age: the
        # operator's next step (recover) is the same, but the evidence is not.
        verdict = assess(
            beat(age=DEFAULT_TTL_SECONDS * 5, holder=f"{HOST}-4242"),
            NOW,
            local_host=HOST,
            process_exists=dead,
        )
        assert verdict.health is Health.DEAD

    def test_a_foreign_host_is_not_probed_and_falls_back_to_expiry(self) -> None:
        # We cannot see another host's process table, so a fresh beat from a
        # foreign host is healthy -- not "dead because I could not find it".
        verdict = assess(
            beat(age=5, holder="elsewhere-1"),
            NOW,
            local_host=HOST,
            process_exists=dead,
        )
        assert verdict.health is Health.FRESH
        assert verdict.action is WatchAction.CONTINUE

    def test_a_failed_probe_is_not_read_as_death(self) -> None:
        # The probe returning None means "I could not tell". Declaring the run
        # dead on a failed probe lets a second writer in beside a live one.
        verdict = assess(
            beat(age=5, holder=f"{HOST}-4242"),
            NOW,
            local_host=HOST,
            process_exists=unknown,
        )
        assert verdict.health is Health.FRESH


class TestWedgedRun:
    def test_a_stalled_progress_token_recovers(self) -> None:
        # Beating on schedule (fresh beat) but the same token for longer than the
        # stall window: a retry loop. Beating is what a stuck loop does, so the
        # beat alone is not evidence of health.
        stale = DEFAULT_TTL_SECONDS * DEFAULT_STALL_FACTOR + 1
        verdict = assess(
            beat(age=0, progress="p1", progress_age=stale), NOW, previous_progress="p1"
        )
        assert verdict.health is Health.STALLED
        assert verdict.action is WatchAction.RECOVER

    def test_a_stall_inside_the_window_is_still_healthy(self) -> None:
        # One slow step must not trip the stall detector, even while beating.
        verdict = assess(
            beat(age=0, progress="p1", progress_age=DEFAULT_TTL_SECONDS + 1),
            NOW,
            previous_progress="p1",
        )
        assert verdict.health is Health.FRESH

    def test_a_moving_token_is_never_stalled(self) -> None:
        # A run that changes its token is progressing, however long the token that
        # just ended had been held.
        verdict = assess(
            beat(age=0, progress="p2", progress_age=0),
            NOW,
            previous_progress="p1",
        )
        assert verdict.health is Health.FRESH

    def test_a_moved_token_is_not_stalled_even_if_progress_since_is_stale(self) -> None:
        # The token changed, so the run advanced -- but the writer left an old
        # ``progress_since`` behind (it forgot to stamp the new token). The
        # equality check is what saves this run: without it the stale stamp alone
        # would kill a run that had just made progress. Killed by the mutation
        # "a moved token is still called stalled".
        stale = DEFAULT_TTL_SECONDS * DEFAULT_STALL_FACTOR + 1
        verdict = assess(
            beat(age=0, progress="p2", progress_age=stale),
            NOW,
            previous_progress="p1",
        )
        assert verdict.health is Health.FRESH
        assert verdict.action is WatchAction.CONTINUE

    def test_an_expired_beat_recovers(self) -> None:
        verdict = assess(beat(age=DEFAULT_TTL_SECONDS + 1), NOW)
        assert verdict.health is Health.EXPIRED
        assert verdict.action is WatchAction.RECOVER


class TestMissingAndCorruptState:
    def test_no_heartbeat_recovers_through_resume(self) -> None:
        # Absent state is not "healthy" and not "corrupt": the checkpoint decides
        # whether this is a first start or lost state, and only resume reads it.
        verdict = assess(None, NOW)
        assert verdict.health is Health.ABSENT
        assert verdict.action is WatchAction.RECOVER

    def test_a_future_beat_escalates_rather_than_guessing(self) -> None:
        # A beat from the future means the age is not a fact. Any automatic action
        # is a guess; a human resolves the clock.
        verdict = assess(beat(age=-60), NOW)
        assert verdict.health is Health.CORRUPT
        assert verdict.action is WatchAction.ESCALATE

    @pytest.mark.parametrize(
        "raw",
        [
            {},
            {"holder": "", "beat_at": "2026-11-30T12:00:00+00:00", "progress": "p"},
            {"holder": "h-1", "beat_at": "not-a-date", "progress": "p"},
            {"holder": "h-1", "beat_at": "2026-11-30T12:00:00+00:00", "progress": " "},
            {"holder": "h-1", "beat_at": 12, "progress": "p"},
            [],
            "a string",
        ],
    )
    def test_a_malformed_heartbeat_is_refused_not_guessed(self, raw: object) -> None:
        with pytest.raises(WatchError):
            parse_heartbeat(raw)

    def test_a_naive_timestamp_is_refused(self) -> None:
        # "Is this beat an hour old" depends on where the watcher runs if the
        # timestamp carries no zone, so it is refused at construction.
        with pytest.raises(WatchError, match="timezone-aware"):
            Heartbeat(holder="h-1", beat_at=datetime(2026, 11, 30, 12, 0), progress="p")

    def test_a_blank_progress_token_is_refused(self) -> None:
        with pytest.raises(WatchError, match="progress token"):
            Heartbeat(holder="h-1", beat_at=NOW, progress="  ")

    def test_a_zero_ttl_is_refused(self) -> None:
        with pytest.raises(WatchError, match="ttl_seconds"):
            assess(beat(), NOW, ttl_seconds=0)

    def test_a_naive_now_is_refused(self) -> None:
        with pytest.raises(WatchError, match="timezone-aware"):
            assess(beat(), datetime(2026, 11, 30, 12, 0))

    def test_parse_round_trips_the_stored_shape(self) -> None:
        parsed = parse_heartbeat(
            {
                "holder": "h-1",
                "beat_at": "2026-11-30T12:00:00+00:00",
                "progress": "p",
                "phase": "IMPLEMENT",
            }
        )
        assert parsed.holder == "h-1"
        assert parsed.progress == "p"
        assert parsed.phase == "IMPLEMENT"
        assert parsed.beat_at == NOW
