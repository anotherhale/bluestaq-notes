"""The exit code is the loop's instruction. It must not be ambiguous.

A caller branches on the number, so ``6`` (idle) read as ``0`` (start) would make
the loop pick up work that does not exist, and ``7`` (escalate) read as ``6``
would silently stop on a blocked PR.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nexus_cycle import cli

A = "a" * 40


def world(tmp_path: Path, **kw: object) -> Path:
    path = tmp_path / "world.json"
    path.write_text(json.dumps(kw))
    return path


def approve(pr: int, sha: str = A) -> dict[str, object]:
    return {
        "sha": sha,
        "verdict": "APPROVE",
        "reviewer": "THEMIS",
        "pr": pr,
        "validation": [{"command": "pytest", "exit_code": 0, "ran": True}],
        "requirements": [{"text": "works", "satisfied": True}],
    }


def test_an_empty_backlog_exits_idle(tmp_path: Path) -> None:
    assert cli.main(["--input", str(world(tmp_path, tickets=[], pull_requests=[]))]) == (
        cli.EXIT_IDLE
    )


def test_an_eligible_ticket_exits_start(tmp_path: Path) -> None:
    path = world(tmp_path, tickets=[{"number": 7, "title": "t", "acceptance_criteria": 2}])
    assert cli.main(["--input", str(path)]) == cli.EXIT_START


def test_an_approved_pr_exits_merge(tmp_path: Path) -> None:
    path = world(
        tmp_path,
        tickets=[],
        pull_requests=[{"number": 4, "head_branch": "h", "base_branch": "ai-dev"}],
        reviews=[approve(4)],
        heads={"4": A},
        ci={"4": "GREEN"},
    )
    assert cli.main(["--input", str(path)]) == cli.EXIT_MERGE


def test_an_unreviewed_pr_exits_review(tmp_path: Path) -> None:
    path = world(
        tmp_path,
        tickets=[],
        pull_requests=[{"number": 4, "head_branch": "h", "base_branch": "ai-dev"}],
        heads={"4": A},
        ci={"4": "GREEN"},
    )
    assert cli.main(["--input", str(path)]) == cli.EXIT_REVIEW


def test_an_exhausted_pr_exits_escalate(tmp_path: Path) -> None:
    reviews = []
    for i, sha in enumerate(("1" * 40, "2" * 40, "3" * 40, "4" * 40)):
        reviews.append(
            {
                "sha": sha,
                "verdict": "REJECT",
                "reviewer": "THEMIS",
                "pr": 4,
                "findings": [{"severity": "HIGH", "title": f"x{i}"}],
            }
        )
    path = world(
        tmp_path,
        tickets=[],
        pull_requests=[{"number": 4, "head_branch": "h", "base_branch": "ai-dev"}],
        reviews=reviews,
        heads={"4": "4" * 40},
        ci={"4": "GREEN"},
    )
    assert cli.main(["--input", str(path)]) == cli.EXIT_ESCALATE


def test_the_codes_are_distinct_and_avoid_reserved_numbers() -> None:
    codes = {
        cli.EXIT_START,
        cli.EXIT_ERROR,
        cli.EXIT_MERGE,
        cli.EXIT_REVIEW,
        cli.EXIT_CI_NOT_GREEN,
        cli.EXIT_IDLE,
        cli.EXIT_ESCALATE,
    }
    assert len(codes) == 7
    assert 2 not in codes, "2 means lease-held in nexus_coord"
    assert 3 not in codes, "3 means no-task in nexus_coord"


def test_a_red_build_exits_eleven(tmp_path: Path) -> None:
    path = world(
        tmp_path,
        tickets=[],
        pull_requests=[{"number": 4, "head_branch": "h", "base_branch": "ai-dev"}],
        reviews=[approve(4)],
        heads={"4": A},
        ci={"4": "RED"},
    )
    assert cli.main(["--input", str(path)]) == cli.EXIT_CI_NOT_GREEN


def test_an_unobserved_build_is_not_a_pass(tmp_path: Path) -> None:
    path = world(
        tmp_path,
        tickets=[],
        pull_requests=[{"number": 4, "head_branch": "h", "base_branch": "ai-dev"}],
        reviews=[approve(4)],
        heads={"4": A},
        ci={"4": "UNKNOWN"},
    )
    assert cli.main(["--input", str(path)]) == cli.EXIT_CI_NOT_GREEN


def test_an_unrecognised_ci_value_is_refused_not_coerced(tmp_path: Path) -> None:
    # Coercing a typo'd state could read as green, which is the false pass of #27.
    path = world(
        tmp_path,
        tickets=[],
        pull_requests=[{"number": 4, "head_branch": "h", "base_branch": "ai-dev"}],
        reviews=[approve(4)],
        heads={"4": A},
        ci={"4": "GREENISH"},
    )
    assert cli.main(["--input", str(path)]) == cli.EXIT_ERROR


def test_a_null_state_is_refused_not_coerced(tmp_path: Path) -> None:
    # str(None) is "None", which is not "OPEN" and reads as CLOSED -- a live ticket
    # silently retired.
    path = world(tmp_path, tickets=[{"number": 1, "title": "t", "state": None}])
    assert cli.main(["--input", str(path)]) == cli.EXIT_ERROR


def test_a_missing_head_for_an_open_pr_is_an_error(tmp_path: Path) -> None:
    path = world(
        tmp_path,
        tickets=[],
        pull_requests=[{"number": 4, "head_branch": "h", "base_branch": "ai-dev"}],
    )
    assert cli.main(["--input", str(path)]) == cli.EXIT_ERROR


def test_a_malformed_world_is_an_error_not_idle(tmp_path: Path) -> None:
    # The dangerous failure: a parse error reported as "nothing to do" would end
    # the mission while work remained.
    path = tmp_path / "w.json"
    path.write_text("not json")
    assert cli.main(["--input", str(path)]) == cli.EXIT_ERROR


def test_a_usage_error_exits_one(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main([])
    assert exc.value.code == cli.EXIT_ERROR


def test_the_report_names_the_action(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cli.main(["--input", str(world(tmp_path, tickets=[], pull_requests=[]))])
    payload = json.loads(capsys.readouterr().out)
    assert payload["action"] == "IDLE"
    assert payload["reason"]


def test_the_module_entry_point_exists() -> None:
    from nexus_cycle import __main__ as entry

    assert entry.main is cli.main
