"""The branch policy must be one contract, not three copies that drift.

Issue #11 requires two things of this repository that no test held:

* ``ai-dev`` exists as the autonomous integration target, and
* the coordinator documentation "explicitly forbids merging main and no longer
  contradicts branch policy".

The second clause is the hard one. ``NEXUS.md`` said *"PRs target `main` and stay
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
* ``NEXUS.md`` and ``AGENTS.md`` name the integration branch and do not assert
  that an agent's PR targets the release branch.

The last check is deliberately narrow. A prose test that tried to understand
English would be a worse test than no test; these three patterns are the specific
contradiction shape that existed, and each fails on a real defect rather than on
phrasing.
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
NEXUS_DOC = ROOT / "NEXUS.md"
AGENTS_DOC = ROOT / "AGENTS.md"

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

#: Statements that assert an autonomous PR lands on the release branch, or that
#: the release branch is where autonomous work integrates. This is the exact
#: contradiction ``NEXUS.md`` carried before issue #11; the variants below are
#: the phrasings an author actually reaches for, not an attempt to parse English.
TARGETS_RELEASE_BRANCH = (
    re.compile(r"PRs?\s+target\s+`?main`?", re.IGNORECASE),
    re.compile(
        r"PRs?\s+(?:are\s+)?(?:opened|submitted)\s+(?:against|to)\s+`?main`?", re.IGNORECASE
    ),
    re.compile(r"merge[sd]?\s+(?:approved\s+)?(?:PRs?|work)\s+into\s+`?main`?", re.IGNORECASE),
    re.compile(r"(?:the\s+)?integration\s+(?:branch|target)\s+is\s+`?main`?", re.IGNORECASE),
    re.compile(r"`?main`?\s+is\s+the\s+integration\s+branch", re.IGNORECASE),
    re.compile(r"push(?:es|ed|ing)?\s+(?:directly\s+)?to\s+`?main`?", re.IGNORECASE),
)

#: AC2 says the coordinator docs must *explicitly forbid* merging the release
#: branch. That is a positive requirement, so it needs a positive assertion: the
#: absence of a contradiction is not the presence of a prohibition. A test that
#: only looked for contradictions passed with every prohibition deleted from
#: ``NEXUS.md`` -- it was checking the wrong half of the acceptance criterion.
FORBIDS_RELEASE_MERGE = (
    re.compile(r"never\s+merges?\s+(?:in)?to\s+`?main`?", re.IGNORECASE),
    re.compile(r"must\s+never\s+merge\s+(?:in)?to\s+`?main`?", re.IGNORECASE),
    re.compile(r"no\s+agent\s+merges\s+(?:in)?to\s+`?main`?", re.IGNORECASE),
)

#: The coordinator documents that must carry both halves of the policy: the name
#: of the integration branch and an explicit prohibition on merging the release
#: branch. ``NEXUS.md`` is the coordinator's own mandate; ``AGENTS.md`` is what
#: every other agent reads first.
POLICY_DOCUMENTS = (NEXUS_DOC, AGENTS_DOC)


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


@pytest.mark.parametrize("document", POLICY_DOCUMENTS, ids=lambda path: path.name)
def test_document_does_not_name_the_release_branch_as_the_autonomous_target(document: Path) -> None:
    policy = _load_policy()
    text = document.read_text()
    for pattern in TARGETS_RELEASE_BRANCH:
        match = pattern.search(text)
        assert match is None, (
            f"{document.name} asserts that autonomous work targets the release branch: "
            f"{match.group(0)!r}. The release branch is owner-controlled; agent PRs target "
            f"{policy['integration_branch']!r}."
        )
