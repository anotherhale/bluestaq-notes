"""Build real, disposable git repositories for reconciliation tests.

Mocking git would prove nothing here: the entire defect is a disagreement between
what git *appears* to say (a merged PR, a green branch) and what git's content
*actually* says (blobs on the destination). A test built on fabricated shas would
encode the same misunderstanding as the guard. So every scenario below is a real
repository built with real commits, real merges, and real squash merges, and the
guard runs against it with the real ``git`` binary.

Each repo is built under a temporary directory with a fixed identity, so nothing
depends on the developer's git config and concurrent test runs cannot collide.
"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

_IDENTITY = {
    "GIT_AUTHOR_NAME": "R41 Test",
    "GIT_AUTHOR_EMAIL": "r41@example.invalid",
    "GIT_COMMITTER_NAME": "R41 Test",
    "GIT_COMMITTER_EMAIL": "r41@example.invalid",
    "GIT_AUTHOR_DATE": "2026-01-01T00:00:00Z",
    "GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z",
}


@dataclass
class Repo:
    """A real git repository that tests drive commit by commit."""

    path: Path

    def git(self, *args: str, check: bool = True) -> str:
        env = {**os.environ, **_IDENTITY, "GIT_CONFIG_GLOBAL": "/dev/null"}
        result = subprocess.run(
            ["git", *args],
            cwd=self.path,
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        if check and result.returncode != 0:
            raise AssertionError(f"git {' '.join(args)} failed: {result.stderr}")
        return result.stdout.strip()

    def write(self, rel: str, content: str) -> None:
        target = self.path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    def commit(self, message: str, **files: str) -> str:
        for rel, content in files.items():
            self.write(rel.replace("__", "/").replace("_dot_", "."), content)
        self.git("add", "-A")
        self.git("commit", "-m", message)
        sha = self.git("rev-parse", "HEAD")
        self._sync_origin()
        return sha

    def _sync_origin(self) -> None:
        """Mirror the checked-out branch to ``refs/remotes/origin/<branch>``.

        A real clone only knows about a branch through its remote-tracking ref,
        and the guard deliberately refuses to treat a local branch as evidence.
        Committing here therefore models a push as well: without this the
        fixture would be a repository that could never exist in production.
        """
        branch = self.git("rev-parse", "--abbrev-ref", "HEAD")
        if branch and branch != "HEAD":
            self.git("update-ref", f"refs/remotes/origin/{branch}", "HEAD")

    def push(self, branch: str) -> None:
        """Publish the current state of ``branch`` as the remote knows it."""
        self.git("update-ref", f"refs/remotes/origin/{branch}", branch)

    def delete_remote_branch(self, branch: str) -> None:
        self.git("update-ref", "-d", f"refs/remotes/origin/{branch}")

    def sha(self, rev: str = "HEAD") -> str:
        return self.git("rev-parse", rev)

    def checkout(self, ref: str, *, create: bool = False) -> None:
        if create:
            self.git("checkout", "-b", ref)
        else:
            self.git("checkout", ref)


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    """An empty repository with ``main`` checked out and one seed commit."""
    root = tmp_path / "r41-repo"
    root.mkdir()
    r = Repo(path=root)
    r.git("init", "-b", "main")
    r.git("config", "commit.gpgsign", "false")
    r.write("README.md", "# r41 fixture\n")
    r.git("add", "-A")
    r.git("commit", "-m", "initial")
    r.push("main")
    return r


def blob_of(repo: Repo, rev: str, path: str) -> str:
    """The blob id of ``path`` at ``rev``, or an empty string when absent."""
    out = repo.git("rev-parse", f"{rev}:{path}", check=False)
    return out
