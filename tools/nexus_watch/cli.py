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


def _previous(path: Path) -> str | None:
    """The progress token from the last observation, if one was stored.

    Kept beside the heartbeat as ``<heartbeat>.prev``: the watcher writes it after
    each assessment, so the next run of the watcher can tell a moving run from a
    beating-but-stuck one.
    """
    if not path.exists():
        return None
    token = path.read_text().strip()
    return token or None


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

    try:
        beat = _load(args.heartbeat)
        now = datetime.fromisoformat(args.now) if args.now else datetime.now().astimezone()
        previous = _previous(args.heartbeat.with_suffix(".prev"))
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
        args.heartbeat.with_suffix(".prev").write_text(beat.progress + "\n")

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
