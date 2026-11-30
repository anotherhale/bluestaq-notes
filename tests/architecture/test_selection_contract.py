"""Selection must be enforced by a mechanism, not by the coordinator's memory.

Issue #11 AC4 says autonomous selection avoids blocked/duplicate/in-progress
tickets and opens PRs against ``ai-dev``. ``tools/nexus_select`` decides that
mechanically; this file checks the seam between the mechanism and the guidance a
coordinator is given, because the failure mode on this issue has always been the
two halves drifting apart while each stayed individually plausible.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SELECT_PKG = ROOT / "tools" / "nexus_select"


def test_the_selection_mechanism_exists() -> None:
    assert (SELECT_PKG / "__init__.py").is_file(), (
        "tools/nexus_select is the enforcement of AC4; if it is gone the selection "
        "rule is prose again"
    )


def test_the_mechanism_is_type_checked() -> None:
    # tools/ is on mypy_path and the package must be listed, or it silently goes
    # unchecked while mypy stays green.
    pyproject = (ROOT / "pyproject.toml").read_text()
    assert '"nexus_select"' in pyproject, (
        "nexus_select must be in [tool.mypy] packages, or it is never type-checked"
    )


def test_the_mechanism_has_no_git_or_network_dependency() -> None:
    # Selection must stay a pure decision over plain data. Fetching issues belongs
    # to the caller; a subprocess here would make eligibility depend on which ref
    # or API response happened to be available.
    tree = ast.parse((SELECT_PKG / "__init__.py").read_text())
    imported = {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        (node.module or "").split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
    }
    forbidden = {"subprocess", "socket", "urllib", "http", "requests", "git"}
    assert not (imported & forbidden), (
        f"selection must not reach git or the network; it imported {sorted(imported & forbidden)}"
    )


def test_the_integration_branch_is_ai_dev() -> None:
    # AC4's PR-targeting half. A constant, so the value is checkable rather than
    # described.
    from nexus_select import INTEGRATION_BRANCH

    assert INTEGRATION_BRANCH == "ai-dev"


def test_every_ineligibility_reason_is_reachable() -> None:
    # A reason nobody can produce is a reason nobody tests. This asserts each one
    # is real by constructing the scenario that triggers it.
    from nexus_select import Ineligible, PullRequest, Ticket, select

    def reason(ticket: Ticket, prs: list[PullRequest] | None = None) -> Ineligible | None:
        return select([ticket], prs or []).reason_for(ticket.number)

    base = {"number": 1, "title": "t", "acceptance_criteria": 1}
    observed = {
        reason(Ticket(**{**base, "state": "CLOSED"})),  # type: ignore[arg-type]
        reason(Ticket(**base), [PullRequest(1, "h", "ai-dev", 1)]),  # type: ignore[arg-type]
        reason(Ticket(**{**base, "labels": ("blocked",)})),  # type: ignore[arg-type]
        reason(Ticket(**{**base, "acceptance_criteria": 0})),  # type: ignore[arg-type]
        select([Ticket(**base)], [], done=frozenset({1})).reason_for(1),  # type: ignore[arg-type]
    }
    assert observed == set(Ineligible)


def test_the_coordination_skill_names_the_selection_mechanism() -> None:
    # If the skill stops pointing at nexus_select, coordinators go back to
    # applying eligibility rules by eye -- the arrangement that duplicates work.
    skill = ROOT / ".agents" / "skills" / "nexus-agent-coordination" / "SKILL.md"
    text = skill.read_text()
    assert "nexus_select" in text, (
        "the coordination skill must tell coordinators to ask tools/nexus_select "
        "rather than decide eligibility by reading the backlog"
    )
    assert "3` — idle" in text or "3` - idle" in text, (
        "the skill must document the idle exit code, since that is what tells a "
        "loop to stop rather than invent work"
    )


def test_a_fully_eligible_ticket_is_selected() -> None:
    # The positive control. Without it, a helper that refused everything would
    # satisfy every negative assertion above.
    from nexus_select import Ticket, select

    ticket = Ticket(number=1, title="t", acceptance_criteria=1)
    selection = select([ticket], [])
    assert selection.chosen is ticket
