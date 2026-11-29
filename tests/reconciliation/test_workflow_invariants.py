"""Pin the security and evidence invariants of the R41 workflows.

The workflows *are* the control. A reconciliation guard whose own execution can
be cancelled mid-write, or which splices event text into a shell command, or
which drops its artifact on failure, silently stops being a guard -- and nothing
in the Python test suite would notice. These tests read the YAML and assert the
properties the design depends on.

They are deliberately structural rather than behavioural: the properties are
about what the workflow *declares*, and the only way to observe them is to read
the file. A behavioural test would require running Actions.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

_WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
_MERGE = _WORKFLOWS / "r41-reconcile-merge.yml"
_AUDIT = _WORKFLOWS / "r41-reconcile-audit.yml"


def _load(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def _live_yaml(path: Path) -> str:
    """The file with comment lines removed.

    The workflows document their own security posture in comments, naming the
    very constructs they refuse to use. A check that scanned raw text would
    flag the explanation instead of the code.
    """
    return "\n".join(
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if not line.lstrip().startswith("#")
    )


def _run_scripts(workflow: dict) -> list[tuple[str, str]]:
    """Every ``run:`` script in the workflow, paired with its step name."""
    scripts: list[tuple[str, str]] = []
    for job in workflow.get("jobs", {}).values():
        for step in job.get("steps", []):
            script = step.get("run")
            if isinstance(script, str):
                scripts.append((step.get("name", "<unnamed>"), script))
    return scripts


@pytest.mark.parametrize("path", [_MERGE, _AUDIT], ids=["merge", "audit"])
def test_workflows_are_valid_yaml_with_a_jobs_mapping(path: Path) -> None:
    workflow = _load(path)
    assert isinstance(workflow.get("jobs"), dict) and workflow["jobs"]


@pytest.mark.parametrize("path", [_MERGE, _AUDIT], ids=["merge", "audit"])
def test_event_values_never_reach_a_shell_command(path: Path) -> None:
    """A ``${{ }}`` inside ``run:`` is shell interpolation of untrusted text.

    Branch names, titles and shas come from a PR author. Interpolating one into a
    script lets a branch called ``$(...)`` execute. The design routes every such
    value through ``env:`` and lets Python read it, which keeps it inert.
    """
    workflow = _load(path)
    for name, script in _run_scripts(workflow):
        assert "${{" not in script, (
            f"step {name!r} in {path.name} interpolates a GitHub expression into a "
            "shell script; pass it through env: instead"
        )


def test_merge_workflow_never_cancels_an_in_flight_run() -> None:
    """A queued retry must wait, not kill the attempt that holds the evidence.

    ``cancel-in-progress: true`` would abort a run part-way through writing the
    ledger, which is the failure mode this guard exists to prevent: evidence that
    disappears with no error.
    """
    workflow = _load(_MERGE)
    assert workflow["concurrency"]["cancel-in-progress"] is False
    assert workflow["concurrency"]["group"]


def test_audit_workflow_serialises_without_cancelling() -> None:
    workflow = _load(_AUDIT)
    assert workflow["concurrency"]["cancel-in-progress"] is False


@pytest.mark.parametrize("path", [_MERGE, _AUDIT], ids=["merge", "audit"])
def test_evidence_artifact_is_uploaded_even_when_the_run_fails(path: Path) -> None:
    """``if: always()`` is what makes a failed run leave a trace.

    Without it a reconciliation that crashes uploads nothing, and the absence of
    evidence is indistinguishable from a clean result.
    """
    workflow = _load(path)
    uploads = [
        step
        for job in workflow["jobs"].values()
        for step in job.get("steps", [])
        if "upload-artifact" in str(step.get("uses", ""))
    ]
    assert uploads, f"{path.name} publishes no artifact"
    for step in uploads:
        assert step.get("if") == "always()", (
            f"{path.name}: artifact upload must run on failure too (if: always())"
        )


@pytest.mark.parametrize("path", [_MERGE, _AUDIT], ids=["merge", "audit"])
def test_workflows_hold_read_only_permissions(path: Path) -> None:
    """The guard reads and reports; it never writes to the repository.

    The tracked ledger is updated by a reviewed commit. A workflow that could
    push could also rewrite the evidence it is supposed to attest.
    """
    workflow = _load(path)
    permissions = workflow.get("permissions") or {}
    assert permissions.get("contents") == "read"
    for scope, level in permissions.items():
        assert level == "read", f"{path.name} grants write access to {scope!r}"


@pytest.mark.parametrize("path", [_MERGE, _AUDIT], ids=["merge", "audit"])
def test_workflows_reference_no_secrets(path: Path) -> None:
    """Reconciliation needs history and the payload, never a credential."""
    assert not re.search(r"secrets\.", _live_yaml(path)), f"{path.name} references a secret"


def test_merge_workflow_triggers_on_pull_request_not_the_target_variant() -> None:
    """``pull_request_target`` runs in the base repo's privileged context.

    The workflow executes repository code, so it must run in the restricted
    ``pull_request`` context and check out the base ref.
    """
    text = _live_yaml(_MERGE)
    workflow = _load(_MERGE)
    assert "pull_request" in workflow[True] or "pull_request" in workflow.get("on", {})
    assert "pull_request_target" not in text


def test_merge_workflow_checks_out_the_base_ref() -> None:
    """Reading the destination is the whole point; the PR head is not executed."""
    workflow = _load(_MERGE)
    steps = workflow["jobs"]["reconcile"]["steps"]
    checkout = next(s for s in steps if "checkout" in str(s.get("uses", "")))
    ref = checkout["with"]["ref"]
    assert "base" in ref
    assert "head" not in ref


def test_merge_workflow_captures_the_source_repo_for_fork_prs() -> None:
    """A fork PR's branch lives elsewhere; the workflow must record where.

    Without it the guard looks for the branch under the base repo's ``origin``,
    finds nothing, and reports every fork PR as INDETERMINATE forever.
    """
    assert "pull_request.head.repo.full_name" in _live_yaml(_MERGE)


def test_merge_workflow_captures_the_commit_list_at_merge_time() -> None:
    """The branch is trustworthy only at merge time; capture it there."""
    text = _live_yaml(_MERGE)
    assert "source_commits" in text
    assert "rev-list" in text


def test_audit_workflow_scans_on_a_schedule() -> None:
    """A stranded change must surface without anyone remembering to look."""
    workflow = _load(_AUDIT)
    triggers = workflow.get("on") or workflow.get(True) or {}
    assert "schedule" in triggers
