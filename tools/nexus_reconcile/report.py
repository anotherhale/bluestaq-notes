"""Operator-facing rendering: Markdown for the GitHub Actions summary, text for a terminal.

Both formats carry the same information, and both are written to be *actionable*.
A failed gate that only says "UNRECONCILED" costs the operator the same
investigation the guard was supposed to save. So the failure output names the
PR, the paths, the commits, and the recommended next step, and the indeterminate
output says exactly which evidence was missing -- because the usual cause
(conflict resolution, deleted branch) changes what the operator should do next.
"""

from __future__ import annotations

from .ledger import LedgerEntry
from .model import EVIDENCE_CAPTURED, EVIDENCE_DERIVED, Outcome, ReconciliationResult, State

_ICON = {
    State.RECONCILED: "PASS",
    State.UNRECONCILED: "FAIL",
    State.INDETERMINATE: "REVIEW",
}

_NEXT_STEP = {
    State.RECONCILED: "No action required.",
    State.UNRECONCILED: (
        "Create a follow-up PR that restores the missing changes, or push them to the "
        "destination. Do not close this finding until delivery is verified."
    ),
    State.INDETERMINATE: (
        "An operator must confirm whether the change was delivered. If a conflict resolution "
        "explains the difference, record it. If not, treat it as missing."
    ),
}


def _missing_detail(result: ReconciliationResult) -> list[str]:
    lines: list[str] = []
    for path in result.missing_paths:
        lines.append(f"- `{path.path}` ({path.kind.value}) — {path.detail}")
    for commit in result.post_merge.commits if result.post_merge else ():
        if not commit.represented:
            lines.append(f"- commit `{commit.sha[:12]}` — {commit.subject}")
            for p in commit.paths:
                lines.append(f"  - `{p}`")
    return lines


def render_markdown(result: ReconciliationResult, *, action: str = "") -> str:
    """Render the GitHub Actions summary for one reconciliation."""
    ctx = result.context
    out: list[str] = []
    title = "## R41 Merge Reconciliation"
    if action:
        title += f" — {action}"
    out.append(title)
    out.append("")
    out.append(f"**PR:** #{ctx.number} — {ctx.title}")
    out.append("")
    out.append(f"- **State:** `{result.state.value}` ({_ICON[result.state]})")
    out.append(f"- **Merge strategy:** {ctx.merge_method or 'unknown'}")
    out.append(f"- **Merge commit:** `{(ctx.merge_sha or 'unknown')[:12]}`")
    out.append(f"- **Merge head:** `{(ctx.head_sha or 'unknown')[:12]}`")
    out.append(f"- **Base:** `{(ctx.base_sha or 'unknown')[:12]}`")
    out.append(f"- **Destination:** `{ctx.dest_branch}`")
    out.append(f"- **Strategy used:** `{result.strategy}`")
    out.append(f"- **Record id:** `{result.record_id}`")
    out.append("")
    out.append(result.summary)
    out.append("")

    if result.paths:
        delivered = sum(1 for p in result.paths if p.outcome is Outcome.DELIVERED)
        out.append("### Evidence")
        out.append("")
        out.append(f"- Intended path changes: **{len(result.paths)}**")
        out.append(f"- Represented on destination: **{delivered}**")
        missing = result.missing_paths
        if missing:
            out.append(f"- Missing: **{len(missing)}**")
        ambiguous = result.ambiguous_paths
        if ambiguous:
            out.append(f"- Unprovable (needs review): **{len(ambiguous)}**")
        out.append("")

    if result.source_commit_states:
        non_ancestor = [c for c in result.source_commit_states if not c.ancestor]
        origin = result.context.source_commits_origin
        out.append("### Source commits")
        out.append("")
        if origin == EVIDENCE_CAPTURED:
            provenance = (
                "captured from the merge event, so this is the branch as it was at merge time"
            )
        elif origin == EVIDENCE_DERIVED:
            provenance = (
                "**derived from the current clone, not captured at merge time** -- this "
                "describes the branch as it stands now and is weaker evidence"
            )
        else:
            provenance = "origin not recorded (written by an older guard version)"
        out.append(f"- Provenance: {provenance}")
        out.append(
            f"- Commits considered: **{len(result.source_commit_states)}**; "
            f"not ancestors of the destination: **{len(non_ancestor)}** "
            "(expected for squash and rebase merges)"
        )
        delivered = sum(1 for c in non_ancestor if c.delivered)
        if non_ancestor:
            out.append(
                f"- Non-ancestor commits whose content is on the destination: **{delivered}**"
            )
        out.append("")

    if result.post_merge is not None:
        post = result.post_merge
        out.append("### Post-merge branch drift")
        out.append("")
        if post.advanced:
            out.append(f"- Source head recorded at merge: `{(post.recorded_head or '?')[:12]}`")
            out.append(f"- Source head now: `{(post.current_head or 'absent')[:12]}`")
            out.append(f"- {post.detail}")
        else:
            out.append(f"- {post.detail}")
        out.append("")

    if result.state is not State.RECONCILED:
        details = _missing_detail(result)
        if details:
            label = (
                "Missing changes"
                if result.state is State.UNRECONCILED
                else "Changes that could not be proven"
            )
            out.append(f"### {label}")
            out.append("")
            out.extend(details)
            out.append("")

    if result.diagnostics:
        out.append("### Diagnostics")
        out.append("")
        out.extend(f"- {d}" for d in result.diagnostics)
        out.append("")

    out.append("### Recommended action")
    out.append("")
    out.append(_NEXT_STEP[result.state])
    out.append("")
    return "\n".join(out)


def render_text(result: ReconciliationResult) -> str:
    """Render a compact single-verdict report for a terminal or a CI log."""
    ctx = result.context
    out = [
        f"R41 {result.state.value}  PR #{ctx.number}  {ctx.merge_method or '?'}",
        f"  {result.summary}",
    ]
    for path in result.missing_paths:
        out.append(f"  missing: {path.path} -- {path.detail}")
    for path in result.ambiguous_paths:
        out.append(f"  unproven: {path.path} -- {path.detail}")
    if result.post_merge and result.post_merge.advanced:
        out.append(f"  branch: {result.post_merge.detail}")
    out.append(f"  next: {_NEXT_STEP[result.state]}")
    return "\n".join(out)


def render_ledger_table(entries: tuple[LedgerEntry, ...]) -> str:
    """A Markdown table of unresolved findings, newest first."""
    if not entries:
        return "No unresolved reconciliation findings.\n"
    out = [
        "## R41 Unresolved Reconciliation Findings",
        "",
        "| PR | State | Merge commit | Finding |",
        "| --- | --- | --- | --- |",
    ]
    for entry in sorted(entries, key=lambda e: e.pr_number, reverse=True):
        ctx = entry.result.context
        summary = entry.result.summary.replace("|", "\\|")
        merge_label = (ctx.merge_sha or "?")[:12]
        out.append(f"| #{ctx.number} | `{entry.state.value}` | `{merge_label}` | {summary} |")
    out.append("")
    return "\n".join(out)
