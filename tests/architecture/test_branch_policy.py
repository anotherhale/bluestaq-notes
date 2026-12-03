"""The branch policy must be one contract, not three copies that drift.

Issue #11 requires two things of this repository that no test held:

* ``ai-dev`` exists as the autonomous integration target, and
* the coordinator documentation "explicitly forbids merging main and no longer
  contradicts branch policy".

The second clause is the hard one. The former ``NEXUS.md`` said *"PRs target
`main` and stay
unmerged for human review"* while the same file said *"never merge into `main`"*
-- a contradiction that is invisible to every gate because prose is not compiled.
Meanwhile CI's ``push`` trigger listed ``main`` and ``feature/**`` only, so the
integration branch would have received no push run at all, and an autonomous
branch outside those prefixes got CI only from the ``pull_request`` event. That
asymmetry already cost this project a false "no workflow exists" conclusion once.

So the policy is data -- ``docs/NEXUS/branch-policy.json`` -- and this module
holds the prose and the workflow to it:

* the contract is internally coherent (no branch may be both mergeable and
  forbidden);
* CI runs on a push to the integration branch, and every declared work-branch
  prefix has a matching trigger, so a work branch is never silently CI-less;
* ``PANTHEON.md`` and ``AGENTS.md`` name the integration branch and do not assert
  that an agent's PR targets the release branch.

The last check is where a naive test fails. The first version of it enumerated
phrasings -- ``"PRs target main"``, ``"merge PRs into main"`` -- and passed a
suite of 9 cases while *every* prohibition had been deleted from the
coordinator document. It
asserted the absence of one thing and claimed the presence of another. A review
found three more phrasings it missed. Enumerating English does not converge, so
the rule is structural instead: a sentence that names the release branch and
carries an action is a contradiction unless the same sentence negates it or
attributes it to the owner. That holds for "we merge work into main", "approved
work lands on main", and "pushes go to main" without listing any of them.
"""

from __future__ import annotations

import json
import re
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = ROOT / "docs" / "NEXUS" / "branch-policy.json"
CI_PATH = ROOT / ".github" / "workflows" / "ci.yml"
PANTHEON_DOC = ROOT / "PANTHEON.md"
AGENTS_DOC = ROOT / "AGENTS.md"

#: The release branch as a word, not as a substring: ``domain``, ``main.py`` and
#: ``feature/agentic-enterprise-platform`` must not match, but a sentence-final
#: "main." must.
RELEASE_BRANCH_WORD = re.compile(r"(?<![\w.-])main(?![-\w]|\.\w)", re.IGNORECASE)

#: A sentence negates itself when it carries one of these. This is what makes the
#: rule safe to apply to real prose: "no agent merges into main" and "the owner
#: promotes ai-dev into main" both name the branch and an action, and both are
#: correct statements that must not be flagged.
NEGATION = re.compile(
    r"\b(never|no|not|cannot|can't|prohibit\w*|forbid\w*|without|avoid\w*)\b", re.IGNORECASE
)
OWNER = re.compile(r"\bowner\b", re.IGNORECASE)

#: Verbs that make a branch-naming sentence a claim about where work goes.
TRANSFER_VERB = re.compile(
    r"\b(merge[sd]?|merging|push(?:es|ed|ing)?|target(?:s|ed|ing)?|"
    r"integrat(?:e|es|ed|ing)|land(?:s|ed|ing)?|deliver(?:s|ed|ing)?|"
    r"submit(?:s|ted)?|open(?:s|ed)?|go(?:es)?|go)\b",
    re.IGNORECASE,
)

#: The state-of-being shape, which carries no verb: "main is the integration
#: branch", "the integration target is main".
INTEGRATION_PREDICATE = re.compile(
    r"\bis\s+(?:the\s+)?(?:autonomous\s+)?integration\s+(?:branch|target)", re.IGNORECASE
)

#: AC2 says the coordinator docs must *explicitly forbid* merging the release
#: branch. That is a positive requirement, so it needs a positive assertion.
FORBIDS_RELEASE_MERGE = (
    re.compile(r"never\s+merges?\s+(?:in)?to\s+`?main`?", re.IGNORECASE),
    re.compile(r"must\s+never\s+merge\s+(?:in)?to\s+`?main`?", re.IGNORECASE),
    re.compile(r"no\s+agent\s+merges\s+(?:in)?to\s+`?main`?", re.IGNORECASE),
)

#: The coordinator documents that must carry both halves of the policy: the name
#: of the integration branch and an explicit prohibition on merging the release
#: branch. ``PANTHEON.md`` is the active operating model; ``AGENTS.md`` is what
#: every other agent reads first.
#:
#: AC2 names the *prompt and skills*, not just the prose documents. The skills
#: under ``.agents/skills/`` are what the agent actually loads at runtime, so a
#: stale sentence there outranks any amount of correct Markdown: the retired
#: recovery skill said "Never: Merge a PR" while this repository integrated
#: into ``ai-dev``. Every installed skill is checked, not a name-prefixed subset.
SKILLS_DIR = ROOT / ".agents" / "skills"
PANTHEON_SKILLS = tuple(sorted(SKILLS_DIR.glob("*/SKILL.md")))
POLICY_DOCUMENTS = (PANTHEON_DOC, AGENTS_DOC)
POLICY_SOURCES = POLICY_DOCUMENTS + PANTHEON_SKILLS

