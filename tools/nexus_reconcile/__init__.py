"""R41: prove that merged PR work actually reached the destination branch.

The incident this package exists for: PR #5 was squash-merged, four security
commits were pushed to its branch afterwards, and none of them reached ``main``.
Every gate stayed green, because every gate tested the branch or the working
tree while the delivery to ``main`` went unexamined.

The fix is not "check ancestry harder". Ancestry is the wrong question for a
squash merge, which rewrites history on purpose. The guard instead compares
*content*: for every path the PR intended to change, it asks whether the
destination holds the intended blob, the pre-PR blob, or something else. Those
three answers map cleanly onto RECONCILED, UNRECONCILED and INDETERMINATE.

Layout, mirroring :mod:`nexus_coord`:

- :mod:`~nexus_reconcile.model` -- the states, evidence records and result type
- :mod:`~nexus_reconcile.gitinspect` -- read-only git reads behind a Protocol
- :mod:`~nexus_reconcile.reconcile` -- the pure algorithm
- :mod:`~nexus_reconcile.ledger` -- the append-only JSONL record
- :mod:`~nexus_reconcile.report` -- operator-facing Markdown and text
- :mod:`~nexus_reconcile.cli` -- ``merge``, ``audit``, ``status``

See ADR-019 for the decision and its rejected alternatives, and
``docs/RECONCILIATION.md`` for the operator runbook.
"""

from __future__ import annotations

from .acceptance import (
    DEFAULT_ACCEPTANCES_PATH,
    Acceptance,
    AcceptanceError,
    assert_acceptable,
    load_acceptances,
)
from .gitinspect import GitError, GitInspector, SubprocessGit, parse_raw_diff
from .ledger import DEFAULT_LEDGER_PATH, Ledger, LedgerEntry, LedgerError
from .model import (
    GUARD_VERSION,
    ChangeKind,
    Outcome,
    PathChange,
    PathVerification,
    PostMergeCommit,
    PostMergeStatus,
    PRContext,
    ReconciliationResult,
    SourceCommitState,
    State,
)
from .reconcile import STRATEGY_BLOB, reconcile
from .report import render_ledger_table, render_markdown, render_text

__all__ = [
    "DEFAULT_ACCEPTANCES_PATH",
    "DEFAULT_LEDGER_PATH",
    "GUARD_VERSION",
    "STRATEGY_BLOB",
    "Acceptance",
    "AcceptanceError",
    "ChangeKind",
    "GitError",
    "GitInspector",
    "Ledger",
    "LedgerEntry",
    "LedgerError",
    "Outcome",
    "PRContext",
    "PathChange",
    "PathVerification",
    "PostMergeCommit",
    "PostMergeStatus",
    "ReconciliationResult",
    "SourceCommitState",
    "State",
    "SubprocessGit",
    "assert_acceptable",
    "load_acceptances",
    "parse_raw_diff",
    "reconcile",
    "render_ledger_table",
    "render_markdown",
    "render_text",
]
