"""Mutation harness for the R41 guard: prove each test is load-bearing.

A green test suite is not evidence that a guard works; it is evidence that the
suite agrees with the code. This harness breaks one guard at a time and checks
that the suite goes red. A mutation that leaves the suite green means the guard
is unproven -- either untested, or tested by an assertion that would pass
anyway.

Run: ``python tools/nexus_reconcile/mutation_check.py``
Exit code 0 only when every mutation was killed by a failing test.
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = sys.executable


@dataclass(frozen=True)
class Mutation:
    """One deliberate defect, and the behaviour it should break."""

    name: str
    path: str
    find: str
    replace: str
    breaks: str


MUTATIONS: tuple[Mutation, ...] = (
    Mutation(
        name="M1 missing-path detection disabled",
        path="tools/nexus_reconcile/reconcile.py",
        find="missing = [v for v in verifications if v.outcome is Outcome.MISSING]",
        replace="missing = []",
        breaks="a squashed-away change would pass as delivered",
    ),
    Mutation(
        name="M2 pre-PR-blob comparison disabled",
        path="tools/nexus_reconcile/reconcile.py",
        find="if change.base_blob is not None and dest_blob == change.base_blob:",
        replace="if False:",
        breaks="an untouched path would be judged AMBIGUOUS instead of MISSING",
    ),
    Mutation(
        name="M3 post-merge drift ignored",
        path="tools/nexus_reconcile/reconcile.py",
        find="elif undelivered_post:",
        replace="elif False:",
        breaks="the PR #5 incident (commits pushed after merge) would pass",
    ),
    Mutation(
        name="M4 INDETERMINATE treated as success",
        path="tools/nexus_reconcile/model.py",
        find="return self is State.RECONCILED",
        replace="return self is not State.UNRECONCILED",
        breaks="uncertainty silently becoming a pass",
    ),
    Mutation(
        name="M5 missing-metadata guard removed",
        path="tools/nexus_reconcile/reconcile.py",
        find="if context.missing_metadata:",
        replace="if False:",
        breaks="an absent sha resolving to a verdict instead of INDETERMINATE",
    ),
    Mutation(
        name="M6 ledger idempotency disabled",
        path="tools/nexus_reconcile/ledger.py",
        find="if same_pr and same_pr[-1].record_id == record_id:",
        replace="if False:",
        breaks="a retried workflow duplicating ledger records",
    ),
    Mutation(
        name="M7 deleted-branch caution removed",
        path="tools/nexus_reconcile/reconcile.py",
        find="elif branch_unreadable:",
        replace="elif False:",
        breaks="a deleted source branch being read as proof of no drift",
    ),
    Mutation(
        name="M8 destination blob equality inverted",
        path="tools/nexus_reconcile/reconcile.py",
        find="if dest_blob is not None and dest_blob == intended:",
        replace="if dest_blob is not None:",
        breaks="delivery being proven by presence rather than by content",
    ),
    Mutation(
        name="M9 delivery judged against the current tip",
        path="tools/nexus_reconcile/reconcile.py",
        find="delivered_blobs = git.blobs_at(merge_rev, tuple(c.path for c in intended))",
        replace=(
            "delivered_blobs = git.blobs_at(dest_tip or merge_rev, tuple(c.path for c in intended))"
        ),
        breaks="every later-edited file becoming a false 'cannot prove delivery'",
    ),
    Mutation(
        name="M10 local branch shadows the remote reading",
        path="tools/nexus_reconcile/reconcile.py",
        find='for candidate in (f"origin/{branch}", f"refs/remotes/origin/{branch}", branch):',
        replace="for candidate in (branch,):",
        breaks="a stale local ref fabricating post-merge drift (the PR #4 false alarm)",
    ),
    Mutation(
        name="M11 docs churn counts as stranded product work",
        path="tools/nexus_reconcile/reconcile.py",
        find="    return path.startswith(PRODUCT_PREFIXES) or path in PRODUCT_FILES",
        replace="    return True",
        breaks="the gate going permanently red on routine NEXUS docs commits",
    ),
    Mutation(
        name="M12 rewritten branch treated as ancestry",
        path="tools/nexus_reconcile/reconcile.py",
        find="    rewritten = not git.is_ancestor(recorded, current)",
        replace="    rewritten = False",
        breaks="a rebase turning the destination's own commits into phantom drift",
    ),
    Mutation(
        name="M13 superseded commits counted as losses",
        path="tools/nexus_reconcile/reconcile.py",
        find=(
            "        represented = all(delivered.get(p, True) for p in product)"
            " if product else True"
        ),
        replace="        represented = False if product else True",
        breaks="reporting every intermediate commit as a loss",
    ),
    Mutation(
        name="M14 ledger accepts wrong-shaped records",
        path="tools/nexus_reconcile/ledger.py",
        find=(
            '        for required in ("record_id", "pr_number", "state"):\n'
            "            if required not in data:\n"
            '                raise ValueError(f"ledger record is missing {required!r}")'
        ),
        replace="        pass",
        breaks="a corrupt line becoming a phantom open finding",
    ),
    Mutation(
        name="M15 a proven loss can be accepted away",
        path="tools/nexus_reconcile/acceptance.py",
        find="    if result.state is State.UNRECONCILED:",
        replace="    if False:",
        breaks="a missing path being silenced by an exemption file",
    ),
    Mutation(
        name="M16 acceptance with no provenance loads",
        path="tools/nexus_reconcile/acceptance.py",
        find="            if not value:",
        replace="            if False:",
        breaks="an unattributed mute looking like a reviewed exemption",
    ),
    Mutation(
        name="M17 corrupt acceptance register reads as empty",
        path="tools/nexus_reconcile/acceptance.py",
        find=(
            "    except json.JSONDecodeError as exc:\n"
            '        raise AcceptanceError(f"{path}: not valid JSON ({exc})") from exc'
        ),
        replace="    except json.JSONDecodeError:\n        return ()",
        breaks="a broken exemption register silently weakening the gate",
    ),
    Mutation(
        name="M18 an optional source branch rejected at the CLI",
        path="tools/nexus_reconcile/cli.py",
        find=('source_branch=_check_branch(args.source_branch, "source_branch", required=False)'),
        replace='source_branch=_check_branch(args.source_branch, "source_branch")',
        breaks="the documented workflow_dispatch path exiting 2 on every invocation",
    ),
    Mutation(
        name="M19 an unproven finding exits as a proven loss",
        path="tools/nexus_reconcile/cli.py",
        find="    return verdict_code",
        replace="    return EXIT_UNRECONCILED if still_open else EXIT_OK",
        breaks="a caller unable to tell 'missing' from 'cannot prove'",
    ),
)


def _run_suite() -> tuple[bool, str]:
    result = subprocess.run(
        [PY, "-m", "pytest", "tests/reconciliation", "-q", "--no-header", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    last = [line for line in result.stdout.strip().splitlines() if line.strip()]
    return result.returncode == 0, (last[-1] if last else "no output")


def main() -> int:
    survivors: list[str] = []
    print("R41 mutation check\n")
    for mutation in MUTATIONS:
        target = ROOT / mutation.path
        original = target.read_text(encoding="utf-8")
        if mutation.find not in original:
            print(f"  {mutation.name}: PATTERN NOT FOUND (mutation is stale)")
            survivors.append(mutation.name)
            continue
        try:
            target.write_text(
                original.replace(mutation.find, mutation.replace, 1), encoding="utf-8"
            )
            green, summary = _run_suite()
        finally:
            target.write_text(original, encoding="utf-8")

        if green:
            print(f"  {mutation.name}: SURVIVED -- {mutation.breaks}")
            survivors.append(mutation.name)
        else:
            print(f"  {mutation.name}: killed ({summary})")

    # The suite must be green again once every original is restored.
    green, summary = _run_suite()
    print(f"\nrestored tree: {'green' if green else 'RED'} ({summary})")
    if not green:
        print("the unmutated suite does not pass; fix that before trusting any mutation")
        return 1
    if survivors:
        print(f"\n{len(survivors)} mutation(s) survived: {', '.join(survivors)}")
        return 1
    print(f"\nall {len(MUTATIONS)} mutations killed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
