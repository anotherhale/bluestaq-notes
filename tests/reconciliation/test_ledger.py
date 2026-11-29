"""Unit tests for the reconciliation ledger.

The ledger's job is to make a verdict durable and a re-run harmless. Both
properties are tested by *doing it twice* rather than by asserting on internals:
an idempotency claim that is not exercised by a second append is a claim, not a
guarantee.
"""

from __future__ import annotations

import json
from pathlib import Path

from nexus_reconcile import (
    Ledger,
    PRContext,
    ReconciliationResult,
    State,
)
from nexus_reconcile.model import GUARD_VERSION


def _result(
    *,
    number: int = 1,
    state: State = State.RECONCILED,
    merge_sha: str = "a" * 40,
    summary: str = "ok",
) -> ReconciliationResult:
    ctx = PRContext(
        repo="anotherhale/bluestaq-notes",
        number=number,
        url=f"https://example.invalid/pull/{number}",
        title="fixture",
        source_branch="feature",
        dest_branch="main",
        base_sha="b" * 40,
        head_sha="c" * 40,
        merge_sha=merge_sha,
        merge_method="squash",
    )
    return ReconciliationResult(
        context=ctx,
        state=state,
        strategy="blob-delivery/v1",
        summary=summary,
        guard_version=GUARD_VERSION,
        reconciled_at="2026-01-01T00:00:00Z",
    )


def test_append_then_reload_round_trips(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "ledger.jsonl")
    outcome = ledger.append(_result())
    assert outcome.appended is True

    entries, skipped = ledger.load()
    assert skipped == 0
    assert len(entries) == 1
    restored = entries[0]
    assert restored.state is State.RECONCILED
    assert restored.pr_number == 1
    assert restored.result.context.merge_sha == "a" * 40


def test_repeated_identical_append_is_idempotent(tmp_path: Path) -> None:
    """A retried workflow must not duplicate the record."""
    ledger = Ledger(tmp_path / "ledger.jsonl")
    first = ledger.append(_result())
    second = ledger.append(_result())

    assert first.appended is True
    assert second.appended is False
    assert "idempotent" in second.reason
    assert first.record_id == second.record_id
    assert len(ledger.load()[0]) == 1


def test_changed_verdict_appends_and_preserves_history(tmp_path: Path) -> None:
    """A later, different verdict must be added without destroying the old one."""
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.append(_result(state=State.UNRECONCILED, summary="missing"))
    ledger.append(_result(state=State.RECONCILED, summary="fixed", merge_sha="d" * 40))

    entries, _ = ledger.load()
    assert [e.state for e in entries] == [State.UNRECONCILED, State.RECONCILED]
    assert ledger.latest_for_pr(1) is not None
    assert ledger.latest_for_pr(1).state is State.RECONCILED
    assert len(ledger.history_for_pr(1)) == 2


def test_unresolved_uses_latest_verdict_per_pr(tmp_path: Path) -> None:
    """A finding that was later fixed must not stay open forever."""
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.append(_result(number=1, state=State.UNRECONCILED))
    ledger.append(_result(number=1, state=State.RECONCILED, merge_sha="e" * 40))
    ledger.append(_result(number=2, state=State.INDETERMINATE))

    unresolved = ledger.unresolved()
    assert [e.pr_number for e in unresolved] == [2]


def test_unresolved_does_not_age_out(tmp_path: Path) -> None:
    """An old finding stays visible; there is no lookback window on the ledger."""
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.append(_result(number=5, state=State.UNRECONCILED))
    ledger.append(_result(number=99, state=State.RECONCILED, merge_sha="f" * 40))

    unresolved = {e.pr_number for e in ledger.unresolved()}
    assert unresolved == {5}


def test_malformed_line_is_skipped_not_fatal(tmp_path: Path) -> None:
    """One corrupt line must not blind the guard to every other record."""
    path = tmp_path / "ledger.jsonl"
    ledger = Ledger(path)
    ledger.append(_result(number=1))

    with path.open("a", encoding="utf-8") as handle:
        handle.write("{not json at all\n")
        handle.write(json.dumps({"unexpected": "shape"}) + "\n")
    ledger.append(_result(number=2, merge_sha="1" * 40))

    entries, skipped = ledger.load()
    assert skipped == 2
    assert {e.pr_number for e in entries} == {1, 2}


def test_append_after_corruption_is_recorded(tmp_path: Path) -> None:
    """Appending must succeed even when earlier lines are unreadable."""
    path = tmp_path / "ledger.jsonl"
    path.write_text("garbage\n", encoding="utf-8")
    ledger = Ledger(path)
    outcome = ledger.append(_result())
    assert outcome.appended is True
    assert "skipped" in outcome.reason


def test_missing_ledger_reads_as_empty(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "does-not-exist.jsonl")
    assert ledger.load() == ([], 0)
    assert ledger.unresolved() == ()


def test_two_prs_with_identical_evidence_are_both_recorded(tmp_path: Path) -> None:
    """Dedupe is per PR, not global: distinct PRs must not shadow each other."""
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.append(_result(number=1))
    ledger.append(_result(number=2))

    entries, _ = ledger.load()
    assert len(entries) == 2


def test_record_contains_no_secret_material(tmp_path: Path) -> None:
    """The ledger is committed, so it must never carry environment values."""
    ledger = Ledger(tmp_path / "ledger.jsonl")
    ledger.append(_result())
    text = (tmp_path / "ledger.jsonl").read_text(encoding="utf-8")

    for marker in ("TOKEN", "SECRET", "PASSWORD", "ghp_", "BEGIN PRIVATE KEY"):
        assert marker not in text


def test_record_ids_differ_by_state(tmp_path: Path) -> None:
    ok = _result(state=State.RECONCILED)
    bad = _result(state=State.UNRECONCILED)
    assert ok.record_id != bad.record_id
