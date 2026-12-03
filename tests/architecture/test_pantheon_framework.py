"""The active agent framework is Pantheon, and the tree must say so.

The framework is prose an agent loads at runtime, so a stale skill directory or a
dangling invocation outranks any amount of correct documentation. This module
holds the structural half of the migration:

* the nine Pantheon skills exist, parse, and are named after their directory;
* no legacy NEXUS skill directory survives;
* no active instruction surface still invokes a retired skill;
* the roles that must stay separated (coordination, implementation, review,
  verification, memory) still say so in their own words.

The branch half of the policy lives in ``test_branch_policy.py``; this file does
not duplicate it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SKILLS_DIR = ROOT / ".agents" / "skills"
PANTHEON_DOC = ROOT / "PANTHEON.md"
AGENTS_DOC = ROOT / "AGENTS.md"
CATALOG = SKILLS_DIR / "pantheon" / "README.md"

EXPECTED_SKILLS = {
    "apollo-verification",
    "argus-observability",
    "athena-coordination",
    "hephaestus-engineering",
    "hermes-integration",
    "metis-planning",
    "mnemosyne-memory",
    "prometheus-research",
    "themis-independent-pr-review",
}

RETIRED_SKILLS = {
    "nexus-agent-coordination",
    "nexus-architecture-guardian",
    "nexus-autonomous-recovery",
    "nexus-dependency-planner",
    "nexus-vertical-slice-engineering",
}

#: Files an agent reads as active instruction. Historical records under
#: ``docs/NEXUS/`` are deliberately excluded: they may name the retired framework.
ACTIVE_INSTRUCTION_FILES = (PANTHEON_DOC, AGENTS_DOC, CATALOG)


def _without_migration_record(text: str) -> str:
    """Drop PANTHEON.md's migration record.

    Recording what was retired is required; *invoking* it is not. The record is a
    closed section, so the scan can exclude it without enumerating phrasings.
    """
    start = text.find("## 8. Migration record")
    if start < 0:
        return text
    end = text.find("\n## ", start + 1)
    return text[:start] + (text[end:] if end >= 0 else "")


def _skill_paths() -> list[Path]:
    return sorted(SKILLS_DIR.glob("*/SKILL.md"))


def _frontmatter(path: Path) -> dict[str, object]:
    text = path.read_text()
    match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, f"{path} has no YAML frontmatter"
    data = yaml.safe_load(match.group(1))
    assert isinstance(data, dict), f"{path} frontmatter is not a mapping"
    return data


def test_all_nine_pantheon_skills_are_installed() -> None:
    names = {path.parent.name for path in _skill_paths()}
    assert names == EXPECTED_SKILLS, (
        f"the installed skill set is not the nine Pantheon roles: {sorted(names ^ EXPECTED_SKILLS)}"
    )


def test_every_skill_is_named_after_its_directory() -> None:
    for path in _skill_paths():
        front = _frontmatter(path)
        assert front.get("name") == path.parent.name, (
            f"{path} declares name {front.get('name')!r}; a skill is loaded by its directory name"
        )
        description = front.get("description")
        assert isinstance(description, str) and len(description) >= 40, (
            f"{path} has no usable description; a skill without one is not discoverable"
        )


def test_every_skill_has_a_body_and_a_role_heading() -> None:
    for path in _skill_paths():
        text = path.read_text()
        body = text.split("---", 2)[-1].strip()
        assert len(body.splitlines()) >= 20, f"{path} is a stub, not a skill definition"
        assert re.search(r"^# .+—", body, re.MULTILINE), (
            f"{path} has no '<ROLE> — <responsibility>' heading; the role identity is the skill"
        )


def test_no_legacy_nexus_skill_directory_survives() -> None:
    survivors = sorted(path.name for path in SKILLS_DIR.iterdir() if path.name in RETIRED_SKILLS)
    assert not survivors, f"retired NEXUS skills are still installed: {survivors}"
    assert not list(SKILLS_DIR.glob("nexus-*")), (
        "a nexus-* skill directory remains; the framework was replaced, not layered"
    )


def test_the_operating_model_document_replaces_nexus_md() -> None:
    assert PANTHEON_DOC.is_file(), "PANTHEON.md is the active operating model"
    assert not (ROOT / "NEXUS.md").exists(), (
        "NEXUS.md still exists; the replacement must be a move, not a parallel document"
    )


def test_the_catalog_links_every_installed_skill() -> None:
    text = CATALOG.read_text()
    missing = sorted(name for name in EXPECTED_SKILLS if f"../{name}/SKILL.md" not in text)
    assert not missing, f"the Pantheon catalog does not link: {missing}"


@pytest.mark.parametrize("retired", sorted(RETIRED_SKILLS))
def test_no_active_instruction_invokes_a_retired_skill(retired: str) -> None:
    surfaces = [*ACTIVE_INSTRUCTION_FILES, *_skill_paths()]
    offenders = [
        path.relative_to(ROOT)
        for path in surfaces
        if retired in _without_migration_record(path.read_text())
    ]
    assert not offenders, (
        f"active instructions still invoke the retired skill {retired!r}: {offenders}. "
        "The migration record may name it; an instruction may not."
    )


def _role_text(name: str) -> str:
    return (SKILLS_DIR / name / "SKILL.md").read_text().lower()


def test_athena_coordinates_but_does_not_self_approve() -> None:
    text = _role_text("athena-coordination")
    assert "never approves its own" in text or "does not approve its own" in text, (
        "ATHENA must state that it does not approve its own work"
    )
    assert "themis" in text, "ATHENA must delegate independent review to THEMIS"


def test_hephaestus_implements_but_does_not_self_approve() -> None:
    text = _role_text("hephaestus-engineering")
    assert "does not approve its own work" in text, (
        "HEPHAESTUS must state that it does not approve its own work"
    )


def test_themis_is_read_only_and_never_merges() -> None:
    text = _role_text("themis-independent-pr-review")
    assert "read-only" in text
    assert "never edit files" in text
    assert "never merges" in text or "never merge" in text, (
        "THEMIS must state that it does not merge; integration authority is ATHENA's"
    )


def test_apollo_verification_is_distinct_from_themis_review() -> None:
    text = _role_text("apollo-verification")
    assert "themis" in text, "APOLLO must name the review role it does not replace"
    assert "neither substitutes" in text or "does not replace" in text, (
        "APOLLO must state that verification and independent review are separate"
    )


def test_mnemosyne_does_not_create_a_competing_state_system() -> None:
    text = _role_text("mnemosyne-memory")
    assert "competing state" in text or "parallel ledger" in text, (
        "MNEMOSYNE must state that it uses the one canonical state set"
    )
    assert "docs/nexus/checkpoint.json" in text, (
        "MNEMOSYNE must name the canonical checkpoint rather than describing an abstract one"
    )
