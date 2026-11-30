"""The CLI is the boundary an automated caller touches, so its exit codes matter.

A shell loop branches on the number, never on the message. Each code below has to
mean exactly one thing, or the loop takes the wrong action -- retrying a broken
invocation, or continuing when it should stop.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nexus_select import cli


def world(tmp_path: Path, **kw: object) -> Path:
    path = tmp_path / "world.json"
    path.write_text(json.dumps(kw))
    return path


class TestExitCodes:
    def test_an_eligible_ticket_exits_zero(self, tmp_path: Path) -> None:
        path = world(
            tmp_path,
            tickets=[{"number": 11, "title": "t", "acceptance_criteria": 4}],
        )
        assert cli.main(["--input", str(path)]) == cli.EXIT_OK

    def test_nothing_eligible_exits_idle(self, tmp_path: Path) -> None:
        path = world(tmp_path, tickets=[{"number": 11, "title": "t", "state": "CLOSED"}])
        assert cli.main(["--input", str(path)]) == cli.EXIT_IDLE

    def test_an_empty_world_exits_idle(self, tmp_path: Path) -> None:
        path = world(tmp_path)
        assert cli.main(["--input", str(path)]) == cli.EXIT_IDLE

    def test_idle_is_distinct_from_error(self) -> None:
        # A loop that cannot tell "nothing to do" from "my invocation is broken"
        # will either retry forever or stop silently.
        assert cli.EXIT_IDLE != cli.EXIT_ERROR

    def test_a_stray_pr_to_main_exits_misdirected(self, tmp_path: Path) -> None:
        path = world(
            tmp_path,
            tickets=[{"number": 11, "title": "t", "acceptance_criteria": 4}],
            pull_requests=[
                {"number": 5, "head_branch": "h", "base_branch": "main", "ticket": None}
            ],
        )
        assert cli.main(["--input", str(path)]) == cli.EXIT_MISDIRECTED

    def test_misdirected_outranks_idle(self, tmp_path: Path) -> None:
        # A policy breach must be reported even when there is also nothing to do.
        path = world(
            tmp_path,
            pull_requests=[
                {"number": 5, "head_branch": "h", "base_branch": "main", "ticket": None}
            ],
        )
        assert cli.main(["--input", str(path)]) == cli.EXIT_MISDIRECTED

    def test_two_is_never_returned(self) -> None:
        # 2 means "lease held" in nexus_coord; sharing the number would let a typo
        # read as a lease conflict.
        assert 2 not in {
            cli.EXIT_OK,
            cli.EXIT_ERROR,
            cli.EXIT_IDLE,
            cli.EXIT_MISDIRECTED,
        }

    def test_a_usage_error_exits_one_not_argparse_two(self) -> None:
        with pytest.raises(SystemExit) as exc:
            cli.main(["--nonsense"])
        assert exc.value.code == cli.EXIT_ERROR


class TestInputValidation:
    def test_missing_file_exits_error(self, tmp_path: Path) -> None:
        assert cli.main(["--input", str(tmp_path / "nope.json")]) == cli.EXIT_ERROR

    def test_invalid_json_exits_error(self, tmp_path: Path) -> None:
        path = tmp_path / "bad.json"
        path.write_text("{not json")
        assert cli.main(["--input", str(path)]) == cli.EXIT_ERROR

    def test_a_non_object_document_exits_error(self, tmp_path: Path) -> None:
        path = tmp_path / "list.json"
        path.write_text("[]")
        assert cli.main(["--input", str(path)]) == cli.EXIT_ERROR

    def test_tickets_must_be_a_list(self, tmp_path: Path) -> None:
        path = world(tmp_path, tickets={"number": 1})
        assert cli.main(["--input", str(path)]) == cli.EXIT_ERROR

    def test_a_ticket_without_a_number_exits_error(self, tmp_path: Path) -> None:
        path = world(tmp_path, tickets=[{"title": "t"}])
        assert cli.main(["--input", str(path)]) == cli.EXIT_ERROR

    def test_a_boolean_acceptance_count_is_refused(self, tmp_path: Path) -> None:
        # True is an int in Python; treating it as a count of 1 would let a typo
        # make a ticket look checkable.
        path = world(tmp_path, tickets=[{"number": 1, "title": "t", "acceptance_criteria": True}])
        assert cli.main(["--input", str(path)]) == cli.EXIT_ERROR

    def test_a_string_acceptance_count_is_refused(self, tmp_path: Path) -> None:
        path = world(tmp_path, tickets=[{"number": 1, "title": "t", "acceptance_criteria": "3"}])
        assert cli.main(["--input", str(path)]) == cli.EXIT_ERROR

    def test_labels_must_be_a_list(self, tmp_path: Path) -> None:
        path = world(tmp_path, tickets=[{"number": 1, "title": "t", "labels": "blocked"}])
        assert cli.main(["--input", str(path)]) == cli.EXIT_ERROR

    def test_a_pr_ticket_link_must_be_an_integer_or_null(self, tmp_path: Path) -> None:
        path = world(
            tmp_path,
            pull_requests=[
                {"number": 1, "head_branch": "h", "base_branch": "ai-dev", "ticket": "11"}
            ],
        )
        assert cli.main(["--input", str(path)]) == cli.EXIT_ERROR

    def test_a_null_state_is_refused_not_coerced_to_a_string(self, tmp_path: Path) -> None:
        # `str(None)` is "None", which is not "OPEN", so a coerced null state
        # would silently read as CLOSED. Refusing is the honest answer: the input
        # is malformed, and the operator should fix the fetch rather than be told
        # a live ticket is closed.
        path = world(tmp_path, tickets=[{"number": 1, "title": "t", "state": None}])
        assert cli.main(["--input", str(path)]) == cli.EXIT_ERROR

    def test_a_numeric_state_is_refused(self, tmp_path: Path) -> None:
        path = world(tmp_path, tickets=[{"number": 1, "title": "t", "state": 1}])
        assert cli.main(["--input", str(path)]) == cli.EXIT_ERROR

    def test_a_null_base_branch_is_refused(self, tmp_path: Path) -> None:
        path = world(
            tmp_path,
            pull_requests=[{"number": 1, "head_branch": "h", "base_branch": None, "ticket": None}],
        )
        assert cli.main(["--input", str(path)]) == cli.EXIT_ERROR

    def test_a_non_string_label_is_refused(self, tmp_path: Path) -> None:
        path = world(tmp_path, tickets=[{"number": 1, "title": "t", "labels": [1]}])
        assert cli.main(["--input", str(path)]) == cli.EXIT_ERROR


class TestReportedDecision:
    def test_the_report_names_the_selected_ticket(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = world(
            tmp_path,
            tickets=[
                {"number": 1, "title": "first", "state": "CLOSED"},
                {"number": 2, "title": "second", "acceptance_criteria": 2},
            ],
        )
        cli.main(["--input", str(path)])
        payload = json.loads(capsys.readouterr().out)
        assert payload["decision"] == "SELECTED"
        assert payload["ticket"] == {"number": 2, "title": "second"}
        assert payload["integration_branch"] == "ai-dev"

    def test_the_report_explains_every_rejection(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # A coordinator that is told "idle" but not *why* will re-derive the
        # reasons by hand, which is the behaviour this tool exists to replace.
        path = world(
            tmp_path,
            tickets=[
                {"number": 1, "title": "a", "state": "CLOSED"},
                {"number": 2, "title": "b", "labels": ["blocked"]},
            ],
        )
        cli.main(["--input", str(path)])
        payload = json.loads(capsys.readouterr().out)
        assert payload["decision"] == "IDLE"
        reasons = {r["ticket"]: r["reason"] for r in payload["rejections"]}
        assert reasons == {1: "CLOSED", 2: "BLOCKED"}

    def test_the_report_lists_stray_pull_requests(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = world(
            tmp_path,
            pull_requests=[
                {"number": 5, "head_branch": "h", "base_branch": "main", "ticket": None}
            ],
        )
        cli.main(["--input", str(path)])
        payload = json.loads(capsys.readouterr().out)
        assert payload["stray_pull_requests"] == [{"number": 5, "base": "main"}]


def test_module_entry_point_exists() -> None:
    # The skill documents `python -m nexus_select`; without a __main__ that
    # documented command fails.
    from nexus_select import __main__ as entry

    assert entry.main is cli.main
