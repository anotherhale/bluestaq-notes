"""The CLI is how the loop calls recovery, so its exit codes are a contract."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nexus_resume import cli


def run(tmp_path: Path, payload: object) -> tuple[int, dict[str, object]]:
    path = tmp_path / "in.json"
    path.write_text(json.dumps(payload))
    import contextlib
    import io

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = cli.main(["--input", str(path)])
    return code, json.loads(buf.getvalue())


def test_continue_task_exits_9(tmp_path: Path) -> None:
    code, out = run(
        tmp_path,
        {
            "checkpoint": {"active_task": "NEX-115 -- interrupted"},
            "tickets": [],
            "pull_requests": [],
        },
    )
    assert code == 9
    assert out["action"] == "CONTINUE_TASK"


def test_continue_pr_exits_8(tmp_path: Path) -> None:
    code, out = run(
        tmp_path,
        {
            "checkpoint": {},
            "pull_requests": [{"number": 4, "head_branch": "b", "base_branch": "ai-dev"}],
        },
    )
    assert code == 8
    assert out["pr"] == 4


def test_start_exits_0(tmp_path: Path) -> None:
    code, out = run(
        tmp_path,
        {
            "checkpoint": {"active_task": None},
            "tickets": [{"number": 7, "title": "t", "acceptance_criteria": 1}],
        },
    )
    assert code == 0
    assert out["ticket"] == 7


def test_idle_exits_6(tmp_path: Path) -> None:
    code, out = run(tmp_path, {"checkpoint": {}, "tickets": [], "pull_requests": []})
    assert code == 6
    assert out["action"] == "IDLE"


def test_escalate_exits_7(tmp_path: Path) -> None:
    code, out = run(
        tmp_path,
        {
            "checkpoint": {},
            "pull_requests": [
                {"number": 4, "head_branch": "a", "base_branch": "ai-dev"},
                {"number": 5, "head_branch": "b", "base_branch": "ai-dev"},
            ],
        },
    )
    assert code == 7
    assert out["action"] == "ESCALATE"


def test_a_blank_active_task_is_an_error_not_idle(tmp_path: Path) -> None:
    # The dangerous coercion: blank read as "nothing active" restarts the work.
    code, out = run(tmp_path, {"checkpoint": {"active_task": "  "}})
    assert code == 1
    assert "error" in out


def test_a_non_string_active_task_is_an_error_not_idle(tmp_path: Path) -> None:
    # A number or object here must not be coerced to None: None means "nothing
    # active", which is the restart hazard in its purest form.
    code, out = run(tmp_path, {"checkpoint": {"active_task": 123}})
    assert code == 1
    assert "error" in out


def test_a_null_state_is_an_error(tmp_path: Path) -> None:
    code, _ = run(
        tmp_path,
        {"checkpoint": {}, "tickets": [{"number": 1, "title": "t", "state": None}]},
    )
    assert code == 1


def test_a_missing_input_file_is_an_error(tmp_path: Path) -> None:
    import contextlib
    import io

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = cli.main(["--input", str(tmp_path / "nope.json")])
    assert code == 1


def test_the_documented_module_invocation_works(tmp_path: Path) -> None:
    # The skill tells the loop to run `python -m nexus_resume`. Without a
    # __main__.py that fails with "No module named nexus_resume.__main__", which
    # is a broken instruction the unit tests above cannot see.
    #
    # The child interpreter is given the tools directory explicitly: pytest's
    # `pythonpath` setting does not reach a subprocess, so relying on it (or on
    # an exported PYTHONPATH) made this pass locally and fail in CI.
    import os
    import subprocess
    import sys

    tools = Path(__file__).resolve().parents[2] / "tools"
    path = tmp_path / "in.json"
    path.write_text(json.dumps({"checkpoint": {"active_task": "NEX-115"}, "tickets": []}))
    result = subprocess.run(
        [sys.executable, "-m", "nexus_resume", "--input", str(path)],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[2],
        env={**os.environ, "PYTHONPATH": str(tools)},
    )
    assert result.returncode == 9, result.stderr
    assert "CONTINUE_TASK" in result.stdout


@pytest.mark.parametrize(
    ("action", "expected"),
    [("START", 0), ("CONTINUE_PR", 8), ("CONTINUE_TASK", 9), ("IDLE", 6), ("ESCALATE", 7)],
)
def test_every_action_has_a_distinct_code(action: str, expected: int) -> None:
    codes = {a.value: c for a, c in cli._ACTION_CODES.items()}
    assert codes[action] == expected
    assert len(set(codes.values())) == len(codes)