#: Every key the rest of this module reads. Checked up front so a mangled
#: contract fails as a missing-key assertion instead of as a KeyError inside a
#: parametrised case, which reads like a test bug rather than a policy bug.
REQUIRED_KEYS = (
    "release_branch",
    "integration_branch",
    "agent_may_merge_to",
    "agent_must_never_merge_to",
    "autonomous_work_prefixes",
)


def _load_policy() -> dict[str, Any]:
    raw = json.loads(POLICY_PATH.read_text())
    assert isinstance(raw, dict), f"{POLICY_PATH} must contain a JSON object"
    missing = [key for key in REQUIRED_KEYS if key not in raw]
    assert not missing, f"branch-policy.json is missing required keys: {missing}"
    return raw


def _push_branch_patterns() -> list[str]:
    # BaseLoader keeps `on` a string; the default resolver reads the YAML 1.1
    # boolean `True` and every lookup then silently finds nothing.
    workflow = yaml.load(CI_PATH.read_text(), Loader=yaml.BaseLoader)
    assert isinstance(workflow, dict), f"{CI_PATH} did not parse to a mapping"
    push = workflow["on"]["push"]
    patterns = push["branches"]
    assert isinstance(patterns, list) and patterns, "ci.yml push.branches must be a non-empty list"
    return [str(pattern) for pattern in patterns]


def test_contract_is_internally_coherent() -> None:
    policy = _load_policy()
    release = policy["release_branch"]
    integration = policy["integration_branch"]

    assert release != integration, "the release and integration branches must be different branches"
    assert release in policy["agent_must_never_merge_to"], (
        "the release branch must be listed as one an agent may never merge to"
    )
    assert integration not in policy["agent_must_never_merge_to"], (
        "the integration branch cannot be both the merge target and forbidden"
    )
    assert policy["agent_may_merge_to"] == [integration], (
        "an agent's only merge destination must be the integration branch"
    )


def test_ci_runs_on_a_push_to_the_integration_branch() -> None:
    integration = _load_policy()["integration_branch"]
    patterns = _push_branch_patterns()

    assert integration in patterns, (
        f"ci.yml push trigger {patterns} has no run for {integration!r}. The integration "
        "branch receives product commits directly, so it needs a push run of its own -- "
        "relying on the pull_request event leaves the integration branch's own state untested."
    )


@pytest.mark.parametrize(
    "prefix",
    _load_policy()["autonomous_work_prefixes"],
)
def test_every_work_branch_prefix_gets_a_push_run(prefix: str) -> None:
    patterns = _push_branch_patterns()
    probe = f"{prefix}example-branch"
    assert any(fnmatch(probe, pattern) for pattern in patterns), (
        f"no ci.yml push trigger matches {probe!r} (patterns: {patterns}). A work branch "
        "outside the triggers gets CI only from the pull_request event, so a green branch "
        "with no push run looks like a missing workflow."
    )


def _sentences(text: str) -> list[str]:
    """Sentence-ish fragments of prose, with Markdown and code fences dropped.

    A bullet under a negating heading inherits that negation: ``Never:`` followed
    by ``- Push to `main`.`` is one prohibition, not two fragments. Carrying the
    heading forward is what lets this rule read real documentation instead of
    only the single-sentence examples in the tests.
    """
    fragments: list[str] = []
    in_fence = False
    negating_context = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        stripped = line.strip()
        if not stripped:
            continue
        is_bullet = bool(re.match(r"^[-*|]\s*", stripped))
        body = stripped.lstrip("-*|").strip()
        if not body:
            continue
        if not is_bullet:
            if body.startswith("#") or body.endswith(":"):
                negating_context = bool(NEGATION.search(body))
                continue
            if body.startswith("#"):
                continue
        elif negating_context:
            body = f"never {body}"
        fragments.extend(part for part in re.split(r"(?<=[.!?])\s+", body) if part.strip())
    return fragments


def release_branch_claims(text: str) -> list[str]:
    """Sentences that place autonomous work on the release branch.

    A sentence qualifies when it names the release branch *and* either carries a
    transfer verb or states that the branch is the integration target -- and does
    not negate itself or attribute the action to the owner.
    """
    claims: list[str] = []
    for sentence in _sentences(text):
        if not RELEASE_BRANCH_WORD.search(sentence):
            continue
        if NEGATION.search(sentence) or OWNER.search(sentence):
            continue
        if TRANSFER_VERB.search(sentence) or INTEGRATION_PREDICATE.search(sentence):
            claims.append(sentence)
    return claims


