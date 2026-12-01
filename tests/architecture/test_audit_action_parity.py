"""The audit-action vocabulary is one list, mirrored once, and held to itself.

`AuditAction` is declared twice: as a `StrEnum` in
`domain/organization/audit.py`, and as a TypeScript union in
`frontend/src/api/types.ts`. TypeScript enforces the *consequences* of the
union -- `AUDIT_ACTION_LABELS` is a `Record<AuditAction, string>`, so a missing
label is a compile error -- but nothing enforces that the union matches the
enum. It did not.

NEX-134 found `audit.exported` in that gap: the server has emitted it since
NEX-127, the union omitted it, so those rows rendered as a raw dotted string and
the action was absent from the filter list. The type checker could not see the
problem because both sides were internally consistent -- the frontend was
self-consistently incomplete.

That is the general shape: a mirror cannot detect its own staleness, and the
only reliable detector is a test that reads both declarations and compares
them. Two properties are asserted here:

* the two sets are **equal in both directions**, so a value added to one side
  and not the other fails, whichever side it was added to; and
* each extractor **finds** its declaration, so a refactor that renames the type
  or moves the file fails loudly instead of extracting nothing and comparing
  two empty sets -- the vacuous-pass failure mode that makes drift guards
  worthless. Each extractor also proves it can see a known value, and the
  parsing helpers are unit-tested against synthetic input that is missing a
  value on purpose.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AUDIT_DOMAIN = ROOT / "src" / "notes_service" / "domain" / "organization" / "audit.py"
FRONTEND_TYPES = ROOT / "frontend" / "src" / "api" / "types.ts"

#: One value from each end of the enum's history. Present in both declarations
#: today, and the cheapest proof that an extractor read a real declaration
#: rather than returning an empty set that would compare equal to anything.
SENTINELS = ("organization.created", "member.deprovisioned", "audit.exported")


def python_actions(source: str) -> set[str]:
    """The string values of ``class AuditAction`` in ``source``."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "AuditAction":
            values = {
                stmt.value.value
                for stmt in node.body
                if isinstance(stmt, (ast.Assign, ast.AnnAssign))
                and isinstance(stmt.value, ast.Constant)
                and isinstance(stmt.value.value, str)
            }
            if not values:
                raise AssertionError("class AuditAction declares no string values")
            return values
    raise AssertionError("no class AuditAction found")


def frontend_actions(source: str) -> set[str]:
    """The string literals of ``export type AuditAction = ...`` in ``source``."""
    match = re.search(r"export type AuditAction\s*=([^;]*);", source, re.DOTALL)
    if match is None:
        raise AssertionError("no `export type AuditAction = ...;` declaration found")
    # A comment inside the union block is prose, not a member; leaving it in
    # would invent a phantom value and fail the comparison for the wrong reason.
    body = re.sub(r"//[^\n]*", "", match.group(1))
    values = set(re.findall(r'"([^"]+)"', body))
    if not values:
        raise AssertionError("the AuditAction union declares no string literals")
    return values


def test_python_declaration_is_readable() -> None:
    actions = python_actions(AUDIT_DOMAIN.read_text(encoding="utf-8"))
    assert set(SENTINELS) <= actions


def test_frontend_declaration_is_readable() -> None:
    actions = frontend_actions(FRONTEND_TYPES.read_text(encoding="utf-8"))
    assert set(SENTINELS) <= actions


def test_the_two_declarations_are_the_same_set() -> None:
    python = python_actions(AUDIT_DOMAIN.read_text(encoding="utf-8"))
    frontend = frontend_actions(FRONTEND_TYPES.read_text(encoding="utf-8"))

    missing_on_frontend = sorted(python - frontend)
    missing_on_server = sorted(frontend - python)

    assert not missing_on_frontend, (
        "the server emits these audit actions but frontend/src/api/types.ts omits them, "
        "so the audit log renders them unlabelled and cannot filter them: "
        f"{missing_on_frontend}"
    )
    assert not missing_on_server, (
        "frontend/src/api/types.ts declares audit actions the server never emits, so "
        f"the filter offers an option that can never match: {missing_on_server}"
    )


def test_extractors_notice_a_value_missing_from_either_side() -> None:
    """The extractors must report a difference, not silently agree.

    This is the mutation the whole guard exists to catch, run in-memory: drop
    ``audit.exported`` from one side and the sets must differ.
    """
    python_source = AUDIT_DOMAIN.read_text(encoding="utf-8")
    frontend_source = FRONTEND_TYPES.read_text(encoding="utf-8")

    assert python_actions(python_source) - frontend_actions(frontend_source) == set()

    without_one = python_source.replace('AUDIT_EXPORTED = "audit.exported"\n', "")
    assert without_one != python_source, "fixture anchor not found"
    assert frontend_actions(frontend_source) - python_actions(without_one) == {"audit.exported"}

    without_ts = frontend_source.replace('  | "audit.exported"', "")
    assert without_ts != frontend_source, "fixture anchor not found"
    assert python_actions(python_source) - frontend_actions(without_ts) == {"audit.exported"}


def test_extractors_fail_loudly_when_the_declaration_moves() -> None:
    """A refactor must break the guard, not turn it into a comparison of empties."""
    assert frontend_actions('export type AuditAction =\n  | "a.b";\n') == {"a.b"}

    for source in ("export type Something = | 'a.b';", "const AuditAction = ['a.b'];"):
        try:
            frontend_actions(source)
        except AssertionError:
            continue
        raise AssertionError(f"frontend_actions accepted a source with no declaration: {source!r}")

    try:
        python_actions("class Other:\n    A = 'a.b'\n")
    except AssertionError:
        return
    raise AssertionError("python_actions accepted a module with no AuditAction class")


def test_extractors_ignore_prose_and_read_annotated_members() -> None:
    """Two ways an extractor can be wrong without failing anything.

    A comment inside the union block is not a member -- counting it would invent
    a value the server never emits and fail the comparison for the wrong reason.
    An annotated assignment (``X: str = "a.b"``) *is* a member -- skipping it
    would report a value the server emits as "never emitted".
    """
    assert frontend_actions('export type AuditAction =\n  | "a.b"; // was "z.z"\n') == {"a.b"}
    assert python_actions('class AuditAction(StrEnum):\n    A: str = "a.b"\n') == {"a.b"}
