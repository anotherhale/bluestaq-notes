"""The CLI must map a decision to a code a caller cannot misread.

The hazard is a code collision: if BLOCKED returned 0 like RETRY, a caller would
treat "another run holds this" as "try again" and start duplicate work.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from nexus_retry import cli


def _write(tmp_path: Path, payload: dict[str, object]) -> Path:
    path = tmp_path / "in.json"
    path.write_text(json.dumps(payload))
    return path


class TestExitCodes:
    def test_retry_is_zero(self, tmp_path: Path) -> None:
        path = _write(
            tmp_path,
            {"failure": {"kind": "TRANSIENT", "fingerprint": "e1"}, "attempt": 1},
        )
        assert cli.main(["--input", str(path)]) == 0

    def test_escalate_is_seven(self, tmp_path: Path) -> None:
        path = _write(
            tmp_path,
            {"failure": {"kind": "COMMAND_FAILED", "fingerprint": "e1"}, "attempt": 1},
        )
        assert cli.main(["--input", str(path)]) == 7

    def test_the_codes_are_disjoint_from_the_other_tools(self) -> None:
        # nexus_resume uses 0/1/6/7/8/9; nexus_cycle uses 0/1/6/7. BLOCKED=4 is
        # new and must not collide with any meaning those tools assign.
        assert cli.EXIT_BLOCKED == 4
        assert cli.EXIT_BLOCKED not in {0, 1, 6, 7, 8, 9}

    def test_blocked_is_four_not_retry(self, tmp_path: Path) -> None:
        # The bug this guards: BLOCKED returning 0, so a caller reads "another run
        # holds this" as "try again" and starts duplicate work.
        path = _write(
            tmp_path,
            {"failure": {"kind": "DUPLICATE_WORK", "fingerprint": "e1"}, "attempt": 1},
        )
        assert cli.main(["--input", str(path)]) == 4


class TestCoercion:
    """A wrong type must be an error, never silently coerced to a retry."""

    def test_a_string_attempt_is_refused(self, tmp_path: Path) -> None:
        path = _write(
            tmp_path,
            {"failure": {"kind": "TRANSIENT", "fingerprint": "e1"}, "attempt": "1"},
        )
        assert cli.main(["--input", str(path)]) == 1

    def test_a_bool_attempt_is_refused(self, tmp_path: Path) -> None:
        # isinstance(True, int) is True; a bool attempt must not slip through.
        path = _write(
            tmp_path,
            {"failure": {"kind": "TRANSIENT", "fingerprint": "e1"}, "attempt": True},
        )
        assert cli.main(["--input", str(path)]) == 1

    def test_an_unknown_kind_is_refused(self, tmp_path: Path) -> None:
        path = _write(
            tmp_path,
            {"failure": {"kind": "NOT_A_KIND", "fingerprint": "e1"}, "attempt": 1},
        )
        assert cli.main(["--input", str(path)]) == 1

    def test_a_missing_fingerprint_is_refused(self, tmp_path: Path) -> None:
        path = _write(tmp_path, {"failure": {"kind": "TRANSIENT"}, "attempt": 1})
        assert cli.main(["--input", str(path)]) == 1

    def test_a_non_object_input_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "in.json"
        path.write_text("[1, 2, 3]")
        assert cli.main(["--input", str(path)]) == 1

    def test_missing_file_is_an_error_not_a_crash(self, tmp_path: Path) -> None:
        assert cli.main(["--input", str(tmp_path / "nope.json")]) == 1


class TestTheDocumentedInvocation:
    def test_python_m_nexus_retry_works(self, tmp_path: Path) -> None:
        # The skill documents `python -m nexus_retry`. nexus_resume once shipped
        # without a __main__ and this exact invocation failed; pin it.
        #
        # `pythonpath` in pytest config does not reach a child process, so the
        # interpreter is given the tools directory explicitly. Without this the
        # test passes only where PYTHONPATH happens to be exported -- the very
        # local/CI divergence that hid the collection break.
        path = _write(
            tmp_path,
            {"failure": {"kind": "TRANSIENT", "fingerprint": "e1"}, "attempt": 1},
        )
        tools = Path(__file__).resolve().parents[2] / "tools"
        env = {**os.environ, "PYTHONPATH": str(tools)}
        proc = subprocess.run(
            [sys.executable, "-m", "nexus_retry", "--input", str(path)],
            capture_output=True,
            text=True,
            env=env,
        )
        assert proc.returncode == 0, proc.stderr
        assert json.loads(proc.stdout)["decision"] == "RETRY"
