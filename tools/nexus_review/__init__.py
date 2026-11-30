"""Review verdicts that are structurally bound to one commit.

Issue #11 AC5 requires that a review be bound to the exact reviewed SHA and
become stale after *any* head change. The THEMIS skill states that rule well, and
states it in prose. Prose is what failed here before: this repository carried a
document that said both "PRs target main" and "never merge into main" for months,
because nothing evaluated it. A rule a human must remember to apply is a rule
that is applied inconsistently.

So the rule lives here as a function of two values, and ``evaluate`` answers it:

    evaluate(review, current_head=<live head>)

The only way to obtain ``APPROVED`` is for the reviewed sha and the current head
to be equal. There is deliberately no override, no "same tree" exemption and no
ancestry check that would treat a later commit as "the same review" -- an earlier
commit being an ancestor of the head is exactly the case a stale approval tries
to smuggle through.

This module holds no git or network code: it is a pure decision over strings, so
the cases are cheap to test and cannot pass by accident. Resolving the live head
is the caller's job (``git ls-remote``, never ``rev-parse`` on a possibly stale
ref -- this clone's fetch refspec maps only ``refs/heads/main``, so
``origin/<branch>`` can be a frozen snapshot).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any

from nexus_ci import CiState


class Verdict(StrEnum):
    """The three outcomes THEMIS may return."""

    APPROVE = "APPROVE"
    APPROVE_WITH_NOTES = "APPROVE_WITH_NOTES"
    REJECT = "REJECT"


#: Verdicts that permit integration. ``REJECT`` is absent on purpose; adding it
#: here would be the single edit that turns the whole mechanism into a no-op.
ACCEPTABLE = frozenset({Verdict.APPROVE, Verdict.APPROVE_WITH_NOTES})

SEVERITIES = frozenset({"CRITICAL", "HIGH", "MEDIUM", "LOW"})

#: Findings at these severities block integration even under an accepting verdict.
#: A reviewer may write APPROVE_WITH_NOTES and still record a HIGH finding; the
#: contract in the THEMIS skill forbids merging while a HIGH is unresolved, so the
#: mechanism must refuse it rather than trusting the verdict word alone.
BLOCKING_SEVERITIES = frozenset({"CRITICAL", "HIGH"})


class Decision(StrEnum):
    """What the mechanism concluded about a verdict at a given head."""

    #: Verdict is acceptable and the reviewed SHA is the current head.
    APPROVED = "APPROVED"
    #: The head moved. The verdict is void, whatever it said.
    STALE = "STALE"
    #: No acceptable verdict exists for this head (never reviewed, or REJECT).
    BLOCKED = "BLOCKED"
    #: The review is acceptable but the build at this head is not green, or was
    #: never observed. Distinct from BLOCKED because the remedy differs: BLOCKED
    #: needs a review, this needs a green build. Collapsing them would send a
    #: coordinator to look for a review that already exists and is fine.
    CI_NOT_GREEN = "CI_NOT_GREEN"


class ReviewError(ValueError):
    """A verdict record is malformed; it must not be interpreted leniently."""


@dataclass(frozen=True)
class Finding:
    severity: str
    title: str
    location: str = ""
    evidence: str = ""
    impact: str = ""
    recommendation: str = ""

    def __post_init__(self) -> None:
        if self.severity not in SEVERITIES:
            raise ReviewError(
                f"unknown severity {self.severity!r}; expected one of {sorted(SEVERITIES)}"
            )
        if not self.title.strip():
            raise ReviewError("a finding needs a title")

    @property
    def blocking(self) -> bool:
        return self.severity in BLOCKING_SEVERITIES


@dataclass(frozen=True)
class Check:
    """One validation command, its outcome, and whether it was actually run.

    AC7 requires validation evidence to be truthful and *required*. A free-text
    field satisfies neither: a reviewer can type a command they never ran, and
    nothing can tell the difference. Splitting it into a command, an exit status
    and an explicit ``ran`` flag does not make a liar honest -- a reviewer can
    still claim an exit code -- but it does make the claim *checkable*: the shape
    rejects "passed" with no command, and ``evaluate`` can refuse a merge whose
    evidence is missing rather than trusting a sentence.

    ``ran`` is separate from ``exit_code`` on purpose. The dangerous case is not
    a failing check (which blocks anyway) but a check reported as passing that was
    never executed -- so the one thing a caller must state, and cannot imply, is
    whether it ran.
    """

    command: str
    exit_code: int = 0
    ran: bool = True

    def __post_init__(self) -> None:
        if not self.command.strip():
            raise ReviewError("a validation check needs the command that was run")
        if not self.ran and self.exit_code == 0:
            raise ReviewError(
                f"check {self.command!r} is recorded as not run but with exit_code 0; "
                "an unrun check has no outcome, and recording it as passing is exactly "
                "the untruthful evidence this field exists to prevent"
            )

    @property
    def passed(self) -> bool:
        return self.ran and self.exit_code == 0

    def to_dict(self) -> dict[str, Any]:
        return {"command": self.command, "exit_code": self.exit_code, "ran": self.ran}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Check:
        return cls(
            command=str(raw["command"]),
            exit_code=int(raw.get("exit_code", 0)),
            ran=bool(raw.get("ran", True)),
        )


@dataclass(frozen=True)
class Requirement:
    """One acceptance criterion and whether the reviewer found it satisfied.

    Recorded rather than assumed so that "the requirements were addressed" is a
    list of things that were checked, not a sentence that asserts they were.
    """

    text: str
    satisfied: bool = False

    def __post_init__(self) -> None:
        if not self.text.strip():
            raise ReviewError("a requirement needs its text")

    def to_dict(self) -> dict[str, Any]:
        return {"text": self.text, "satisfied": self.satisfied}

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Requirement:
        return cls(text=str(raw["text"]), satisfied=bool(raw.get("satisfied", False)))


@dataclass(frozen=True)
class Review:
    """One reviewer's verdict on one commit, and nothing else.

    ``sha`` is the whole point: this object describes a commit, not a PR. Two
    reviews of the same PR at different heads are two unrelated facts.
    """

    sha: str
    verdict: Verdict
    reviewer: str
    pr: int | None = None
    requirements: tuple[Requirement, ...] = field(default_factory=tuple)
    validation: tuple[Check, ...] = field(default_factory=tuple)
    findings: tuple[Finding, ...] = field(default_factory=tuple)
    notes: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        if not _is_full_sha(self.sha):
            raise ReviewError(
                f"reviewed sha {self.sha!r} must be a full 40-character commit id; an "
                "abbreviated sha cannot be compared for equality and would make staleness "
                "detection depend on prefix collisions"
            )
        if not self.reviewer.strip():
            raise ReviewError("a review must name its reviewer")
        if self.verdict is Verdict.REJECT and not self.findings:
            raise ReviewError(
                "a REJECT must carry at least one finding; a rejection with no stated reason "
                "cannot be triaged or re-reviewed"
            )

    @property
    def blocking_findings(self) -> tuple[Finding, ...]:
        return tuple(f for f in self.findings if f.blocking)

    @property
    def failed_checks(self) -> tuple[Check, ...]:
        return tuple(c for c in self.validation if not c.passed)

    @property
    def unmet_requirements(self) -> tuple[Requirement, ...]:
        return tuple(r for r in self.requirements if not r.satisfied)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sha": self.sha,
            "verdict": self.verdict.value,
            "reviewer": self.reviewer,
            "pr": self.pr,
            "requirements": [r.to_dict() for r in self.requirements],
            "validation": [c.to_dict() for c in self.validation],
            "findings": [
                {
                    "severity": f.severity,
                    "title": f.title,
                    "location": f.location,
                    "evidence": f.evidence,
                    "impact": f.impact,
                    "recommendation": f.recommendation,
                }
                for f in self.findings
            ],
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Review:
        try:
            findings = tuple(
                Finding(
                    severity=str(item["severity"]),
                    title=str(item["title"]),
                    location=str(item.get("location", "")),
                    evidence=str(item.get("evidence", "")),
                    impact=str(item.get("impact", "")),
                    recommendation=str(item.get("recommendation", "")),
                )
                for item in raw.get("findings", [])
            )
            verdict = Verdict(str(raw["verdict"]))
            sha = str(raw["sha"])
            reviewer = str(raw["reviewer"])
        except KeyError as exc:
            raise ReviewError(f"review record is missing required field {exc}") from exc
        except ValueError as exc:
            raise ReviewError(f"review record is malformed: {exc}") from exc
        pr = raw.get("pr")
        return cls(
            sha=sha,
            verdict=verdict,
            reviewer=reviewer,
            pr=int(pr) if isinstance(pr, int) else None,
            requirements=_requirements_from(raw.get("requirements", [])),
            validation=_checks_from(raw.get("validation", [])),
            findings=findings,
            notes=tuple(str(n) for n in raw.get("notes", [])),
        )


def _requirements_from(raw: object) -> tuple[Requirement, ...]:
    """Read requirements from the current list form or the legacy string form.

    The ledger on disk predates this shape. A record written before it is a plain
    string; refusing to load it would make the audit trail unreadable, and reading
    it as *no* requirements would silently turn an old approval into one that
    satisfies AC7. So a legacy string becomes a single requirement marked
    unsatisfied: the merge is then refused until someone re-records it properly,
    which is the safe direction for a format change.
    """
    if isinstance(raw, str):
        return (Requirement(text=raw, satisfied=False),) if raw.strip() else ()
    if not isinstance(raw, list):
        raise ReviewError("requirements must be a list of {text, satisfied} records")
    return tuple(Requirement.from_dict(item) for item in raw)


def _checks_from(raw: object) -> tuple[Check, ...]:
    """Read validation checks from the current list form or the legacy string form.

    Same reasoning as ``_requirements_from``: a legacy string becomes a check that
    is explicitly recorded as *not run*, so it cannot authorise a merge. The
    alternative -- treating a typed sentence as a passing check -- is the exact
    defect AC7 exists to close.
    """
    if isinstance(raw, str):
        return (Check(command=raw, exit_code=1, ran=False),) if raw.strip() else ()
    if not isinstance(raw, list):
        raise ReviewError("validation must be a list of {command, exit_code, ran} records")
    return tuple(Check.from_dict(item) for item in raw)


def _is_full_sha(value: str) -> bool:
    return len(value) == 40 and all(c in "0123456789abcdef" for c in value.lower())


def evaluate(
    review: Review | None,
    current_head: str,
    *,
    ci: CiState = CiState.UNKNOWN,
    ci_head: str | None = None,
) -> tuple[Decision, str]:
    """Decide whether ``review`` authorises integration at ``current_head``.

    Returns the decision and a one-line reason. The reason is returned rather
    than logged so a caller cannot proceed on the decision while discarding why
    -- the failure this guards against is a green light nobody can explain.

    ``ci`` is the *observed* CI state at ``current_head``. It defaults to
    ``UNKNOWN``, and ``UNKNOWN`` blocks, so a caller that does not observe CI
    cannot integrate by omission. That default is the whole point: at ``4a655f2``
    every check below passed while the backend job was red, because none of them
    looks at CI. The review was honest and the gate was blind.
    """
    if review is None:
        return Decision.BLOCKED, "no review has been recorded for this PR"
    if review.verdict not in ACCEPTABLE:
        return (
            Decision.BLOCKED,
            f"the recorded verdict is {review.verdict.value}, which does not permit integration",
        )
    if review.sha != current_head:
        # Deliberately *not* an ancestry check. A commit that contains the
        # reviewed one is still a different tree, and the contract says any
        # change requires a fresh review.
        return (
            Decision.STALE,
            f"reviewed {review.sha[:12]}, but the head is now {current_head[:12]}; "
            "the verdict is void and the new commit must be reviewed",
        )
    if review.blocking_findings:
        titles = ", ".join(f"{f.severity}: {f.title}" for f in review.blocking_findings)
        return (
            Decision.BLOCKED,
            f"verdict is {review.verdict.value} but unresolved blocking findings remain ({titles})",
        )
    # AC7: validation evidence is required, not decorative. The verdict says what
    # the reviewer concluded; the checks say what was actually run. A merge that
    # rests on a verdict alone rests on a sentence.
    if not review.validation:
        return (
            Decision.BLOCKED,
            "no validation evidence is recorded; a verdict with no checks behind it "
            "cannot authorise integration",
        )
    failed = review.failed_checks
    if failed:
        details = ", ".join(
            f"{c.command} (exit {c.exit_code})" if c.ran else f"{c.command} (not run)"
            for c in failed
        )
        return (
            Decision.BLOCKED,
            f"verdict is {review.verdict.value} but validation did not pass: {details}",
        )
    unmet = review.unmet_requirements
    if unmet:
        texts = "; ".join(r.text for r in unmet)
        return (
            Decision.BLOCKED,
            f"verdict is {review.verdict.value} but acceptance criteria are recorded as "
            f"unmet: {texts}",
        )
    # Checked last, so a PR that is also unreviewed or has failing local checks is
    # reported as that rather than as a CI problem. This is the one axis the checks
    # above cannot see: they describe what a reviewer ran, not what the branch did.
    if not ci.is_green:
        return (
            Decision.CI_NOT_GREEN,
            f"verdict is {review.verdict.value} at {review.sha[:12]}, but CI there is "
            f"{ci.value}; an acceptable review does not outvote a build that did not pass",
        )
    if ci_head is not None and ci_head != current_head:
        # Green, but green *somewhere else*. The rollup was read at one commit and
        # the head resolved at another; a push between the two calls would otherwise
        # let a passing build of the old commit authorise the new one. The build we
        # must trust is the one at the head we are about to merge.
        return (
            Decision.CI_NOT_GREEN,
            f"CI is {ci.value} at {ci_head[:12]}, but the head is {current_head[:12]}; "
            "the passing build describes a different commit, so it is not evidence here",
        )
    return Decision.APPROVED, f"reviewed and approved at {review.sha[:12]}"


class ReviewLedger:
    """The recorded reviews, oldest-first, in one JSON file.

    Kept deliberately dumb: append and read. It is not a source of truth about
    GitHub -- it is the record of what a reviewer said, which is the one thing
    GitHub does not store in a machine-checkable form.

    **Single-writer assumption.** ``append`` reads the whole array and rewrites
    it, so two processes that both read before either writes will each write a
    one-element array and the second erases the first. That is acceptable here
    because the ledger is written by one agent at a time under the coordination
    lease (see ADR-013), not by concurrent servers. The write goes through a
    temp file and ``os.replace`` regardless, so a crash mid-write truncates
    nothing: a reader sees either the old ledger or the new one, never half of
    one.
    """

    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> list[Review]:
        if not self._path.exists():
            return []
        raw = json.loads(self._path.read_text())
        if not isinstance(raw, list):
            raise ReviewError(f"{self._path} must contain a JSON array of reviews")
        return [Review.from_dict(item) for item in raw]

    def append(self, review: Review) -> None:
        reviews = self.load()
        reviews.append(review)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps([r.to_dict() for r in reviews], indent=2, sort_keys=True) + "\n"
        # Write-then-rename: a crash leaves the previous ledger intact rather
        # than a truncated one, which matters because a lost REJECT would let a
        # surviving APPROVE become the latest record.
        tmp = self._path.with_name(f".{self._path.name}.tmp")
        tmp.write_text(payload)
        tmp.replace(self._path)

    def latest_for(self, pr: int) -> Review | None:
        """The most recently recorded review for ``pr``.

        Newest wins even when it is a REJECT: a later rejection must supersede an
        earlier approval, which is the whole point of recording them in order.
        """
        matches = [r for r in self.load() if r.pr == pr]
        return matches[-1] if matches else None

    def history_for(self, pr: int) -> list[Review]:
        """Every recorded review for ``pr``, oldest first."""
        return [r for r in self.load() if r.pr == pr]


#: How many remediation/re-review cycles a PR gets before the loop must stop.
#: Issue #11 sets this at 3; it is a constant rather than a parameter so a
#: caller cannot quietly raise it mid-run to keep going.
MAX_REMEDIATION_CYCLES = 3


@dataclass(frozen=True)
class RemediationState:
    """How far a PR has gone around the review/remediate loop.

    Derived from the ledger rather than stored, so it cannot drift out of step
    with the reviews it counts. A counter kept beside the reviews is a second
    source of truth, and the one that is wrong is always the counter.
    """

    pr: int
    cycles: int
    exhausted: bool

    @property
    def remaining(self) -> int:
        return max(0, MAX_REMEDIATION_CYCLES - self.cycles)


def remediation_state(history: list[Review], pr: int) -> RemediationState:
    """Count remediation cycles for ``pr`` from its ordered review history.

    A cycle is a *rejection followed by a re-review*: the reviewer said no, NEXUS
    changed something, the reviewer looked again. That is the thing the limit is
    meant to bound, so it is what gets counted. Counting rejections alone would
    overstate progress by one, because the final rejection is the outcome, not a
    completed remediation; counting reviews alone would count the first review,
    which remediated nothing.

    A rejection with no subsequent review is not a completed cycle -- it is a
    PR waiting on NEXUS. That distinction matters because the limit exists to
    stop thrashing, and a PR that has not been re-reviewed yet is not thrashing.
    """
    reviews = [r for r in history if r.pr == pr]
    cycles = 0
    rejected_at: int | None = None
    for index, review in enumerate(reviews):
        if review.verdict is Verdict.REJECT and rejected_at is None:
            rejected_at = index
        elif rejected_at is not None and index > rejected_at:
            cycles += 1
            rejected_at = index if review.verdict is Verdict.REJECT else None
    return RemediationState(
        pr=pr,
        cycles=cycles,
        exhausted=cycles >= MAX_REMEDIATION_CYCLES,
    )
