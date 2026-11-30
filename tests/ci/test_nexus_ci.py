"""The definition of "CI is green", shared by both gates (issue #27).

The property under test is that every answer short of an unambiguous pass is
non-green. The failure this guards against is real: PRs #22 and #23 merged into
``ai-dev`` over a failing backend, and both were recorded as verified, because
nothing in the merge path asked whether CI had passed.

These are pure mapping tests -- no git, no network. The observation boundary is
injected and exercised separately in the CLI tests.
"""

from __future__ import annotations

import json
import subprocess

import pytest

from nexus_ci import (
    CiError,
    CiState,
    from_gh_output,
    observe_ci,
    parse_rollup,
    read_ci,
)

SUCCESS = {"status": "COMPLETED", "conclusion": "SUCCESS"}
FAILURE = {"status": "COMPLETED", "conclusion": "FAILURE"}


def rollup(*checks: object) -> dict[str, object]:
    return {"statusCheckRollup": list(checks)}


class TestTheDefinitionOfGreen:
    def test_every_check_succeeding_is_green(self) -> None:
        assert parse_rollup(rollup(SUCCESS, SUCCESS)) is CiState.GREEN

    def test_one_failure_is_red(self) -> None:
        assert parse_rollup(rollup(SUCCESS, FAILURE)) is CiState.RED

    @pytest.mark.parametrize(
        "conclusion",
        ["FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE"],
    )
    def test_every_failing_conclusion_is_red(self, conclusion: str) -> None:
        # A run that never really executed is not a passing run, so these are RED
        # rather than UNKNOWN: the build was attempted and did not succeed.
        check = {"status": "COMPLETED", "conclusion": conclusion}
        assert parse_rollup(rollup(check)) is CiState.RED

    def test_no_checks_configured_is_unknown(self) -> None:
        # Silence is not success. A repository with no CI has not passed CI, and
        # treating an empty rollup as green is exactly how #22/#23 got through.
        assert parse_rollup(rollup()) is CiState.UNKNOWN

    def test_a_missing_rollup_key_is_unknown(self) -> None:
        # ``gh`` omits the key entirely when there are no checks at all.
        assert parse_rollup({}) is CiState.UNKNOWN

    def test_a_pending_check_is_not_green(self) -> None:
        # A CheckRun in flight: status IN_PROGRESS, conclusion null. Pending is
        # not a pass yet.
        pending = {"status": "IN_PROGRESS", "conclusion": None}
        assert parse_rollup(rollup(pending)) is CiState.UNKNOWN

    def test_a_skipped_check_is_not_green(self) -> None:
        # A skipped gate is not a satisfied gate.
        skipped = {"status": "COMPLETED", "conclusion": "SKIPPED"}
        assert parse_rollup(rollup(skipped)) is CiState.UNKNOWN

    def test_a_neutral_check_is_not_green(self) -> None:
        neutral = {"status": "COMPLETED", "conclusion": "NEUTRAL"}
        assert parse_rollup(rollup(neutral)) is CiState.UNKNOWN

    def test_a_legacy_status_context_is_read(self) -> None:
        # StatusContext entries carry ``state`` rather than status/conclusion.
        assert parse_rollup(rollup({"state": "SUCCESS"})) is CiState.GREEN
        assert parse_rollup(rollup({"state": "FAILURE"})) is CiState.RED
        assert parse_rollup(rollup({"state": "PENDING"})) is CiState.UNKNOWN

    def test_red_outranks_unknown(self) -> None:
        # A definite failure must not be softened to "unknown" by a neighbour that
        # is merely pending, or a red build would report as merely unobserved.
        pending = {"status": "IN_PROGRESS", "conclusion": None}
        assert parse_rollup(rollup(pending, FAILURE)) is CiState.RED


class TestMalformedPayloadsAreRefused:
    """A payload that cannot be read is not evidence of a passing build."""

    def test_a_non_object_payload_raises(self) -> None:
        with pytest.raises(CiError, match="must be an object"):
            parse_rollup(["not", "a", "dict"])

    def test_a_non_list_rollup_raises(self) -> None:
        with pytest.raises(CiError, match="must be a list"):
            parse_rollup({"statusCheckRollup": "green"})

    def test_a_non_object_check_raises(self) -> None:
        with pytest.raises(CiError, match="must be an object"):
            parse_rollup(rollup("SUCCESS"))

    def test_a_check_with_no_state_raises(self) -> None:
        # An entry that says nothing at all is a broken query, not a passing check.
        with pytest.raises(CiError, match="neither a conclusion nor a state"):
            parse_rollup(rollup({"name": "mystery"}))

    def test_unparseable_json_raises(self) -> None:
        with pytest.raises(CiError, match="unparseable JSON"):
            from_gh_output("not json")


class _FakeRun:
    def __init__(self, stdout: str = "", returncode: int = 0, stderr: str = "") -> None:
        self.stdout = stdout
        self.returncode = returncode
        self.stderr = stderr
        self.calls: list[list[str]] = []

    def __call__(self, argv: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
        self.calls.append(argv)
        return subprocess.CompletedProcess(argv, self.returncode, self.stdout, self.stderr)


class TestObservation:
    def test_it_reads_the_rollup_for_the_given_pr(self) -> None:
        fake = _FakeRun(json.dumps(rollup(SUCCESS)))
        assert read_ci(26, runner=fake) is CiState.GREEN
        assert fake.calls[0][:4] == ["gh", "pr", "view", "26"]
        assert any("statusCheckRollup" in arg for arg in fake.calls[0])

    def test_the_observed_head_comes_from_the_same_call_as_the_state(self) -> None:
        # The state and the commit it describes must not be separable. Reading them
        # from different sources is how a green build of an old commit certifies a
        # new head that was pushed between the two reads.
        payload = {"statusCheckRollup": [SUCCESS], "headRefOid": "a" * 40}
        fake = _FakeRun(json.dumps(payload))
        observation = observe_ci(26, runner=fake)
        assert observation.state is CiState.GREEN
        assert observation.head == "a" * 40
        assert len(fake.calls) == 1
        assert any("headRefOid" in arg for arg in fake.calls[0])

    def test_a_missing_head_is_reported_as_absent_not_invented(self) -> None:
        fake = _FakeRun(json.dumps({"statusCheckRollup": [SUCCESS]}))
        assert observe_ci(26, runner=fake).head is None

    def test_a_failed_gh_call_raises_rather_than_guessing(self) -> None:
        # A broken observation is a broken gate. Reporting UNKNOWN would be safe
        # but would hide that the query itself failed, so the caller must see it.
        fake = _FakeRun(returncode=1, stderr="HTTP 404")
        with pytest.raises(CiError, match="HTTP 404"):
            read_ci(26, runner=fake)

    def test_a_failed_gh_call_with_no_stderr_still_names_the_exit_status(self) -> None:
        # gh can fail with empty stderr. An error whose message is empty tells the
        # operator nothing about what broke.
        fake = _FakeRun(returncode=137, stderr="   ")
        with pytest.raises(CiError, match="137"):
            read_ci(26, runner=fake)
