"""The suite must not read the shell it was started from (issue #69).

``Settings`` is a ``pydantic_settings`` model with no env prefix, so it resolves
every field from the process environment and from a ``.env`` in the working
directory. Tests construct it expecting the remaining fields to be defaults, so
without isolation the suite asserts whatever the developer exported — and the
variables ``AGENTS.md`` documents for running the app locally are exactly the
ones that break it. See ``tests/conftest.py`` for the fixture that closes this.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from notes_service.bootstrap.config import Settings
from notes_service.infrastructure.db.seed import DEMO_USERS
from tests.support.settings_isolation import (
    SETTINGS_FIELD_NAMES,
    isolate_settings_environment,
    settings_env_names,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
ALICE = DEMO_USERS[0].id


def test_every_settings_field_is_covered_by_the_isolation() -> None:
    """A setting added later is isolated automatically, not silently missed."""
    assert {name.lower() for name in Settings.model_fields} == SETTINGS_FIELD_NAMES
    polluted = {name.upper(): "1" for name in Settings.model_fields}
    assert set(settings_env_names(polluted)) == set(polluted)


def test_a_mixed_case_variable_is_recognised() -> None:
    """pydantic-settings matches case-insensitively, so the isolation must too."""
    assert settings_env_names({"Default_Page_Size": "3"}) == ("Default_Page_Size",)
    assert settings_env_names({"NOT_A_SETTING": "3"}) == ()


def test_the_isolation_removes_a_developer_variable() -> None:
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("DEFAULT_PAGE_SIZE", "3")
        isolate_settings_environment(patch)
        assert "DEFAULT_PAGE_SIZE" not in os.environ


def test_a_stray_dotenv_in_the_working_directory_is_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other channel: a ``.env`` in the cwd must not change a test's defaults."""
    (tmp_path / ".env").write_text("DEFAULT_PAGE_SIZE=3\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    # Control: the file really is a settings source, so the assertion below is
    # about the isolation rather than about pydantic ignoring .env files.
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(Settings.model_config, "env_file", ".env")
        assert Settings().default_page_size == 3

    assert Settings().default_page_size == 20


def test_an_explicitly_set_variable_is_still_read(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolation must not remove coverage of environment parsing."""
    monkeypatch.setenv("DEFAULT_PAGE_SIZE", "3")

    assert Settings().default_page_size == 3


def test_a_polluted_shell_cannot_change_a_test_outcome() -> None:
    """End-to-end: run a real test through the real conftest with a dirty shell.

    ``test_an_unset_allowlist_grants_nothing`` asserts a default, so it fails if
    ``OPS_OPERATOR_USER_IDS`` reaches ``Settings``. Running it in a subprocess is
    what makes this a proof about the suite rather than about the fixture object.
    """
    polluted = {
        **os.environ,
        "OPS_OPERATOR_USER_IDS": f"{ALICE}:*",
        "DEFAULT_PAGE_SIZE": "3",
        "ASK_MAX_SCAN": "1",
        "ASK_COMPOSER": "model",
        "ASK_COMPOSER_ENDPOINT": "https://example.test/answer",
    }

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "tests/bootstrap/test_operator_grants.py::test_an_unset_allowlist_grants_nothing",
            "-q",
            "-p",
            "no:cacheprovider",
        ],
        cwd=REPO_ROOT,
        env=polluted,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stdout + result.stderr