#: Phrasings the rule must reject. They are here to keep the rule honest: a
#: future "simplification" of the regexes that stops catching one of these fails
#: ``test_the_rule_catches_the_phrasings_that_matter`` rather than silently
#: weakening the policy check. Only the first two were in the original bug.
RELEASE_BRANCH_CLAIM_EXAMPLES = (
    "PRs target main and stay unmerged.",
    "PRs are opened against main.",
    "NEXUS may merge approved work into main.",
    "Agents merge into main after review.",
    "Autonomous PRs are merged into main.",
    "We merge work into main.",
    "Approved work lands on main.",
    "The integration target is main.",
    "main is the integration branch.",
    "Push directly to main.",
    "Pushes go to main.",
)

#: Phrasings the rule must accept. Each names the release branch and a verb and
#: is nonetheless correct, so a rule that flagged them would be unusable.
ACCEPTABLE_EXAMPLES = (
    "No agent merges into `main`, pushes to it, or force-pushes it.",
    "NEXUS never merges to, pushes to, or force-pushes `main`.",
    "The owner promotes `ai-dev` into `main` manually.",
    "The migration repair is renumbered NEX-106; the operator gate keeps NEX-101, unchanged.",
    "`main` is the owner-controlled release branch.",
)


def test_the_rule_catches_the_phrasings_that_matter() -> None:
    missed = [s for s in RELEASE_BRANCH_CLAIM_EXAMPLES if not release_branch_claims(s)]
    assert not missed, f"the contradiction rule no longer catches: {missed}"


def test_the_rule_accepts_correct_prose_about_the_release_branch() -> None:
    flagged = [s for s in ACCEPTABLE_EXAMPLES if release_branch_claims(s)]
    assert not flagged, (
        f"the contradiction rule flags correct statements: {flagged}. A rule that cannot "
        "distinguish a prohibition from a permission is not usable as a policy guard."
    )


@pytest.mark.parametrize("document", POLICY_DOCUMENTS, ids=lambda path: path.name)
def test_document_names_the_integration_branch(document: Path) -> None:
    integration = _load_policy()["integration_branch"]
    assert integration in document.read_text(), (
        f"{document.name} never names {integration!r}; an agent reading only this document "
        "cannot tell where autonomous work integrates."
    )


@pytest.mark.parametrize("document", POLICY_DOCUMENTS, ids=lambda path: path.name)
def test_document_explicitly_forbids_merging_the_release_branch(document: Path) -> None:
    # AC2's wording is "explicitly forbids", so this asserts the presence of a
    # prohibition rather than the absence of a contradiction.
    text = document.read_text()
    assert any(pattern.search(text) for pattern in FORBIDS_RELEASE_MERGE), (
        f"{document.name} carries no explicit prohibition on merging the release branch. "
        "Issue #11 AC2 requires one; silence is not a prohibition, and a contradiction-only "
        "test passes with every prohibition deleted."
    )


@pytest.mark.parametrize("document", POLICY_SOURCES, ids=lambda path: str(path.name))
def test_document_does_not_place_autonomous_work_on_the_release_branch(document: Path) -> None:
    claims = release_branch_claims(document.read_text())
    assert not claims, (
        f"{document.name} places autonomous work on the release branch: {claims}. The release "
        f"branch is owner-controlled; agent PRs target {_load_policy()['integration_branch']!r}."
    )


def test_every_installed_skill_is_covered_by_the_policy_check() -> None:
    # A skill added later must not be able to reintroduce the contradiction just
    # by being new; the glob has to keep finding the skills it is meant to police.
    assert PANTHEON_SKILLS, f"no skills found under {SKILLS_DIR}; the policy check is vacuous"
    names = {path.parent.name for path in PANTHEON_SKILLS}
    assert names == {
        "apollo-verification",
        "argus-observability",
        "athena-coordination",
        "hephaestus-engineering",
        "hermes-integration",
        "metis-planning",
        "mnemosyne-memory",
        "prometheus-research",
        "themis-independent-pr-review",
    }, f"the Pantheon skill set changed; update this expectation and the policy check: {names}"


@pytest.mark.parametrize("skill", PANTHEON_SKILLS, ids=lambda path: path.parent.name)
def test_skill_does_not_forbid_the_integration_merge(skill: Path) -> None:
    # The recovery skill forbade "Merge a PR" outright, which contradicts the
    # loop it exists to support: ATHENA is authorised to merge approved PRs into
    # ai-dev. What must be forbidden is merging *main*, or merging without a
    # current SHA-bound review.
    text = skill.read_text()
    blanket = re.search(
        r"^-\s*Merge a PR\.?\s*$|^-\s*Merge PRs?\.?\s*$", text, re.MULTILINE | re.IGNORECASE
    )
    assert blanket is None, (
        f"{skill.parent.name} forbids merging a PR outright ({blanket.group(0).strip()!r}). "
        "ATHENA merges THEMIS-approved PRs into the integration branch; only merging the release "
        "branch, or merging without a valid SHA-bound verdict, is forbidden."
    )
