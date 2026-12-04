"""Unit tests for the reconciliation ledger.

The ledger's job is to make a verdict durable and a re-run harmless. Both
properties are tested by *doing it twice* rather than by asserting on internals:
an idempotency claim that is not exercised by a second append is a claim, not a
guarantee.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nexus_reconcile import (
    Ledger,
    LedgerError,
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
    assert skipped == 0  # always 0: an unreadable record raises instead of being skipped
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


def test_malformed_json_fails_closed(tmp_path: Path) -> None:
    """A corrupt line is a hard error, not a line to skip.

    Skipping would let the gate report a clean verdict from a file it could not
    fully read. The ledger is evidence, so unreadable evidence fails the gate.
    """
    path = tmp_path / "ledger.jsonl"
    ledger = Ledger(path)
    ledger.append(_result(number=1))
    with path.open("a", encoding="utf-8") as handle:
        handle.write("{not json at all\n")

    with pytest.raises(LedgerError) as excinfo:
        ledger.load()
    assert ":2:" in str(excinfo.value)
    assert "malformed JSON" in str(excinfo.value)


def test_partial_truncated_record_fails_closed(tmp_path: Path) -> None:
    """An interrupted write leaves a partial line; that must not read as clean."""
    path = tmp_path / "ledger.jsonl"
    ledger = Ledger(path)
    ledger.append(_result(number=1))
    # Simulate a write cut off mid-record: valid JSON prefix, no closing brace.
    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"record_id": "abc", "pr_number": 2, "state": "RECONCILED"')

    with pytest.raises(LedgerError, match="malformed JSON"):
        ledger.load()


def test_structurally_invalid_record_fails_closed(tmp_path: Path) -> None:
    """Syntactically valid but wrong-shaped records are refused, not defaulted."""
    path = tmp_path / "ledger.jsonl"
    path.write_text(json.dumps({"unexpected": "shape"}) + "\n", encoding="utf-8")

    with pytest.raises(LedgerError, match="invalid record"):
        Ledger(path).load()


@pytest.mark.parametrize("missing", ["record_id", "pr_number", "state"])
def test_record_missing_a_required_field_fails_closed(tmp_path: Path, missing: str) -> None:
    """A record lacking an identifying field cannot be judged, so it is refused."""
    record = {"record_id": "abc123", "pr_number": 1, "state": "RECONCILED"}
    del record[missing]
    path = tmp_path / "ledger.jsonl"
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")

    with pytest.raises(LedgerError, match="invalid record"):
        Ledger(path).load()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("pr_number", "7"),  # string where an int is required
        ("pr_number", 7.5),  # float
        ("record_id", ""),  # empty
        ("record_id", 123),  # not a string
        ("state", "NOT_A_STATE"),  # unknown enum member
        ("state", 5),  # not a string
    ],
)
def test_field_type_violations_fail_closed(tmp_path: Path, field: str, value: object) -> None:
    """Coercing a corrupt record into a plausible one is how a phantom verdict appears."""
    record = {"record_id": "abc123", "pr_number": 1, "state": "RECONCILED", field: value}
    path = tmp_path / "ledger.jsonl"
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")

    with pytest.raises(LedgerError, match="invalid record"):
        Ledger(path).load()


def test_valid_records_after_corruption_are_still_reported(tmp_path: Path) -> None:
    """The error names the bad line; it does not hide that later records exist.

    Fail-closed means refuse the whole read, but the message must still point at
    the damage precisely enough to repair it without guessing.
    """
    path = tmp_path / "ledger.jsonl"
    ledger = Ledger(path)
    ledger.append(_result(number=1))
    good_tail = path.read_text(encoding="utf-8").strip()
    # A second, valid record after the corruption, written directly so this test
    # is about *reading* a damaged file rather than about append's refusal.
    with path.open("a", encoding="utf-8") as handle:
        handle.write("garbage\n")
        handle.write(good_tail.replace('"pr_number": 1', '"pr_number": 2') + "\n")

    with pytest.raises(LedgerError) as excinfo:
        ledger.load()
    # The reported line number is the corrupt one (2), and all three lines are
    # present on disk: nothing was repaired or discarded.
    assert ":2:" in str(excinfo.value)
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 3


def test_duplicate_record_id_with_different_content_fails_closed(tmp_path: Path) -> None:
    """An append-only ledger cannot hold two different records with one id."""
    path = tmp_path / "ledger.jsonl"
    ledger = Ledger(path)
    ledger.append(_result(number=1))
    original = path.read_text(encoding="utf-8").strip()

    # Same record_id, different state: a contradiction, not a new verdict.
    tampered = json.loads(original)
    tampered["state"] = State.UNRECONCILED.value
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(tampered) + "\n")

    with pytest.raises(LedgerError, match="more than once with different content"):
        ledger.load()


def test_identical_duplicate_record_id_is_tolerated(tmp_path: Path) -> None:
    """An exact repeat is what an idempotent re-append of a superseded record looks like."""
    path = tmp_path / "ledger.jsonl"
    ledger = Ledger(path)
    ledger.append(_result(number=1))
    line = path.read_text(encoding="utf-8").strip()
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")

    entries, _ = ledger.load()
    assert len(entries) == 2


def test_append_refuses_to_extend_a_corrupt_ledger(tmp_path: Path) -> None:
    """Appending to a file we could not read would bury the damage under a new line."""
    path = tmp_path / "ledger.jsonl"
    path.write_text("garbage\n", encoding="utf-8")
    ledger = Ledger(path)

    with pytest.raises(LedgerError):
        ledger.append(_result())
    # The corrupt file is left exactly as found: no repair, no truncation.
    assert path.read_text(encoding="utf-8") == "garbage\n"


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
