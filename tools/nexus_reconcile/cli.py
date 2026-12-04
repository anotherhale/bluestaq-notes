"""Command-line entry point for the R41 reconciliation guard.

Three modes, matching requirement 8:

``merge``   reconcile one PR from a merge event payload (file or flags)
``audit``   reconcile a lookback window of merged PRs, or the whole ledger
``status``  print unresolved findings from the ledger without touching git

Exit codes are the enforcement contract: ``0`` only when every judged PR is
RECONCILED. ``1`` means a real discrepancy (UNRECONCILED). ``2`` means the guard
could not prove delivery (INDETERMINATE) or could not run at all -- distinct from
``1`` so a workflow can label the failure honestly rather than calling an
unknown "broken".
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Literal, overload

from .acceptance import (
    DEFAULT_ACCEPTANCES_PATH,
    AcceptanceError,
    assert_acceptable,
    load_acceptances,
)
from .gitinspect import GitError, SubprocessGit
from .ledger import DEFAULT_LEDGER_PATH, Ledger, LedgerError
from .model import EVIDENCE_CAPTURED, EVIDENCE_DERIVED, PRContext, ReconciliationResult, State
from .reconcile import reconcile
from .report import (
    render_ledger_table,
    render_markdown,
    render_text,
)

EXIT_OK = 0
EXIT_UNRECONCILED = 1
EXIT_INDETERMINATE = 2

_SHA_RE = re.compile(r"^[0-9a-f]{4,64}$")
_BRANCH_RE = re.compile(r"^(?!-)[A-Za-z0-9._/+-]{1,255}$")


class InputError(ValueError):
    """Reject input rather than pass it to git as an option.

    Branch names, commit shas and paths reach ``git`` as argv. A value beginning
    with ``-`` would be read as an option, and git's option surface includes
    things a guard should never run. Every field is shape-checked here, before
    any subprocess is spawned, so the trust boundary is the parser and not the
    caller's goodwill.
    """


@overload
def _check_sha(value: str | None, field: str, *, required: Literal[True] = True) -> str: ...


@overload
def _check_sha(value: str | None, field: str, *, required: Literal[False]) -> str | None: ...


def _check_sha(value: str | None, field: str, *, required: bool = True) -> str | None:
    if value is None or value == "":
        if required:
            raise InputError(f"{field} is required")
        return None
    if not _SHA_RE.match(value):
        raise InputError(f"{field} is not a valid commit sha: {value!r}")
    return value


def _check_branch(value: str | None, field: str, *, required: bool = True) -> str:
    if not value:
        if required:
            raise InputError(f"{field} is required")
        return ""
    if not _BRANCH_RE.match(value):
        raise InputError(f"{field} is not a valid ref name: {value!r}")
    return value


def _check_repo(value: str | None) -> str:
    if not value or "/" not in value:
        raise InputError(f"repo must be 'owner/name', got {value!r}")
    if not re.match(r"^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$", value):
        raise InputError(f"repo is not 'owner/name': {value!r}")
    return value


def context_from_payload(payload: dict[str, object]) -> PRContext:
    """Build a :class:`PRContext` from a GitHub pull_request event payload.

    Only the fields that exist in the payload are read, and every one goes
    through the same shape checks as the CLI flags: an event payload is data,
    not a trusted command line.
    """
    pr = payload.get("pull_request") or {}
    if not isinstance(pr, dict):
        raise InputError("payload has no pull_request object")
    repo_obj = payload.get("repository") or {}
    repo = ""
    if isinstance(repo_obj, dict):
        full = repo_obj.get("full_name")
        repo = str(full) if full else ""
    base = pr.get("base") if isinstance(pr.get("base"), dict) else {}
    head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
    assert isinstance(base, dict)
    assert isinstance(head, dict)

    merged = pr.get("merged")
    if merged is False:
        pass  # the caller decides whether a non-merged event is an error

    # `head.repo.full_name` differs from `repository.full_name` for a fork PR.
    # An absent head repo (the fork was deleted) is not the same as a same-repo
    # PR, so it is left empty and the guard treats the branch as unreadable
    # rather than pretending it is local.
    head_repo_obj = head.get("repo") if isinstance(head.get("repo"), dict) else {}
    assert isinstance(head_repo_obj, dict)
    head_full = head_repo_obj.get("full_name")
    source_repo = str(head_full) if head_full else ""

    # The workflow captures the branch's commit list at merge time and writes it
    # next to the event. It is optional: an older payload simply lacks it, and
    # the CLI then derives the list and labels the record *derived*.
    raw_commits = payload.get("source_commits")
    source_commits: tuple[str, ...] = ()
    if isinstance(raw_commits, list):
        source_commits = tuple(_check_sha(str(c), "source_commit") for c in raw_commits)

    return PRContext(
        repo=_check_repo(repo),
        number=int(str(pr.get("number") or payload.get("number") or 0)),
        url=str(pr.get("html_url") or ""),
        title=str(pr.get("title") or ""),
        source_branch=_check_branch(str(head.get("ref") or ""), "source_branch"),
        dest_branch=_check_branch(str(base.get("ref") or ""), "dest_branch"),
        base_sha=_check_sha(
            (str(base.get("sha")) if base.get("sha") else None), "base_sha", required=False
        ),
        head_sha=_check_sha(
            (str(head.get("sha")) if head.get("sha") else None), "head_sha", required=False
        ),
        merge_sha=_check_sha(
            (str(pr.get("merge_commit_sha")) if pr.get("merge_commit_sha") else None),
            "merge_sha",
            required=False,
        ),
        merge_method="",
        merged_at=(str(pr.get("merged_at")) if pr.get("merged_at") else None),
        source_repo=source_repo,
        source_commits=source_commits,
        source_commits_origin=(EVIDENCE_CAPTURED if source_commits else ""),
    )


def _build_context(args: argparse.Namespace) -> PRContext:
    if args.payload and Path(args.payload).is_file():
        payload = json.loads(Path(args.payload).read_text(encoding="utf-8"))
        ctx = context_from_payload(payload)
        if args.merge_method:
            ctx = PRContext(**{**ctx.__dict__, "merge_method": args.merge_method})
        return ctx

    return PRContext(
        repo=_check_repo(args.repo),
        number=int(args.pr),
        url=args.url or f"https://github.com/{args.repo}/pull/{args.pr}",
        title=args.title or "",
        # A branch may already be deleted when the caller catches up, and the
        # guard judges that as INDETERMINATE rather than as "no drift".
        source_branch=_check_branch(args.source_branch, "source_branch", required=False),
        dest_branch=_check_branch(args.dest_branch, "dest_branch"),
        base_sha=_check_sha(args.base_sha, "base_sha", required=False),
        head_sha=_check_sha(args.head_sha, "head_sha", required=False),
        merge_sha=_check_sha(args.merge_sha, "merge_sha", required=False),
        merge_method=args.merge_method or "",
        merged_at=args.merged_at or None,
        source_commits=tuple(_check_sha(s, "source_commit") for s in (args.source_commit or [])),
        source_repo=args.source_repo or "",
    )


def derive_merge_method(git: SubprocessGit, *, head_sha: str | None, merge_sha: str | None) -> str:
    """Infer how a PR landed, from the shape of its merge commit.

    GitHub does not report the merge method through the API, so it is derived
    rather than taken on trust. The distinction matters for how the rest of the
    report reads: with a squash or rebase, a source commit that is not an
    ancestor is *expected*, and saying so stops the next reader from treating
    normal history as an incident.
    """
    if not merge_sha or not head_sha:
        return "unknown"
    resolved = git.resolve(merge_sha)
    if resolved is None:
        return "unknown"
    parents = git.parent_counts(resolved)
    if parents is None:
        return "unknown"
    if parents >= 2:
        return "merge"
    return "squash" if merge_sha != head_sha else "rebase"


def _enrich(ctx: PRContext, repo_dir: str) -> PRContext:
    """Fill in evidence the caller may not have supplied, from local git only.

    ``source_commits``, ``dest_tip`` and ``merge_method`` are normally captured
    by the workflow from the API at merge time. When they are absent (a hand-run
    audit, an old PR) they are derived from the clone, which is read-only and
    safe. The merge head is *never* re-derived from the branch: re-reading it
    would overwrite the very fact the guard is checking.

    A derived commit list is *labelled* derived. It is read from the branch as it
    stands now, so it cannot support a claim about what the branch held at merge
    time; reporting it as captured would fabricate evidence. The verdict is
    unaffected -- only the honesty of the provenance record is.
    """
    git = SubprocessGit(cwd=repo_dir)
    dest_tip = git.resolve(ctx.dest_branch) or ""
    source_commits = ctx.source_commits
    origin = ctx.source_commits_origin
    if not source_commits and ctx.base_sha and ctx.head_sha:
        source_commits = git.commits_between(ctx.base_sha, ctx.head_sha)
        origin = EVIDENCE_DERIVED
    elif source_commits and not origin:
        # Supplied by an operator on the command line. It is a deliberate human
        # assertion, not an event capture, and this guard cannot tell the two
        # apart -- so it must not promote the assertion to "captured". Keeping
        # the origin unset makes the summary say "origin not recorded", which is
        # the honest description of a claim whose source the tool cannot verify.
        origin = ""
    merge_method = ctx.merge_method or derive_merge_method(
        git, head_sha=ctx.head_sha, merge_sha=ctx.merge_sha
    )
    return PRContext(
        **{
            **ctx.__dict__,
            "dest_tip": dest_tip or ctx.dest_tip,
            "source_commits": source_commits,
            "source_commits_origin": origin,
            "merge_method": merge_method,
        }
    )


def _verdict_exit(results: list[ReconciliationResult]) -> int:
    if any(r.state is State.UNRECONCILED for r in results):
        return EXIT_UNRECONCILED
    if any(r.state is State.INDETERMINATE for r in results):
        return EXIT_INDETERMINATE
    return EXIT_OK


def _write_summary(text: str) -> None:
    """Append to the GitHub Actions step summary when that file is advertised."""
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    try:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(text)
            handle.write("\n")
    except OSError:
        pass


def cmd_merge(args: argparse.Namespace) -> int:
    ctx = _enrich(_build_context(args), args.repo_dir)
    result = reconcile(SubprocessGit(cwd=args.repo_dir), ctx)
    ledger = Ledger(args.ledger)
    outcome = ledger.append(result, full=getattr(args, "full", False))

    md = render_markdown(result, action="merge-time")
    md += f"- **Ledger:** {'appended' if outcome.appended else 'unchanged'} "
    md += f"({outcome.reason})\n"
    print(render_text(result))
    print(f"  ledger: {outcome.reason}")
    if not args.dry_run:
        _write_summary(md)
    return (
        EXIT_OK
        if result.state.passes
        else (EXIT_UNRECONCILED if result.state is State.UNRECONCILED else EXIT_INDETERMINATE)
    )


def cmd_audit(args: argparse.Namespace) -> int:
    prs: list[PRContext] = []
    if args.payload and Path(args.payload).is_file():
        data = json.loads(Path(args.payload).read_text(encoding="utf-8"))
        items = data.get("pull_requests", data) if isinstance(data, dict) else data
        for item in items:
            prs.append(_enrich(context_from_payload(item), args.repo_dir))
    elif args.pr:
        ctx = _build_context(args)
        prs.append(_enrich(ctx, args.repo_dir))
    else:
        raise InputError("audit needs either --payload or a full set of PR flags")

    ledger = Ledger(args.ledger)
    results: list[ReconciliationResult] = []
    for ctx in prs:
        result = reconcile(SubprocessGit(cwd=args.repo_dir), ctx)
        results.append(result)
        print(render_text(result))
        if not args.dry_run:
            outcome = ledger.append(result, full=getattr(args, "full", False))
            print(f"  ledger: {outcome.reason}")

    if not args.dry_run:
        text = "\n\n".join(render_markdown(r, action="audit") for r in results)
        _write_summary(text)
        acceptances_path = (
            Path(args.accepted)
            if args.accepted
            else Path(args.ledger).parent / DEFAULT_ACCEPTANCES_PATH.name
        )
        exit_code, still_open, covered, total = _evaluate_ledger(
            ledger, args.repo if args.repo else None, acceptances_path
        )
        _write_summary(render_ledger_table(still_open))
        rendered = _render_acceptances(
            covered, acceptances_path, load_acceptances(acceptances_path)
        )
        if rendered:
            _write_summary(rendered)
        print(
            f"\nledger: {total} record(s) parsed and verified, "
            f"{len(still_open)} unresolved ({len(covered)} accepted)"
        )
        return exit_code
    # A dry run writes nothing, so it must not claim the ledger's verdict.
    return _verdict_exit(results)


def _evaluate_ledger(
    ledger: Ledger, repo: str | None, acceptances_path: Path
) -> tuple[int, tuple[Any, ...], tuple[Any, ...], int]:
    """Apply reviewed acceptances to the ledger and decide the gate.

    Shared by ``status`` and ``audit`` so the two cannot disagree about whether
    the repository is green. ``merge`` deliberately does not use it: a PR that
    just merged and cannot be proven delivered should fail on its own merits,
    and no acceptance can exist for a verdict that has never been recorded.
    """
    # ``load`` raises on a corrupt ledger, so ``entries`` is always the complete
    # record set. There is no "skipped" count to report because nothing is ever
    # skipped: an unreadable record fails the gate.
    entries, _ = ledger.load()
    unresolved = ledger.unresolved(repo=repo)
    acceptances = load_acceptances(acceptances_path)
    accepted_ids = {a.record_id for a in acceptances}
    still_open = tuple(e for e in unresolved if e.record_id not in accepted_ids)
    covered = tuple(e for e in unresolved if e.record_id in accepted_ids)

    # An acceptance is a reviewed judgement, so it must point at a verdict that
    # is actually open. Silently ignoring acceptances that match nothing is how
    # an exemption list rots into a permission -- the ledger is available here,
    # so the mismatch is refused instead.
    known = {e.record_id: e for e in entries}
    for acceptance in acceptances:
        entry = known.get(acceptance.record_id)
        if entry is None:
            raise AcceptanceError(
                f"{acceptances_path}: acceptance for unknown record "
                f"{acceptance.record_id} -- the ledger has no such verdict"
            )
        assert_acceptable(entry.result, acceptances)

    exit_code = EXIT_OK
    if any(e.state is State.UNRECONCILED for e in still_open):
        exit_code = EXIT_UNRECONCILED
    elif still_open:
        exit_code = EXIT_INDETERMINATE
    return exit_code, still_open, covered, len(entries)


def _render_acceptances(
    covered: tuple[Any, ...], acceptances_path: Path, acceptances: tuple[Any, ...]
) -> str:
    if not covered:
        return ""
    lines = [f"\n{len(covered)} finding(s) covered by a reviewed acceptance in {acceptances_path}:"]
    for entry in covered:
        acceptance = next(a for a in acceptances if a.record_id == entry.record_id)
        lines.append(f"  - PR #{entry.pr_number}: {acceptance.reason} ({acceptance.accepted_by})")
    return "\n".join(lines)


def cmd_status(args: argparse.Namespace) -> int:
    ledger = Ledger(args.ledger)
    # Acceptances sit beside the ledger by default: they are a commentary on
    # those specific verdicts, and a ledger used elsewhere (a test fixture, an
    # artifact directory) must not silently inherit this repository's
    # exemptions.
    acceptances_path = (
        Path(args.accepted)
        if args.accepted
        else Path(args.ledger).parent / DEFAULT_ACCEPTANCES_PATH.name
    )
    verdict_code, still_open, covered, total = _evaluate_ledger(
        ledger, args.repo if args.repo else None, acceptances_path
    )
    acceptances = load_acceptances(acceptances_path)

    print(render_ledger_table(still_open))
    rendered = _render_acceptances(covered, acceptances_path, acceptances)
    if rendered:
        print(rendered)
    print(
        f"ledger: {total} record(s) parsed and verified, "
        f"{len(still_open)} unresolved ({len(covered)} accepted)"
    )
    if not args.fail_on_unresolved:
        return EXIT_OK
    # Preserve the 1-vs-2 distinction (proven loss vs unproven delivery) so a
    # caller that only sees an exit code can still tell them apart.
    return verdict_code


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nexus-reconcile",
        description="R41 merge reconciliation guard: prove PR work reached its destination branch.",
    )
    parser.add_argument(
        "--ledger",
        default=str(DEFAULT_LEDGER_PATH),
        help=f"path to the JSONL ledger (default: {DEFAULT_LEDGER_PATH})",
    )
    parser.add_argument(
        "--repo-dir",
        default=".",
        help="git working tree to read evidence from (default: .)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_pr_flags(p: argparse.ArgumentParser) -> None:
        p.add_argument("--payload", help="path to a pull_request JSON payload")
        p.add_argument("--repo", help="owner/name")
        p.add_argument("--pr", type=int, help="PR number")
        p.add_argument("--url", help="PR URL")
        p.add_argument("--title", help="PR title")
        p.add_argument("--source-branch")
        p.add_argument(
            "--source-repo",
            help="owner/name the source branch lives in; omit for a same-repo PR",
        )
        p.add_argument("--dest-branch", default="main")
        p.add_argument("--base-sha")
        p.add_argument("--head-sha")
        p.add_argument("--merge-sha")
        p.add_argument("--merge-method", default="")
        p.add_argument("--merged-at")
        p.add_argument("--source-commit", action="append", help="repeatable merge-time commit")
        p.add_argument("--dry-run", action="store_true", help="do not write the ledger")
        p.add_argument(
            "--full",
            action="store_true",
            help="record per-path evidence for delivered paths too (verbose; the "
            "compact record can be expanded on demand because delivery is a pure "
            "function of the recorded shas)",
        )
        p.add_argument(
            "--accepted",
            default=None,
            help=(
                "reviewed acceptances for unprovable findings "
                f"(default: {DEFAULT_ACCEPTANCES_PATH.name} beside the ledger)"
            ),
        )

    merge_p = sub.add_parser("merge", help="reconcile one merged PR")
    add_pr_flags(merge_p)
    merge_p.set_defaults(func=cmd_merge)

    audit_p = sub.add_parser("audit", help="reconcile a set of PRs")
    add_pr_flags(audit_p)
    audit_p.set_defaults(func=cmd_audit)

    status_p = sub.add_parser("status", help="report unresolved findings from the ledger")
    status_p.add_argument("--repo", help="filter by owner/name")
    status_p.add_argument(
        "--accepted",
        default=None,
        help=(
            "reviewed acceptances for unprovable findings "
            f"(default: {DEFAULT_ACCEPTANCES_PATH.name} beside the ledger)"
        ),
    )
    status_p.add_argument(
        "--fail-on-unresolved",
        action="store_true",
        help="exit non-zero when any finding is open",
    )
    status_p.set_defaults(func=cmd_status)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except InputError as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return EXIT_INDETERMINATE
    except GitError as exc:
        print(f"git error: {exc}", file=sys.stderr)
        return EXIT_INDETERMINATE
    except AcceptanceError as exc:
        # A malformed or over-broad acceptance is a broken control, not a
        # passing one. Fail the gate rather than run with a weakened exemption.
        print(f"acceptance error: {exc}", file=sys.stderr)
        return EXIT_INDETERMINATE
    except LedgerError as exc:
        # A corrupt ledger is evidence we cannot read, which is the definition
        # of INDETERMINATE: not proven delivered. Exit 2, never 0.
        print(f"ledger error: {exc}", file=sys.stderr)
        return EXIT_INDETERMINATE


if __name__ == "__main__":
    raise SystemExit(main())
