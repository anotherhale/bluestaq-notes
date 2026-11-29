"""Make the ``tools/`` reconciliation package importable from the test suite.

``nexus_reconcile`` is an operator tool, not part of the shipped service, so it lives
outside ``src/notes_service`` and is not installed. The tests import it by path.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_HERE = Path(__file__).resolve().parent
TOOLS = _HERE.parents[1] / "tools"
for _path in (TOOLS, _HERE):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from fixtures import Repo  # noqa: E402  (needs the path above)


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
    return r
