"""``python -m nexus_watch`` -- is the run healthy, as an exit code.

Exit codes continue the sequence the other tools use, so a caller reading one
number never has to guess which tool produced it:

- ``0``  CONTINUE  -- healthy; do not start a second run.
- ``12`` RECOVER   -- start a fresh session and run ``nexus_resume``.
- ``13`` ESCALATE  -- the heartbeat is self-contradictory; a human looks.
- ``1``  error     -- the input is malformed.

``12`` and ``13`` are deliberately new numbers rather than reusing ``7``
(escalate) or ``8`` (continue): a supervisor's verdict is a different question
from a cycle's, and a caller that conflates "recover" with "continue a PR" would
resume the wrong way. ``13`` is not folded into ``7`` because the operator's next
step differs -- a corrupt heartbeat is a state repair, not a work escalation.

The tool reads the heartbeat and the clock; it does not start anything. Its job
ends at the verdict.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import NoReturn

from . import (
    DEFAULT_STALL_FACTOR,
    DEFAULT_TTL_SECONDS,
    Heartbeat,
    WatchAction,
    WatchError,
    assess,
    parse_heartbeat,
)

EXIT_CONTINUE = 0
EXIT_ERROR = 1
EXIT_RECOVER = 12
EXIT_ESCALATE = 13

_ACTION_CODES = {
    WatchAction.CONTINUE: EXIT_CONTINUE,
    WatchAction.RECOVER: EXIT_RECOVER,
    WatchAction.ESCALATE: EXIT_ESCALATE,
}


@dataclass(frozen=True)
class _Observation:
    """The progress token seen last time, and when it was first seen.

    ``first_seen`` is what lets the watcher measure a stall even when the
    heartbeat writer omits ``progress_since``. Without it, a documented-shape
    heartbeat (no ``progress_since``) can only ever be FRESH or EXPIRED: the
    token's age is unmeasurable, so a run beating the same token forever is never
    called stalled. The watcher stamps it itself on first sight instead of
    assuming the writer did.
    """

    token: str
    first_seen: datetime


class _Parser(argparse.ArgumentParser):
    """An ArgumentParser whose usage errors exit 1, not argparse's default 2."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise SystemExit(EXIT_ERROR)


def _emit(payload: dict[str, object]) -> None:
    print(json.dumps(payload, sort_keys=True))


def _load(path: Path) -> Heartbeat | None:
    """Read the heartbeat file, or ``None`` when it does not exist.

    A missing file is ``ABSENT`` -- a fact to report -- not an error. A file that
    exists but cannot be read is an error: it means state was written badly, and
    guessing around that is how a corrupt heartbeat becomes a duplicated run.
    """
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise WatchError(f"heartbeat at {path} is not valid JSON: {exc}") from exc
    return parse_heartbeat(raw)


def _load_observation(path: Path) -> _Observation | None:
    """Read the last observation, or ``None`` if there is not a usable one.

    Written by a previous ``--remember``. A missing or malformed sidecar is not an
    error: it only means the watcher has no earlier token to compare against, and
    the run is assessed as a first observation. Guessing a ``first_seen`` here
    would fabricate a stall window out of nothing.
    """
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text())
        token = raw["progress"]
        first_seen = datetime.fromisoformat(raw["first_seen"])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None
    if not isinstance(token, str) or not token.strip() or first_seen.tzinfo is None:
        return None
    return _Observation(token=token, first_seen=first_seen)


def _stamp_progress(beat: Heartbeat, observation: _Observation | None, now: datetime) -> Heartbeat:
    """Fill ``progress_since`` from the watcher's own record when it is missing.

    The heartbeat writer is not required to stamp the token: a watcher that only
    trusted the file would be blind to a stall in the documented shape. If the
    token is unchanged since the last observation, the earlier first-sight time is
    the truth; if it moved, this beat is the token's first sight.
    """
    if beat.progress_since is not None:
        return beat
    if observation is not None and observation.token == beat.progress:
        return replace(beat, progress_since=observation.first_seen)
    return replace(beat, progress_since=now)


def main(argv: list[str] | None = None) -> int:
    parser = _Parser(prog="nexus-watch", description=__doc__)
    parser.add_argument(
        "--heartbeat",
        type=Path,
        default=Path("docs/NEXUS/heartbeat.json"),
        help="path to the heartbeat file (default: docs/NEXUS/heartbeat.json)",
    )
    parser.add_argument(
        "--ttl",
        type=int,
        default=DEFAULT_TTL_SECONDS,
        help=f"seconds a beat stays believable (default: {DEFAULT_TTL_SECONDS})",
    )
    parser.add_argument(
        "--stall-factor",
        type=int,
        default=DEFAULT_STALL_FACTOR,
        help=(
            f"TTLs of unchanged progress before a run is stalled (default: {DEFAULT_STALL_FACTOR})"
        ),
    )
    parser.add_argument(
        "--now",
        help="assess as of this ISO-8601 instant instead of the wall clock (for replay)",
    )
    parser.add_argument(
        "--remember",
        action="store_true",
        help="store this observation's progress token for the next assessment",
    )
    args = parser.parse_args(argv)

    sidecar = args.heartbeat.with_suffix(".prev")
    try:
        beat = _load(args.heartbeat)
        now = datetime.fromisoformat(args.now) if args.now else datetime.now().astimezone()
        observation = _load_observation(sidecar)
        previous = observation.token if observation is not None else None
        if beat is not None:
            beat = _stamp_progress(beat, observation, now)
        verdict = assess(
            beat,
            now,
            ttl_seconds=args.ttl,
            stall_factor=args.stall_factor,
            previous_progress=previous,
        )
    except (WatchError, ValueError) as exc:
        _emit({"error": str(exc)})
        return EXIT_ERROR

    if args.remember and beat is not None:
        # Keep the token's original first-sight time while it is unchanged, so the
        # next run measures the stall from when progress actually stopped.
        if observation is not None and observation.token == beat.progress:
            first_seen = observation.first_seen
        else:
            first_seen = now
        sidecar.write_text(
            json.dumps({"progress": beat.progress, "first_seen": first_seen.isoformat()})
        )

    _emit(
        {
            "health": verdict.health.value,
            "action": verdict.action.value,
            "reason": verdict.reason,
            "age_seconds": verdict.age_seconds,
            "ttl_seconds": args.ttl,
            "holder": beat.holder if beat else None,
            "phase": beat.phase if beat else None,
        }
    )
    return _ACTION_CODES[verdict.action]


if __name__ == "__main__":
    raise SystemExit(main())
