"""The merge must verify itself, not rely on the coordinator remembering to look.

Issue #11 AC8 says NEXUS safely merges to ``ai-dev`` and verifies the merge. The
verification was a manual habit: run ``git ls-remote``, compare ``main``, record
success. A habit has no exit code and cannot fail a gate, which is how a merge
into ``main`` could be recorded as delivered.

``tools/nexus_merge`` is the mechanism. This file checks the seam between it and
the guidance, because the recurring defect on issue #11 is the two halves drifting
apart while each stays individually plausible.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MERGE_PKG = ROOT / "tools" / "nexus_merge"
SKILL = ROOT / ".agents" / "skills" / "nexus-agent-coordination" / "SKILL.md"


def test_the_merge_mechanism_exists() -> None:
    assert (MERGE_PKG / "__init__.py").is_file(), (
        "tools/nexus_merge is the enforcement of AC8; without it the post-merge "
        "check is an operator habit again"
    )


def test_the_mechanism_is_type_checked() -> None:
    pyproject = (ROOT / "pyproject.toml").read_text()
    assert '"nexus_merge"' in pyproject, (
        "nexus_merge must be in [tool.mypy] packages, or it is never type-checked"
    )


def test_the_decision_module_is_pure() -> None:
    # Verification must be a decision over observed refs, not a second git client.
    # If it resolved refs itself it could be pointed at a convenient answer.
    tree = ast.parse((MERGE_PKG / "__init__.py").read_text())
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    forbidden = imported & {"subprocess", "requests", "httpx", "socket", "urllib"}
    assert not forbidden, f"the decision module must stay pure; found {sorted(forbidden)}"


def test_the_ref_read_uses_ls_remote_not_rev_parse() -> None:
    # This clone's fetch refspec maps only refs/heads/main, so origin/<branch> can
    # be a frozen snapshot that agrees with itself while being wrong. ls-remote
    # asks the remote. The distinction has already cost this repository a wrong
    # conclusion once.
    source = (MERGE_PKG / "cli.py").read_text()
    assert '"ls-remote"' in source
    assert '"rev-parse"' not in source, (
        "rev-parse on a possibly stale ref is exactly the hazard this tool exists to avoid"
    )


def test_the_exit_codes_do_not_collide_with_lease_held() -> None:
    # 2 means "lease held" in nexus_coord; reusing it here would make two very
    # different conditions indistinguishable to a caller.
    source = (MERGE_PKG / "cli.py").read_text()
    assert "EXIT_WRONG_BASE = 9" in source
    assert "EXIT_RELEASE_MOVED = 10" in source
    assert "= 2\n" not in source


def test_the_guidance_names_the_mechanism() -> None:
    # Prose that still says "run ls-remote and check main" is the habit. The
    # coordinator must be pointed at the tool that decides it.
    text = SKILL.read_text()
    assert "nexus_merge" in text, (
        "the coordination skill must name nexus_merge, or a coordinator following "
        "it will verify merges by hand again"
    )
    assert "WRONG_BASE" in text, "the skill must name the breach it must not record as success"


def test_the_guidance_documents_every_outcome() -> None:
    # The recurring defect on this issue is the mechanism and the guidance drifting
    # apart while each stays plausible. Adding CI_NOT_GREEN left the skill listing
    # only 0/8/9/10, so a coordinator following it would not know 11 exists. Derive
    # the expected names from the enum so a new outcome cannot be undocumented.
    from nexus_merge import MergeOutcome

    text = SKILL.read_text()
    missing = [outcome.value for outcome in MergeOutcome if outcome.value not in text]
    assert not missing, f"the coordination skill does not document outcomes: {missing}"


def test_the_guidance_documents_the_ci_exit_code() -> None:
    from nexus_merge import cli

    text = SKILL.read_text()
    assert f"`{cli.EXIT_CI_NOT_GREEN}`" in text, (
        "a coordinator reading the skill must learn that exit 11 means a merge onto a "
        "red build, or it will treat it as an unknown failure"
    )


def test_the_guidance_documents_every_review_exit_code() -> None:
    # Same drift, other tool. #27 added a pre-merge gate with its own exit codes;
    # if the skill does not list them a coordinator will read 11 as an unknown
    # failure and retry the merge, which is the behaviour the gate exists to stop.
    from nexus_review import cli as review_cli

    text = SKILL.read_text()
    codes = [
        review_cli.EXIT_OK,
        review_cli.EXIT_STALE,
        review_cli.EXIT_BLOCKED,
        review_cli.EXIT_EXHAUSTED,
        review_cli.EXIT_CI_NOT_GREEN,
    ]
    missing = [c for c in codes if f"`{c}`" not in text]
    assert not missing, f"the coordination skill does not document review exit codes: {missing}"


def test_the_guidance_documents_every_cycle_action() -> None:
    # The planner's exit code *is* its instruction. Adding CI_NOT_GREEN to the enum
    # without a documented code leaves a coordinator reading 11 as an unknown failure
    # and retrying the merge.
    from nexus_cycle import Action
    from nexus_cycle import cli as cycle_cli

    text = SKILL.read_text()
    missing = [a.value for a in Action if f"`{cycle_cli._ACTION_CODES[a]}`" not in text]
    assert not missing, f"the coordination skill does not document cycle actions: {missing}"


def test_the_guidance_documents_the_shared_ci_definition() -> None:
    # AC5: the two gates must not disagree about green. The skill must point a
    # reader at the one shared definition, or someone will add a second one.
    text = SKILL.read_text()
    assert "tools/nexus_ci" in text, (
        "the skill must name tools/nexus_ci as the single definition of green, so the "
        "review and merge gates are not re-derived independently"
    )
