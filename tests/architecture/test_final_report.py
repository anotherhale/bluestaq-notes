"""The final report is a claim about this repository, so it is checkable.

A report that names artifacts which do not exist, or acceptance criteria that
are not met, is worse than no report: it is read as evidence. These tests hold
the report to the tree.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "docs/NEXUS/FINAL_REPORT.md"


@pytest.fixture(scope="module")
def report() -> str:
    if not REPORT.exists():
        pytest.skip("final report not present")
    return REPORT.read_text()


def test_the_report_exists_and_is_substantial(report: str) -> None:
    assert len(report) > 3000, "a final report this short is a placeholder"


@pytest.mark.parametrize(
    "path",
    [
        "tools/nexus_select",
        "tools/nexus_review",
        "tools/nexus_merge",
        "tools/nexus_cycle",
        "tools/nexus_resume",
        "tools/nexus_coord",
        ".agents/skills/nexus-agent-coordination/SKILL.md",
        ".agents/skills/themis-independent-pr-review/SKILL.md",
        "docs/NEXUS/branch-policy.json",
        "tests/architecture/test_branch_policy.py",
    ],
)
def test_every_artifact_the_report_names_exists(path: str) -> None:
    assert (ROOT / path).exists(), f"the report cites {path}, which is not in the tree"


def test_the_report_names_every_acceptance_criterion(report: str) -> None:
    # AC1..AC11 of issue #11. A report that skips one is a report with a hole in
    # it, and the hole is exactly where the unproven claim would sit.
    missing = [f"AC{n}" for n in range(1, 12) if f"| AC{n} |" not in report]
    assert not missing, f"the report has no row for {missing}"


def test_the_report_states_the_main_boundary(report: str) -> None:
    # The one claim an agent must never soften: it does not merge to main.
    assert "never merges to `main`" in report or "never merge" in report.lower()
    assert "owner" in report.lower()


def test_the_report_states_its_limitations(report: str) -> None:
    # A report with no limitations section is a sales pitch.
    assert "Limitation" in report
    lowered = report.lower()
    assert "not done" in lowered or "cannot" in lowered


def test_the_branch_policy_still_forbids_merging_main() -> None:
    # The report's §7 rests on this file; if the contract changes, the report is
    # wrong and this test says so rather than letting the prose drift.
    policy = json.loads((ROOT / "docs/NEXUS/branch-policy.json").read_text())
    assert policy["integration_branch"] == "ai-dev"
    assert "ai-dev" in policy["agent_may_merge_to"]
    assert "main" in policy["agent_must_never_merge_to"]
