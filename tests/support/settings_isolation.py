"""Keep ``Settings`` from reading the shell a test run was started from.

``Settings`` is a ``pydantic_settings`` model with no env prefix, so it resolves
every field from the process environment and from a ``.env`` in the working
directory. Tests construct it expecting the remaining fields to be defaults, so
without isolation the suite asserts whatever the developer exported — and the
variables ``AGENTS.md`` documents for running the app locally are exactly the
ones that break it (issue #69).
"""

from __future__ import annotations

import os
from collections.abc import Mapping

import pytest

from notes_service.bootstrap.config import Settings

#: Every ``Settings`` field name, lower-cased. Environment matching is
#: case-insensitive (``case_sensitive=False``), so the comparison is too.
SETTINGS_FIELD_NAMES: frozenset[str] = frozenset(name.lower() for name in Settings.model_fields)


def settings_env_names(environ: Mapping[str, str]) -> tuple[str, ...]:
    """The variables in ``environ`` that ``Settings`` would read.

    Derived from the model rather than hand-maintained, so a setting added later
    is isolated automatically instead of silently reintroducing the leak.
    """
    return tuple(name for name in environ if name.lower() in SETTINGS_FIELD_NAMES)


def isolate_settings_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make ``Settings`` resolve from its own defaults, not the developer's shell.

    Two channels have to be closed. The process environment is the obvious one.
    The ``.env`` file is the other, and it cannot be closed at the call sites:
    ``Settings()`` is also constructed inside the CLI, which tests drive in
    process, so passing ``_env_file=None`` everywhere a *test* builds settings
    would still leave a stray ``.env`` able to change a CLI test. Disabling the
    class-level default closes both.
    """
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    for name in settings_env_names(os.environ):
        monkeypatch.delenv(name, raising=False)
