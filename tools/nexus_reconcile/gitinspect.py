"""Read-only git evidence gathering, behind a narrow interface.

The reconciler asks questions about *content*, never about names. Every question
reduces to one of five git reads, and each is deliberately read-only: this module
cannot commit, push, merge, cherry-pick or check out. R41 detects and reports; it
never repairs. Requirement 11 forbids the audit from moving historical work, so
the capability simply does not exist here rather than being merely unused.

The interface exists so the algorithm in :mod:`nexus_reconcile.reconcile` can be
exercised against real repositories in tests AND against a fabricated graph,
without either path mocking the algorithm itself.
"""

from __future__ import annotations

import subprocess
from typing import Protocol

from .model import ZERO_SHA, ChangeKind, PathChange


class GitError(RuntimeError):
    """A git invocation failed for a reason the caller must not ignore."""


class GitInspector(Protocol):
    """The complete evidence surface the reconciliation algorithm may use."""

    def resolve(self, rev: str) -> str | None:
        """Resolve a revision to a full commit sha, or ``None`` if absent."""

    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        """Whether ``ancestor`` is reachable from ``descendant``."""

    def diff(self, base: str, head: str) -> tuple[PathChange, ...]:
        """Path-level changes with blob ids, between two commits."""

    def blobs_at(self, rev: str, paths: tuple[str, ...]) -> dict[str, str | None]:
        """Blob id of each path at ``rev``; ``None`` where the path is absent."""

    def subject(self, sha: str) -> str:
        """The first line of a commit message."""

    def commits_between(self, exclude: str, include: str) -> tuple[str, ...]:
        """Commits reachable from ``include`` but not from ``exclude``."""

    def changed_paths(self, sha: str) -> tuple[PathChange, ...]:
        """The changes a single commit introduced, relative to its first parent."""

    def parent_counts(self, sha: str) -> int | None:
        """How many parents a commit has; ``None`` when it cannot be read."""

    def blobs_seen(self, rev: str, paths: tuple[str, ...]) -> dict[str, frozenset[str]]:
        """Every blob this path has ever held in the history reachable from ``rev``."""


def parse_raw_diff(text: str) -> tuple[PathChange, ...]:
    """Parse ``git diff --raw --no-renames`` output into :class:`PathChange`.

    Renames are disabled on purpose. With rename detection on, the answer to
    "did this path change" depends on a similarity threshold and on the
    contents of the other side, so the same PR could reconcile differently
    against two destinations. ``--no-renames`` makes it a rename appear as an
    add plus a delete, which is unambiguous and stable.

    The raw format is one line per path::

        :100644 100644 <src-blob> <dst-blob> <status>\\t<path>

    A blob of all zeroes means "does not exist on that side".
    """
    changes: list[PathChange] = []
    for line in text.splitlines():
        if not line.startswith(":"):
            continue
        try:
            meta, path = line.split("\t", 1)
        except ValueError:
            continue
        fields = meta[1:].split(" ")
        if len(fields) < 5:
            continue
        src_blob, dst_blob, status = fields[2], fields[3], fields[4]
        src = None if src_blob == ZERO_SHA else src_blob
        dst = None if dst_blob == ZERO_SHA else dst_blob
        letter = status[0]
        if letter == "A" or (letter == "M" and src is None):
            kind = ChangeKind.ADDED
        elif letter == "D" or (letter == "M" and dst is None):
            kind = ChangeKind.DELETED
        else:
            kind = ChangeKind.MODIFIED
        changes.append(PathChange(path=path, kind=kind, base_blob=src, head_blob=dst))
    return tuple(changes)


