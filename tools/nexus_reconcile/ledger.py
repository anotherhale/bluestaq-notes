"""The reconciliation ledger: durable, append-only, idempotent.

Design choice: a JSON Lines file committed to the repository, not a database and
not a branch. The reasons, and the one it rules out:

* **Committed, because the evidence has to outlive the branch.** The whole
  incident is that mutable things (the source branch, the CI verdict, the
  tracking prose) told a story that was no longer true. Evidence stored on the
  thing it describes is evidence that can be rewritten with it. A file in
  ``main`` moves only when someone reviews a commit.
* **JSONL, because appending is the only operation.** Each record is one line,
  so a new reconciliation adds a line instead of rewriting the file. That makes
  a duplicate run cheap to detect and impossible to corrupt, and it keeps a
  prior verdict on disk even after a later one contradicts it. A single JSON
  object per PR would have to be overwritten, which destroys the history the
  task explicitly requires be preserved.
* **Not a database, because a migration is a bigger change than the defect.**
  The repository already carries its durable state as reviewed files in git
  (``docs/NEXUS/``); this follows that convention rather than inventing a
  second, parallel one.

Idempotency is by ``record_id``, which is a hash of *what was judged*. A retried
workflow re-derives the same id and appends nothing. A genuine change in the
verdict (destination moved, branch advanced) derives a new id and appends.

Safety: the write is atomic at the process level (write to a temp file in the
same directory, then ``os.replace``), so an interrupted run leaves either the old
file or the new one, never a half-written line.

**Reads are fail-closed.** A malformed, truncated, wrongly-shaped or
duplicate-invalid record is a *hard* error, not a line to skip. Skipping was the
original behaviour and it is the wrong trade: the ledger is the evidence, so a
corrupt ledger means the evidence is untrustworthy, and a guard that quietly
ignores the part it cannot parse reports a clean bill of health from a file it
did not fully read. The failure mode this replaces was "one bad line disables
the guard forever" -- but a guard that *says so* is a working guard; a guard
that silently drops a record is not. Nothing is repaired or discarded: the file
is left exactly as found, the error names the line, and the caller fails.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .model import (
    ChangeKind,
    Outcome,
    PathVerification,
    PostMergeCommit,
    PostMergeStatus,
    PRContext,
    ReconciliationResult,
    SourceCommitState,
    State,
)

LEDGER_SCHEMA_VERSION = 1
DEFAULT_LEDGER_PATH = Path("docs/NEXUS/reconciliation-ledger.jsonl")


class LedgerError(ValueError):
    """The ledger cannot be trusted: a record is corrupt, invalid or duplicated.

    Raised instead of skipping, so a damaged ledger fails the gate loudly and
    names the line. The original file is never rewritten on this path.
    """


def _pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    return dict(pairs)


@dataclass(frozen=True)
class LedgerEntry:
    """One persisted reconciliation verdict, with the evidence it was based on."""

    record_id: str
    schema_version: int
    result: ReconciliationResult
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def pr_number(self) -> int:
        return self.result.context.number

    @property
    def state(self) -> State:
        return self.result.state

    def to_json(self, *, full: bool = False) -> dict[str, Any]:
        """Serialise to a plain dict. No credentials, paths or env values.

        ``full=False`` (the default, and what gets committed) omits the
        per-path detail for paths that *were* proven delivered. That is not a
        loss of evidence: delivery is a pure function of the four recorded
        shas, so ``--full`` on the same record regenerates exactly what was
        elided. Keeping it would have put ~272 KB of per-file prose into the
        repository for six PRs, growing without bound, in a file people are
        meant to read and diff.
        """
        ctx = self.result.context
        post = self.result.post_merge
        paths = self.result.paths
        if not full:
            paths = tuple(p for p in paths if p.outcome is not Outcome.DELIVERED)
        counts: dict[str, int] = {}
        for verification in self.result.paths:
            counts[verification.outcome.value] = counts.get(verification.outcome.value, 0) + 1
        return {
            "schema_version": self.schema_version,
            "record_id": self.record_id,
            "guard_version": self.result.guard_version,
            "reconciled_at": self.result.reconciled_at,
            "repo": ctx.repo,
            "pr_number": ctx.number,
            "pr_url": ctx.url,
            "pr_title": ctx.title,
            "source_branch": ctx.source_branch,
            "source_repo": ctx.source_repo,
            "source_commits_origin": ctx.source_commits_origin,
            "dest_branch": ctx.dest_branch,
            "base_sha": ctx.base_sha,
            "head_sha": ctx.head_sha,
            "merge_sha": ctx.merge_sha,
            "merge_method": ctx.merge_method,
            "merged_at": ctx.merged_at,
            "dest_tip": ctx.dest_tip,
            "state": self.result.state.value,
            "strategy": self.result.strategy,
            "summary": self.result.summary,
            "diagnostics": list(self.result.diagnostics),
            "path_counts": counts,
            "paths": [
                {
                    "path": p.path,
                    "kind": p.kind.value,
                    "outcome": p.outcome.value,
                    "detail": p.detail,
                }
                for p in paths
            ],
            "source_commits": [
                {
                    "sha": c.sha,
                    "subject": c.subject,
                    "ancestor": c.ancestor,
                    "delivered": c.delivered,
                    "detail": c.detail,
                }
                for c in self.result.source_commit_states
                if full or not c.delivered
            ],
            "post_merge": None
            if post is None
            else {
                "advanced": post.advanced,
                "recorded_head": post.recorded_head,
                "current_head": post.current_head,
                "detail": post.detail,
                "commit_counts": {
                    "total": len(post.commits),
                    "undelivered": sum(1 for c in post.commits if not c.represented),
                },
                "commits": [
                    {
                        "sha": c.sha,
                        "subject": c.subject,
                        "represented": c.represented,
                        "paths": list(c.paths),
                    }
                    for c in post.commits
                    if full or not c.represented
                ],
            },
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> LedgerEntry:
        """Rebuild an entry from disk, refusing anything structurally invalid.

        The identifying fields are *required and type-checked*. Without this a
        syntactically valid but wrong-shaped object (``{"unexpected": "shape"}``)
        would be accepted and defaulted into a phantom INDETERMINATE record for
        PR #0, which then counts as an open finding forever. A string PR number
        or a non-integer schema version is equally a sign the record was not
        written by this guard, so it is refused rather than coerced -- coercion
        would turn a corrupt record into a plausible-looking one.
        """
        record_id = data.get("record_id")
        if not isinstance(record_id, str) or not record_id:
            raise ValueError("ledger record has a missing, non-string or empty 'record_id'")
        pr_number = data.get("pr_number")
        if not isinstance(pr_number, int) or isinstance(pr_number, bool):
            raise ValueError("ledger record has a missing or non-integer 'pr_number'")
        state = data.get("state")
        if not isinstance(state, str):
            raise ValueError("ledger record has a missing or non-string 'state'")
        State(state)  # refuses an unknown state value

        post_raw = data.get("post_merge")
        post = None
        if isinstance(post_raw, dict):
            post = PostMergeStatus(
                advanced=bool(post_raw.get("advanced")),
                recorded_head=post_raw.get("recorded_head"),
                current_head=post_raw.get("current_head"),
                detail=str(post_raw.get("detail", "")),
                commits=tuple(
                    PostMergeCommit(
                        sha=str(c.get("sha", "")),
                        subject=str(c.get("subject", "")),
                        represented=bool(c.get("represented")),
                        paths=tuple(str(p) for p in c.get("paths", [])),
                    )
                    for c in post_raw.get("commits", [])
                ),
            )
        ctx = PRContext(
            repo=str(data.get("repo", "")),
            number=int(data.get("pr_number", 0)),
            url=str(data.get("pr_url", "")),
            title=str(data.get("pr_title", "")),
            source_branch=str(data.get("source_branch", "")),
            source_repo=str(data.get("source_repo", "")),
            source_commits_origin=str(data.get("source_commits_origin", "")),
            dest_branch=str(data.get("dest_branch", "")),
            base_sha=data.get("base_sha"),
            head_sha=data.get("head_sha"),
            merge_sha=data.get("merge_sha"),
            merge_method=str(data.get("merge_method", "")),
            merged_at=data.get("merged_at"),
            dest_tip=data.get("dest_tip"),
        )
        result = ReconciliationResult(
            context=ctx,
            state=State(str(data.get("state", State.INDETERMINATE.value))),
            strategy=str(data.get("strategy", "")),
            summary=str(data.get("summary", "")),
            paths=tuple(
                PathVerification(
                    path=str(p.get("path", "")),
                    kind=ChangeKind(str(p.get("kind", ChangeKind.MODIFIED.value))),
                    outcome=Outcome(str(p.get("outcome", Outcome.UNVERIFIABLE.value))),
                    detail=str(p.get("detail", "")),
                )
                for p in data.get("paths", [])
            ),
            source_commit_states=tuple(
                SourceCommitState(
                    sha=str(c.get("sha", "")),
                    subject=str(c.get("subject", "")),
                    ancestor=bool(c.get("ancestor")),
                    delivered=c.get("delivered"),
                    detail=str(c.get("detail", "")),
                )
                for c in data.get("source_commits", [])
            ),
            post_merge=post,
            diagnostics=tuple(str(d) for d in data.get("diagnostics", [])),
            guard_version=str(data.get("guard_version", "")),
            reconciled_at=str(data.get("reconciled_at", "")),
        )
        return cls(
            record_id=str(data.get("record_id", result.record_id)),
            schema_version=int(data.get("schema_version", LEDGER_SCHEMA_VERSION)),
            result=result,
            raw=data,
        )


@dataclass
class AppendOutcome:
    """What an append actually did, so the caller can report it honestly."""

    appended: bool
    record_id: str
    reason: str


class Ledger:
    """An append-only JSONL ledger of reconciliation verdicts."""

    def __init__(self, path: Path | str = DEFAULT_LEDGER_PATH) -> None:
        self._path = Path(path)

    @property
    def path(self) -> Path:
        return self._path

    def load(self) -> tuple[list[LedgerEntry], int]:
        """Read every record, or raise :class:`LedgerError` naming the bad line.

        Fail-closed by design. Three kinds of damage are refused rather than
        tolerated, because each one would let the gate report a verdict from
        evidence it could not actually read:

        * **Malformed JSON / a partial (truncated) line** -- the write was
          interrupted or the file was hand-edited. Either way the missing
          records are unknown, and "unknown" must not read as "clean".
        * **Structurally invalid** -- syntactically fine but missing the
          identifying fields. Accepting one would default it into a phantom
          record and silently change the verdict set.
        * **Duplicate-invalid** -- the *same* ``record_id`` appearing twice with
          *different* content. The ledger is append-only and idempotent, so a
          repeated id with differing bytes is a contradiction: one of the two is
          not what was written. (An identical repeat is legitimate and allowed;
          it is what an idempotent re-append of a superseded record looks like.)

        The second return value is retained for callers and reporting, and is
        always ``0``: a non-zero count can no longer exist, because a skipped
        line now raises. Keeping the shape avoids a silent behaviour change at
        every call site.
        """
        if not self._path.exists():
            return [], 0
        entries: list[LedgerEntry] = []
        seen: dict[str, str] = {}
        for number, line in enumerate(self._path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                data = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise LedgerError(
                    f"{self._path}:{number}: malformed JSON ({exc.msg}) -- the ledger is "
                    "evidence and a record that cannot be read cannot be ignored"
                ) from exc
            if not isinstance(data, dict):
                raise LedgerError(
                    f"{self._path}:{number}: record is {type(data).__name__}, not a JSON object"
                )
            try:
                entry = LedgerEntry.from_json(data)
            except (ValueError, TypeError, KeyError) as exc:
                raise LedgerError(
                    f"{self._path}:{number}: invalid record ({exc}) -- refusing a "
                    "wrong-shaped record rather than defaulting it into a phantom verdict"
                ) from exc

            previous = seen.get(entry.record_id)
            if previous is not None and previous != stripped:
                raise LedgerError(
                    f"{self._path}:{number}: record_id {entry.record_id} appears more than "
                    "once with different content -- the ledger is append-only and "
                    "idempotent, so this is a contradiction, not a new verdict"
                )
            seen[entry.record_id] = stripped
            entries.append(entry)
        return entries, 0

    def latest_for_pr(self, pr_number: int, repo: str | None = None) -> LedgerEntry | None:
        """The most recently appended live record for a PR.

        "Live" matters: a superseded record stays on disk for audit but must not
        decide the gate, or a fixed finding could never turn green.
        """
        entries, _ = self.load()
        candidates = [
            e
            for e in entries
            if e.pr_number == pr_number and (repo is None or e.result.context.repo == repo)
        ]
        return candidates[-1] if candidates else None

    def history_for_pr(self, pr_number: int, repo: str | None = None) -> tuple[LedgerEntry, ...]:
        entries, _ = self.load()
        return tuple(
            e
            for e in entries
            if e.pr_number == pr_number and (repo is None or e.result.context.repo == repo)
        )

    def append(self, result: ReconciliationResult, *, full: bool = False) -> AppendOutcome:
        """Append a verdict unless an identical one is already the latest record.

        Duplicate detection is scoped to the same PR: two different PRs may
        legitimately have byte-identical evidence fields and must both be
        recorded. It compares ``record_id``, which is derived from the verdict
        and its shas -- not from how the record was serialised -- so a compact
        and a ``full`` write of the same verdict are the same record.

        A corrupt ledger raises here (via :meth:`load`) instead of being extended.
        Appending to a file we could not fully read would bury the corruption
        under a new line and make the damage harder to find, not easier.
        """
        entries, _ = self.load()
        record_id = result.record_id
        same_pr = [e for e in entries if e.pr_number == result.context.number]
        if same_pr and same_pr[-1].record_id == record_id:
            return AppendOutcome(
                appended=False,
                record_id=record_id,
                reason="identical verdict already recorded as the latest entry (idempotent)",
            )

        entry = LedgerEntry(
            record_id=record_id,
            schema_version=LEDGER_SCHEMA_VERSION,
            result=result,
            raw={},
        )
        payload = json.dumps(entry.to_json(full=full), sort_keys=True, ensure_ascii=False)
        self._append_line(payload)
        return AppendOutcome(appended=True, record_id=record_id, reason="appended")

    def _append_line(self, line: str) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        existing = self._path.read_text(encoding="utf-8") if self._path.exists() else ""
        if existing and not existing.endswith("\n"):
            existing += "\n"
        fd, tmp_name = tempfile.mkstemp(dir=str(self._path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(existing)
                handle.write(line)
                handle.write("\n")
            os.replace(tmp_name, self._path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise

    def unresolved(self, repo: str | None = None) -> tuple[LedgerEntry, ...]:
        """Every PR whose most recent verdict is not RECONCILED.

        Requirement 8B: a finding must not disappear by ageing out of a lookback
        window, so this reads the whole ledger rather than a recent slice.
        """
        entries, _ = self.load()
        latest: dict[tuple[str, int], LedgerEntry] = {}
        for entry in entries:
            if repo is not None and entry.result.context.repo != repo:
                continue
            latest[(entry.result.context.repo, entry.pr_number)] = entry
        return tuple(e for e in latest.values() if e.state is not State.RECONCILED)
