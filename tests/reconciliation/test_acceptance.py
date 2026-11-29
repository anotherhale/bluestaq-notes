"""The acceptance list is an exemption register, and exemptions leak.

Every test here is about the one failure mode that matters: an acceptance that
is wider than the single unprovable verdict it was written for. A gate people
trust has to refuse those at load time, because by the time a real loss appears
the exemption is already in `main` and nobody is reading it.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nexus_reconcile.acceptance import (
    Acceptance,
    AcceptanceError,
    assert_acceptable,
    load_acceptances,
)
from nexus_reconcile.model import (
    PRContext,
    ReconciliationResult,
    State,
)


def _result(state: State) -> ReconciliationResult:
    return ReconciliationResult(
        context=PRContext(
            repo="anotherhale/bluestaq-notes",
            number=3,
            url="https://example.invalid/pull/3",
            title="fixture",
            source_branch="feature",
            dest_branch="main",
            base_sha="c" * 40,
            merge_sha="a" * 40,
            head_sha="b" * 40,
            merge_method="merge",
        ),
        state=state,
        strategy="merge",
        summary="fixture",
        reconciled_at="2026-01-01T00:00:00Z",
    )


def _write(tmp_path: Path, entries: object) -> Path:
    path = tmp_path / "accepted.json"
    path.write_text(json.dumps({"acceptances": entries}), encoding="utf-8")
    return path


def _entry(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "record_id": "abc123",
        "reason": "later work rewrote the file wholesale; unprovable from blobs",
        "accepted_by": "review: PR #10",
        "accepted_at": "2026-01-01T00:00:00Z",
    }
    base.update(overrides)
    return base


def test_missing_file_means_no_acceptances(tmp_path: Path) -> None:
    assert load_acceptances(tmp_path / "absent.json") == ()


def test_valid_acceptance_round_trips(tmp_path: Path) -> None:
    loaded = load_acceptances(_write(tmp_path, [_entry()]))
    assert loaded == (
        Acceptance(
            record_id="abc123",
            reason="later work rewrote the file wholesale; unprovable from blobs",
            accepted_by="review: PR #10",
            accepted_at="2026-01-01T00:00:00Z",
        ),
    )


@pytest.mark.parametrize("field", ["record_id", "reason", "accepted_by", "accepted_at"])
def test_acceptance_without_provenance_is_refused(tmp_path: Path, field: str) -> None:
    """A blank reason is an unexplained mute; a blank author is nobody's decision."""
    path = _write(tmp_path, [_entry(**{field: ""})])
    with pytest.raises(AcceptanceError, match=field):
        load_acceptances(path)


def test_whitespace_only_provenance_is_refused(tmp_path: Path) -> None:
    path = _write(tmp_path, [_entry(accepted_by="   ")])
    with pytest.raises(AcceptanceError, match="accepted_by"):
        load_acceptances(path)


def test_non_json_is_refused_not_ignored(tmp_path: Path) -> None:
    """A corrupt exemption register must not silently become an empty one."""
    path = tmp_path / "accepted.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(AcceptanceError, match="not valid JSON"):
        load_acceptances(path)


def test_wrong_shape_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "accepted.json"
    path.write_text(json.dumps({"acceptances": {"abc": "yes"}}), encoding="utf-8")
    with pytest.raises(AcceptanceError, match="expected an 'acceptances' array"):
        load_acceptances(path)


def test_a_proven_loss_cannot_be_accepted_away() -> None:
    """UNRECONCILED means a path is *missing*. Absence is proof, not doubt."""
    with pytest.raises(AcceptanceError, match="proven missing"):
        assert_acceptable(_result(State.UNRECONCILED), ())


def test_a_passing_record_cannot_be_accepted() -> None:
    """Accepting a passed record hides nothing and means the entry is stale."""
    with pytest.raises(AcceptanceError, match="already passes"):
        assert_acceptable(_result(State.RECONCILED), ())


def test_indeterminate_may_be_accepted() -> None:
    """The only legitimate case: the guard cannot prove either way."""
    assert_acceptable(_result(State.INDETERMINATE), ())