class SubprocessGit:
    """A :class:`GitInspector` backed by the ``git`` binary.

    Every method is a read. ``_run`` refuses any subcommand outside the allowed
    read-only set, so a future edit cannot quietly turn the guard into a writer.
    """

    _READ_ONLY = frozenset(
        {
            "cat-file",
            "diff",
            "log",
            "merge-base",
            "rev-list",
            "rev-parse",
            "show",
        }
    )

    def __init__(self, cwd: str | None = None) -> None:
        self._cwd = cwd

    def _run(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return self._run_stdin(*(args), _input=None, check=check)

    def _run_stdin(
        self, *args: str, _input: str | None = None, check: bool = True
    ) -> subprocess.CompletedProcess[str]:
        if args and args[0] not in self._READ_ONLY:
            raise GitError(f"refusing non-read-only git subcommand: {args[0]}")
        result = subprocess.run(
            ["git", *args],
            cwd=self._cwd,
            input=_input,
            capture_output=True,
            text=True,
            check=False,
        )
        if check and result.returncode != 0:
            raise GitError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
        return result

    def resolve(self, rev: str) -> str | None:
        if not rev:
            return None
        result = self._run("rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}", check=False)
        if result.returncode != 0:
            return None
        return result.stdout.strip() or None

    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        result = self._run("merge-base", "--is-ancestor", ancestor, descendant, check=False)
        if result.returncode not in (0, 1):
            raise GitError(f"merge-base failed: {result.stderr.strip()}")
        return result.returncode == 0

    def diff(self, base: str, head: str) -> tuple[PathChange, ...]:
        result = self._run("diff", "--raw", "--no-renames", "--no-abbrev", base, head)
        return parse_raw_diff(result.stdout)

    def blobs_at(self, rev: str, paths: tuple[str, ...]) -> dict[str, str | None]:
        if not paths:
            return {}
        # `rev:path` cannot contain a newline in a git tree path, so the request
        # is unambiguous without quoting. A path missing at `rev` is reported by
        # cat-file as "<input> missing" rather than as a blob.
        request = "".join(f"{rev}:{path}\n" for path in paths)
        result = self._run_stdin(
            "cat-file", "--batch-check=%(objectname) %(objecttype)", _input=request
        )
        out: dict[str, str | None] = {}
        lines = result.stdout.splitlines()
        for path, line in zip(paths, lines, strict=False):
            parts = line.split()
            if len(parts) == 2 and parts[1] == "blob":
                out[path] = parts[0]
            else:
                out[path] = None
        return out

    def subject(self, sha: str) -> str:
        result = self._run("show", "-s", "--format=%s", sha, check=False)
        return result.stdout.strip()

    def commits_between(self, exclude: str, include: str) -> tuple[str, ...]:
        result = self._run("rev-list", "--no-merges", f"{exclude}..{include}", check=False)
        if result.returncode != 0:
            return ()
        return tuple(line for line in result.stdout.split() if line)

    def changed_paths(self, sha: str) -> tuple[PathChange, ...]:
        result = self._run(
            "diff", "--raw", "--no-renames", "--no-abbrev", f"{sha}^", sha, check=False
        )
        if result.returncode != 0:
            return ()
        return parse_raw_diff(result.stdout)

    def parent_counts(self, sha: str) -> int | None:
        result = self._run("rev-list", "--parents", "-n", "1", sha, check=False)
        if result.returncode != 0:
            return None
        fields = result.stdout.split()
        if not fields:
            return None
        return len(fields) - 1

    def blobs_seen(self, rev: str, paths: tuple[str, ...]) -> dict[str, frozenset[str]]:
        """Every blob each path has ever held in the history reachable from ``rev``.

        ``--no-renames`` for the same reason as :func:`parse_raw_diff`: the
        answer must not depend on a similarity heuristic. A deletion ends a
        path's history there (``--full-history`` still reports it, and the
        removal is what makes "was it ever here" answerable at all).
        """
        seen: dict[str, set[str]] = {path: set() for path in paths}
        if not paths:
            return {}
        result = self._run(
            "log",
            "--format=",
            "--raw",
            "--no-abbrev",
            "--no-renames",
            "--full-history",
            rev,
            "--",
            *paths,
            check=False,
        )
        if result.returncode != 0:
            return {path: frozenset() for path in paths}
        for line in result.stdout.splitlines():
            if not line.startswith(":"):
                continue
            fields = line.split("\t")
            meta = fields[0].split()
            if len(meta) < 5:
                continue
            status, blob = meta[4], meta[3]
            for path in fields[1:]:
                if path in seen and status != "D" and blob.strip("0"):
                    seen[path].add(blob)
        return {path: frozenset(blobs) for path, blobs in seen.items()}
