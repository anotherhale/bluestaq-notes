"""The review contract must point at something that enforces it.

Issue #11 AC5 requires that a review be bound to the exact SHA and become stale
after any head change. The THEMIS skill states that in prose, and this
repository has already learned what prose alone is worth: a document said both
"PRs target main" and "never merge into main" for months because nothing
evaluated it.

So there are two halves, and this module checks the seam between them:

- ``tools/nexus_review`` decides, mechanically, whether a verdict authorises
  integration at a given head. Its behaviour is covered by
  ``tests/review/test_review_verdicts.py`` and its own mutation battery.
- The skill tells a reviewer how to produce that verdict.

The failure this file guards is the two drifting apart: the skill continuing to
promise SHA-binding while the mechanism is deleted, or the skill quietly dropping
the requirement while the mechanism still exists but is never invoked. Neither
shows up as a failing behavioural test, because each half is individually fine.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / ".agents" / "skills" / "themis-independent-pr-review" / "SKILL.md"
REVIEW_PKG = ROOT / "tools" / "nexus_review"


def test_the_review_mechanism_exists() -> None:
    assert (REVIEW_PKG / "__init__.py").is_file(), (
        "tools/nexus_review is the enforcement of AC5; if it is gone the SHA-binding "
        "requirement is prose again"
    )


def test_the_mechanism_is_type_checked() -> None:
    # tools/ is on mypy_path and nexus_review is listed in [tool.mypy] packages.
    # Dropping either leaves the tool silently unchecked while mypy stays green.
    pyproject = (ROOT / "pyproject.toml").read_text()
    assert '"nexus_review"' in pyproject, (
        "nexus_review must be in [tool.mypy] packages, or it is never type-checked"
    )
    assert 'mypy_path = "src:tools"' in pyproject


def test_the_mechanism_has_no_git_or_network_dependency() -> None:
    # The decision must stay a pure function of two strings; resolving the live
    # head belongs to the caller. A subprocess call here would make the decision
    # depend on which ref happened to be fetched -- the stale-snapshot trap.
    tree = ast.parse((REVIEW_PKG / "__init__.py").read_text())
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
        f"the verdict decision must not reach git or the network; it imported "
        f"{sorted(imported & forbidden)}"
    )


def test_the_skill_names_the_enforcing_module() -> None:
    text = SKILL.read_text()
    assert "nexus_review" in text, (
        "the THEMIS skill must point at tools/nexus_review, otherwise a reviewer is "
        "asked to honour a rule with no stated mechanism behind it"
    )


@pytest.mark.parametrize(
    "phrase",
    [
        "Reviewed SHA",
        "stale",
    ],
)
def test_the_skill_still_states_the_binding_requirement(phrase: str) -> None:
    text = SKILL.read_text().lower()
    assert phrase.lower() in text, (
        f"the skill no longer mentions {phrase!r}; the mechanism enforces staleness, but "
        "the reviewer must still be told to bind the verdict to a SHA"
    )


def test_the_skill_remains_read_only_in_its_own_words() -> None:
    # AC3's read-only property is a separate concern from AC5, but it lives in the
    # same file and the same drift risk applies.
    text = SKILL.read_text().lower()
    assert "never edit files" in text or "read-only" in text, (
        "the THEMIS skill must still declare itself read-only"
    )


def test_the_skill_states_the_remediation_limit_is_mechanically_counted() -> None:
    # AC6's limit was prose. If the skill stops naming the mechanism, the tool
    # can keep counting while reviewers go back to trusting their own memory --
    # which is the arrangement that failed for AC5.
    text = SKILL.read_text()
    assert "remediation_cycles" in text, (
        "the skill must tell reviewers the cycle count is reported by nexus_review check"
    )
    assert "remediation_exhausted" in text, (
        "the skill must name the exhausted signal, since that is the one that "
        "demands escalation rather than another cycle"
    )


def test_the_remediation_limit_constant_matches_the_documented_three() -> None:
    # The skill says "3 cycles". If the constant and the prose disagree, the
    # mechanism silently enforces a different rule than the one reviewers were
    # told, and nobody reading either one would notice.
    import nexus_review

    assert nexus_review.MAX_REMEDIATION_CYCLES == 3
    assert "3 cycles" in SKILL.read_text(), (
        "the skill no longer states the 3-cycle limit in the words the constant encodes"
    )


def test_the_skill_names_the_evidence_flags() -> None:
    # AC7: validation evidence must be required, not typed into a free-text field.
    # The flags are the interface; if the skill stops naming them, a reviewer will
    # record a verdict with no checks and only find out when the merge is refused.
    text = SKILL.read_text()
    assert "--check" in text, "the skill must tell reviewers to record checks with --check"
    assert "--requirement" in text, (
        "the skill must tell reviewers to record acceptance criteria with --requirement"
    )


def test_the_mechanism_requires_evidence_for_approval() -> None:
    # The load-bearing property of AC7, asserted against the real function rather
    # than the prose: an otherwise perfect approval with no checks is refused.
    from nexus_review import Decision, Review, Verdict, evaluate

    sha = "a" * 40
    review = Review(sha=sha, verdict=Verdict.APPROVE, reviewer="themis")
    decision, reason = evaluate(review, sha)
    assert decision is Decision.BLOCKED
    assert "no validation evidence" in reason
