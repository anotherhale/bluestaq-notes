"""Manual mutation battery for the organization audit trail (NEX-124).

No mutation-testing tool is installed, so this applies one targeted source edit at
a time, runs the audit tests, and reports whether the tests *killed* the mutant
(failed) or *survived* it (stayed green). A surviving mutant means a test that
should have caught the defect does not — the test suite is weaker than it looks.

Run from the repository root:  .venv/bin/python tools/mutation_battery_audit.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
USE_CASES = ROOT / "src/notes_service/application/use_cases/organization.py"
ADAPTER = ROOT / "src/notes_service/infrastructure/db/organization_audit.py"
DOMAIN = ROOT / "src/notes_service/domain/organization/audit.py"
SCHEMAS = ROOT / "src/notes_service/presentation/schemas.py"

TESTS = [
    "tests/application/test_organization_audit.py",
    "tests/api/test_organization_audit_api.py",
]

# (label, file, old, new) — each old must appear exactly once.
MUTANTS: list[tuple[str, Path, str, str]] = [
    (
        "emit nothing on create",
        USE_CASES,
        "        uow.organization_audit.add(",
        "        if False:  # MUTANT\n            uow.organization_audit.add(",
    ),
    (
        "wrong actor recorded",
        USE_CASES,
        "                actor_user_id=principal.user_id,\n                action=action,",
        (
            "                actor_user_id=UserId(str(organization_id)),\n"
            "                action=action,"
        ),
    ),
    (
        "correlation id dropped",
        USE_CASES,
        "                correlation_id=correlation_id,\n                metadata=metadata,",
        "                correlation_id=None,\n                metadata=metadata,",
    ),
    (
        "role change metadata from/to swapped",
        USE_CASES,
        '"from_role": previous_role.value,',
        '"from_role": role.value,',
    ),
    (
        "reactivate emits outside the branch",
        USE_CASES,
        "            if not target.grants_access:\n                target.reactivate()",
        "            if True:\n                target.reactivate()",
    ),
    (
        "adapter orders oldest first",
        ADAPTER,
        ".order_by(OrganizationAuditRow.occurred_at.desc(), OrganizationAuditRow.id.desc())",
        ".order_by(OrganizationAuditRow.occurred_at.asc(), OrganizationAuditRow.id.asc())",
    ),
    (
        "count ignores the filter (returns page len)",
        ADAPTER,
        "        return int(self._session.scalar(stmt) or 0)",
        "        return len(self._session.scalars(stmt).all())",
    ),
    (
        "until bound made inclusive",
        ADAPTER,
        "clauses.append(OrganizationAuditRow.occurred_at < query.until)",
        "clauses.append(OrganizationAuditRow.occurred_at <= query.until)",
    ),
    (
        "filter by action ignored",
        ADAPTER,
        "clauses.append(OrganizationAuditRow.action == query.action.value)",
        "pass",
    ),
    (
        "org scoping dropped from filters",
        ADAPTER,
        "        OrganizationAuditRow.organization_id == _as_uuid(organization_id)",
        "        OrganizationAuditRow.organization_id.isnot(None)",
    ),
    (
        "domain accepts empty resource_type",
        DOMAIN,
        "        if not resource_type.strip():\n            raise ValidationError(",
        "        if False:\n            raise ValidationError(",
    ),
    (
        "schema drops correlation_id",
        SCHEMAS,
        "            correlation_id=event.correlation_id,",
        "            correlation_id=None,",
    ),
    (
        "audit read drops the capability check",
        USE_CASES,
        (
            "            self._require_permission(\n"
            "                organization=organization,\n"
            "                membership=membership,\n"
            "                permission=OrgPermission.VIEW_AUDIT,\n"
            "            )"
        ),
        "            pass  # MUTANT: capability check removed",
    ),
    (
        "since bound made exclusive",
        ADAPTER,
        "clauses.append(OrganizationAuditRow.occurred_at >= query.since)",
        "clauses.append(OrganizationAuditRow.occurred_at > query.since)",
    ),
    (
        "offset ignored (page 2 repeats page 1)",
        ADAPTER,
        "            .limit(limit)\n            .offset(offset)",
        "            .limit(limit)",
    ),
    (
        "event written on its own session (breaks atomicity)",
        ADAPTER,
        (
            "                metadata_json=json.dumps(event.metadata, sort_keys=True),\n"
            "            )\n"
            "        )\n"
        ),
        (
            "                metadata_json=json.dumps(event.metadata, sort_keys=True),\n"
            "            )\n"
            "        )\n"
            "        from sqlalchemy.orm import Session as _S\n"
            "        _own = _S(self._session.get_bind())\n"
            "        _own.add(OrganizationAuditRow(id=event.id, "
            "organization_id=_as_uuid(event.organization_id), "
            "actor_user_id=_as_uuid(event.actor_user_id), action=event.action.value, "
            "resource_type=event.resource_type, resource_id=event.resource_id, "
            "result=event.result.value, occurred_at=event.occurred_at, "
            "correlation_id=event.correlation_id, "
            "metadata_json=json.dumps(event.metadata, sort_keys=True)))\n"
            "        _own.commit()\n"
            "        _own.close()\n"
        ),
    ),
]


def run_tests() -> bool:
    """True if the tests pass (mutant survived)."""
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", *TESTS, "-x", "-q", "--no-header", "-p", "no:randomly"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env={**__import__("os").environ, "PYTHONPATH": f"{ROOT / 'src'}:{ROOT / 'tools'}"},
    )
    return proc.returncode == 0


def main() -> int:
    if not run_tests():
        print("BASELINE IS RED — fix the tests before mutating.")
        return 1
    print("baseline green\n")

    survived: list[str] = []
    for label, path, old, new in MUTANTS:
        source = path.read_text()
        count = source.count(old)
        if count != 1:
            print(f"SKIP  {label}: pattern occurs {count}x (need exactly 1)")
            survived.append(label + " [PATTERN]")
            continue
        path.write_text(source.replace(old, new))
        try:
            green = run_tests()
        finally:
            path.write_text(source)
        status = "SURVIVED" if green else "killed  "
        print(f"{status}  {label}")
        if green:
            survived.append(label)

    print()
    if survived:
        print(f"{len(survived)} SURVIVING MUTANT(S):")
        for label in survived:
            print(f"  - {label}")
        return 1
    print(f"All {len(MUTANTS)} mutants killed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
