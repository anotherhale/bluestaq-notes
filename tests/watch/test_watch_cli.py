"""The CLI is the supervisor's whole surface; these tests drive it as a caller would.

No mocks: each test writes a real heartbeat file into ``tmp_path`` and asserts the
exit code, because the exit code is what a supervisor script branches on. A green
unit test on ``assess`` while the CLI maps a verdict to the wrong number is the
defect this file exists to catch -- the same shape as the review gate approving a
red build while its internals were correct.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from nexus_watch import Heartbeat
from nexus_watch.cli import (
    EXIT_CONTINUE,
    EXIT_ERROR,
    EXIT_ESCALATE,
    EXIT_RECOVER,
    main,
)

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


def write_heartbeat(
    path: Path,
    *,
    age: float = 0.0,
    progress: str = "p1",
    holder: str = "elsewhere-1",
    progress_age: float | None = None,
) -> Path:
    since = NOW - timedelta(seconds=age if progress_age is None else progress_age)
    path.write_text(
        json.dumps(
            {
                "holder": holder,
                "beat_at": (NOW - timedelta(seconds=age)).isoformat(),
                "progress": progress,
                "progress_since": since.isoformat(),
                "phase": "IMPLEMENT",
            }
        )
    )
    return path


def run(path: Path, *extra: str) -> tuple[int, dict[str, object]]:
    """Run the CLI and return its exit code and JSON payload."""
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        code = main(["--heartbeat", str(path), "--now", NOW.isoformat(), *extra])
    return code, json.loads(buf.getvalue())


class TestExitCodes:
    def test_a_healthy_run_exits_continue(self, tmp_path: Path) -> None:
        path = write_heartbeat(tmp_path / "hb.json", age=10)
        code, payload = run(path)
        assert code == EXIT_CONTINUE
        assert payload["health"] == "FRESH"
        assert payload["action"] == "CONTINUE"

    def test_an_expired_run_exits_recover(self, tmp_path: Path) -> None:
        path = write_heartbeat(tmp_path / "hb.json", age=10_000)
        code, payload = run(path)
        assert code == EXIT_RECOVER
        assert payload["action"] == "RECOVER"

    def test_a_missing_heartbeat_exits_recover(self, tmp_path: Path) -> None:
        # Absent state still means "go reconcile", not "healthy".
        code, payload = run(tmp_path / "absent.json")
        assert code == EXIT_RECOVER
        assert payload["health"] == "ABSENT"
        assert payload["holder"] is None

    def test_a_future_beat_exits_escalate(self, tmp_path: Path) -> None:
        path = write_heartbeat(tmp_path / "hb.json", age=-60)
        code, payload = run(path)
        assert code == EXIT_ESCALATE
        assert payload["health"] == "CORRUPT"

    def test_the_three_actions_map_to_three_distinct_codes(self) -> None:
        # The whole point: a caller that confuses CONTINUE with RECOVER starts a
        # second run over a healthy one.
        assert len({EXIT_CONTINUE, EXIT_RECOVER, EXIT_ESCALATE}) == 3
        assert EXIT_ERROR not in {EXIT_CONTINUE, EXIT_RECOVER, EXIT_ESCALATE}


class TestMalformedInput:
    def test_invalid_json_is_an_error_not_a_recovery(self, tmp_path: Path) -> None:
        # A heartbeat we cannot read is not "absent" (recover) and not "fresh"
        # (continue). Guessing either way is how a corrupt file duplicates work.
        path = tmp_path / "hb.json"
        path.write_text("{not json")
        code, payload = run(path)
        assert code == EXIT_ERROR
        assert "error" in payload

    def test_an_unreadable_beat_is_an_error(self, tmp_path: Path) -> None:
        path = tmp_path / "hb.json"
        path.write_text(json.dumps({"holder": "h-1", "beat_at": "nope", "progress": "p"}))
        code, payload = run(path)
        assert code == EXIT_ERROR
        assert "error" in payload

    def test_a_bad_now_is_an_error(self, tmp_path: Path) -> None:
        path = write_heartbeat(tmp_path / "hb.json")
        import io
        from contextlib import redirect_stdout

        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--heartbeat", str(path), "--now", "yesterday"])
        assert code == EXIT_ERROR

    def test_a_usage_error_exits_one_not_two(self, tmp_path: Path) -> None:
        # argparse's default is 2, which collides with nexus_coord's "lease held".
        # A caller reading one number must never confuse the two tools.
        with pytest.raises(SystemExit) as exc:
            main(["--nonsense"])
        assert exc.value.code == EXIT_ERROR


class TestRememberRoundTrip:
    def test_remembering_then_reassessing_detects_a_stall(self, tmp_path: Path) -> None:
        # First observation: fresh, remembers the token. Second observation: same
        # token, still beating, but now old enough to be a wedge. This is the
        # two-invocation sequence a cron-driven supervisor actually performs.
        path = write_heartbeat(tmp_path / "hb.json", age=0, progress="stuck")
        code, _ = run(path, "--remember")
        assert code == EXIT_CONTINUE

        # Rewrite the same token, but backdate when it was set past the stall
        # window, while keeping the beat itself fresh.
        write_heartbeat(
            path,
            age=0,
            progress="stuck",
            progress_age=900 * 3 + 1,
        )
        code, payload = run(path, "--remember")
        assert code == EXIT_RECOVER
        assert payload["health"] == "STALLED"

    def test_a_changing_token_is_not_remembered_as_a_stall(self, tmp_path: Path) -> None:
        path = write_heartbeat(tmp_path / "hb.json", age=0, progress="step-1")
        run(path, "--remember")
        write_heartbeat(path, age=0, progress="step-2")
        code, payload = run(path, "--remember")
        assert code == EXIT_CONTINUE
        assert payload["health"] == "FRESH"


class TestDocumentedShapeStillDetectsStalls:
    """The heartbeat shape the module docstring documents must not be a blind spot.

    The docstring's example omits ``progress_since``. A watchdog that trusted the
    file alone could then never call a run STALLED -- the only reachable states
    are FRESH and EXPIRED -- so a run beating the same token forever looks healthy.
    That is the whole feature silently not working, and every test that set the
    field by hand would have missed it. These drive the CLI over the exact
    documented shape.
    """

    def test_no_progress_since_can_still_reach_stalled(self, tmp_path: Path) -> None:
        path = tmp_path / "hb.json"

        def documented_shape(beat_at: datetime) -> None:
            # Exactly the docstring's record: no progress_since. The run is still
            # beating (fresh beat_at) -- only its token never moves.
            path.write_text(
                json.dumps(
                    {
                        "holder": "elsewhere-1",
                        "beat_at": beat_at.isoformat(),
                        "progress": "PR#30",
                        "phase": "REVIEW",
                    }
                )
            )

        documented_shape(NOW)
        code, payload = run(path, "--remember")
        assert code == EXIT_CONTINUE
        assert payload["health"] == "FRESH"

        # Much later: the run is still beating on schedule (fresh beat), but its
        # progress token has not moved. Only the watcher's remembered first-sight
        # time can show the wedge -- the file has no progress_since to measure.
        later = NOW + timedelta(seconds=900 * 3 + 1)
        documented_shape(later)
        import io
        from contextlib import redirect_stdout

        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--heartbeat", str(path), "--now", later.isoformat(), "--remember"])
        payload = json.loads(buf.getvalue())
        assert code == EXIT_RECOVER
        assert payload["health"] == "STALLED"

    def test_a_malformed_sidecar_does_not_fabricate_a_stall(self, tmp_path: Path) -> None:
        # A corrupt ``.prev`` means "no earlier observation", not "stalled since
        # forever". Reading it as a first observation is the only safe choice.
        path = write_heartbeat(tmp_path / "hb.json", age=0, progress="p")
        path.with_suffix(".prev").write_text("not json at all")
        code, payload = run(path, "--remember")
        assert code == EXIT_CONTINUE
        assert payload["health"] == "FRESH"


class TestStampProgressContract:
    """Pin ``_stamp_progress`` directly.

    Today the stall branch's token-equality guard masks a wrong first-sight stamp
    for a *moved* token, so this could look like dead code. It is not: the stamp is
    the value the next assessment reasons about, and a refactor that loosens the
    equality guard would turn a wrong stamp into a fabricated stall. Testing the
    contract keeps that honest.
    """

    def test_an_explicit_progress_since_is_kept(self) -> None:
        from nexus_watch.cli import _stamp_progress

        stamped = NOW - timedelta(seconds=42)
        beat = Heartbeat(holder="h-1", beat_at=NOW, progress="p", progress_since=stamped)
        assert _stamp_progress(beat, None, NOW).progress_since == stamped

    def test_an_unchanged_token_keeps_its_first_sight_time(self) -> None:
        from nexus_watch.cli import _Observation, _stamp_progress

        first_seen = NOW - timedelta(seconds=500)
        beat = Heartbeat(holder="h-1", beat_at=NOW, progress="same")
        stamped = _stamp_progress(beat, _Observation("same", first_seen), NOW)
        assert stamped.progress_since == first_seen

    def test_a_moved_token_is_stamped_now_not_the_old_time(self) -> None:
        from nexus_watch.cli import _Observation, _stamp_progress

        beat = Heartbeat(holder="h-1", beat_at=NOW, progress="new")
        stamped = _stamp_progress(beat, _Observation("old", NOW - timedelta(seconds=500)), NOW)
        assert stamped.progress_since == NOW
