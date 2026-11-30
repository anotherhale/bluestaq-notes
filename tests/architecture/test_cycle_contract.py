"""The skill must tell the loop to consult the planner, and name its outcomes.

AC10 is not satisfied by a module that works. The loop is driven by an agent
reading a skill; a planner nobody is told to run is a library, not a mechanism.
So the skill text is part of the contract, and this test is the seam: it fails if
the skill stops naming the tool, or the tool's actions drift from the skill.

Text matching is deliberately loose about wording and strict about *substance*:
it requires the command, and it requires every action name to appear. Rewording
is fine; dropping an outcome is not.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from nexus_cycle import Action
from nexus_resume import ResumeAction
from nexus_retry import Decision

SKILL = Path(".agents/skills/nexus-agent-coordination/SKILL.md")


@pytest.fixture(scope="module")
def text() -> str:
    return SKILL.read_text()


def test_the_skill_tells_the_loop_to_run_the_planner(text: str) -> None:
    assert "python -m nexus_cycle" in text, (
        "the coordination skill no longer tells the loop to run the planner; an "
        "agent following the skill would pick its next action by hand again"
    )


@pytest.mark.parametrize("action", list(Action), ids=lambda a: a.value)
def test_the_skill_names_every_outcome(action: Action, text: str) -> None:
    assert action.value in text, (
        f"the planner can answer {action.value!r} but the skill never mentions it; "
        "an outcome the loop is not told about is one it will not handle"
    )


def test_the_skill_says_idle_is_a_result_not_a_failure(text: str) -> None:
    # The failure mode this guards is a loop that treats "nothing to do" as an
    # error to work around, and manufactures a task.
    lowered = text.lower()
    assert "idle" in lowered
    assert "not a failure" in lowered or "is a result" in lowered, (
        "the skill does not say idle is a legitimate outcome; without that, an "
        "agent will invent work rather than report the backlog exhausted"
    )


def test_the_skill_tells_the_loop_to_recover_before_it_plans(text: str) -> None:
    # nexus_cycle never reads the checkpoint, so a run that died mid-implementation
    # is indistinguishable from a fresh start unless the loop is told to check
    # recovery first. A recovery tool nobody runs does not prevent a restart.
    assert "python -m nexus_resume" in text, (
        "the skill no longer tells the loop to run the recovery check before "
        "planning; an interrupted run would restart its ticket"
    )


@pytest.mark.parametrize("action", list(ResumeAction), ids=lambda a: a.value)
def test_the_skill_names_every_recovery_outcome(action: ResumeAction, text: str) -> None:
    assert action.value in text, (
        f"recovery can answer {action.value!r} but the skill never mentions it"
    )


def test_the_skill_tells_the_loop_to_classify_before_retrying(text: str) -> None:
    # A bare retry counter spends its budget on a broken test and calls it
    # resilience. The skill must tell the loop to classify first.
    assert "python -m nexus_retry" in text, (
        "the skill no longer tells the loop to classify a failure before retrying; "
        "an agent would fall back to a bare retry counter"
    )


@pytest.mark.parametrize("decision", list(Decision), ids=lambda d: d.value)
def test_the_skill_names_every_retry_decision(decision: Decision, text: str) -> None:
    assert decision.value in text, (
        f"nexus_retry can answer {decision.value!r} but the skill never mentions it; "
        "a caller cannot handle an outcome it is not told about"
    )


def test_the_skill_says_a_session_crash_resumes_rather_than_retries(text: str) -> None:
    # The distinction is why SESSION_CRASH is not retryable. If the skill stops
    # saying so, an agent will replay the phase that died.
    assert "session crash" in text.lower()
