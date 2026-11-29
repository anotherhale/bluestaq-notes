"""Reviewed acceptances for findings the guard cannot resolve on its own.

A brand-new control that is red on arrival is a control people mute. This
repository's history contains a handful of paths the guard genuinely cannot
prove delivered -- files rewritten wholesale by later work, where the
destination content equals neither the PR's base nor its head. That is not a
defect in the change; it is the honest limit of what git history can show, and
*today's* reader can no longer tell a legitimate rewrite from a silent loss by
looking at blobs alone.

So an acceptance is per record, carries a reason, and names the person or the
review that granted it. It is a reviewed decision on the record, not a mute
switch:

* an acceptance covers one ``record_id`` (one verdict, one PR, one pair of
  shas). A later verdict for the same PR has a different id and is *not*
  covered.
* an acceptance cannot hide a `MISSING` path. Missing means the destination
  still holds the pre-PR content -- proof of absence. Only ``INDETERMINATE``
  verdicts may be accepted, because only they mean "cannot prove".
* an acceptance with no reason or no author is rejected at load time, so it
  cannot be created by accident or by a script.

The alternative -- suppressing by path or by PR number -- would let a real loss
arrive later under cover of an old exemption. Only exact verdict ids are
accepted.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .model import ReconciliationResult, State

DEFAULT_ACCEPTANCES_PATH = Path("docs/NEXUS/reconciliation-accepted.json")


class AcceptanceError(ValueError):
    """An acceptance file that would weaken the guard was refused."""


@dataclass(frozen=True)
class Acceptance:
    record_id: str
    reason: str
    accepted_by: str
    accepted_at: str

    def to_json(self) -> dict[str, str]:
        return {
            "record_id": self.record_id,
            "reason": self.reason,
            "accepted_by": self.accepted_by,
            "accepted_at": self.accepted_at,
        }


def load_acceptances(path: Path) -> tuple[Acceptance, ...]:
    """Read the acceptance list, refusing anything that would mute a real loss."""
    if not path.exists():
        return ()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise AcceptanceError(f"{path}: not valid JSON ({exc})") from exc
    entries = data.get("acceptances") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise AcceptanceError(f"{path}: expected an 'acceptances' array")

    out: list[Acceptance] = []
    for index, raw in enumerate(entries):
        if not isinstance(raw, dict):
            raise AcceptanceError(f"{path}: acceptance #{index} is not an object")
        record_id = str(raw.get("record_id") or "").strip()
        reason = str(raw.get("reason") or "").strip()
        accepted_by = str(raw.get("accepted_by") or "").strip()
        accepted_at = str(raw.get("accepted_at") or "").strip()
        # A blank reason or author is the difference between a reviewed
        # exception and an unattributed mute. Refuse both.
        for name, value in (
            ("record_id", record_id),
            ("reason", reason),
            ("accepted_by", accepted_by),
            ("accepted_at", accepted_at),
        ):
            if not value:
                raise AcceptanceError(f"{path}: acceptance #{index} is missing {name!r}")
        out.append(
            Acceptance(
                record_id=record_id,
                reason=reason,
                accepted_by=accepted_by,
                accepted_at=accepted_at,
            )
        )
    return tuple(out)


def assert_acceptable(result: ReconciliationResult, acceptances: tuple[Acceptance, ...]) -> None:
    """Refuse an acceptance that tries to cover a *proven* loss.

    Checked at load-time by the CLI against the ledger, so a stale or
    over-broad acceptance fails loudly instead of silently exempting a MISSING
    verdict.
    """
    if result.state is State.RECONCILED:
        raise AcceptanceError(
            f"record {result.record_id} already passes; accepting it would hide nothing "
            "and suggests the acceptance is stale"
        )
    if result.state is State.UNRECONCILED:
        raise AcceptanceError(
            f"record {result.record_id} is UNRECONCILED (paths are proven missing); "
            "a missing path may not be accepted away -- deliver it or revert the "
            "acceptance"
        )
