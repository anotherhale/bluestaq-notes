"""Reading measurements out of prose, so a contradiction can be shown not hidden.

Two notes can both be "about" write latency while disagreeing, and a summary that
averages them or picks the more recent one silently invents a number nobody
wrote. The honest behaviour is to *show* the readings and their sources. That
needs a deterministic reading, which is what this module does: no inference, no
units guessing, just percentile-plus-milliseconds pairs with the direction and
environment the sentence itself states.

Two disagreement shapes are distinguished because they mean different things:

* :attr:`ConflictKind.DIVERGENT` — the same measurement (percentile, direction,
  environment) has materially different values in different notes. The reader has
  to choose; the answer must not.
* :attr:`ConflictKind.MISATTRIBUTED` — one *value* is attributed to two different
  directions. That is not a disagreement about the number, it is a disagreement
  about what the number measures, and quoting it as "the write p95" may be wrong.

The tolerance is deliberately loose. Two load tests a few percent apart are the
same result; flagging them would teach a reader to ignore the warning, which is
how a real contradiction gets missed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

#: How far from a percentile token a millisecond value may appear and still be
#: read as its value. One sentence's worth of words.
_VALUE_WINDOW = 100

#: How far around the pair a direction or environment word is looked for.
_CONTEXT_WINDOW = 60

#: A relative spread below this is noise, not a contradiction.
DIVERGENCE_TOLERANCE = 0.15

_PERCENTILE = re.compile(r"(?<![a-z0-9])(p\d{2,3})(?![a-z0-9])")
_MILLISECONDS = re.compile(r"(?<![0-9.])(\d+(?:\.\d+)?)\s*ms(?![a-z])")

_DIRECTIONS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("write", re.compile(r"(?<![a-z])writes?(?![a-z])")),
    ("read", re.compile(r"(?<![a-z])reads?(?![a-z])")),
    ("list", re.compile(r"(?<![a-z])list(?:ing)?(?![a-z])")),
)

_ENVIRONMENTS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("production", re.compile(r"(?<![a-z])(?:production|prod|live)(?![a-z])")),
    ("staging", re.compile(r"(?<![a-z])staging(?![a-z])")),
)


class ConflictKind(StrEnum):
    """The two ways measurements can disagree."""

    DIVERGENT = "divergent"
    MISATTRIBUTED = "misattributed"


@dataclass(frozen=True, slots=True)
class Measurement:
    """One percentile/millisecond reading and the sentence it came from."""

    percentile: str
    value_ms: float
    direction: str | None
    environment: str | None
    #: A short, bounded quotation of the clause the reading came from. Shown to
    #: the reader so a conflict can be checked without opening both notes.
    quote: str


@dataclass(frozen=True, slots=True)
class Conflict:
    """A disagreement between readings, with every side of it preserved."""

    kind: ConflictKind
    percentile: str
    readings: tuple[Measurement, ...]

    @property
    def values(self) -> tuple[float, ...]:
        return tuple(reading.value_ms for reading in self.readings)


def _nearest(
    haystack: str, patterns: tuple[tuple[str, re.Pattern[str]], ...], anchor: int
) -> str | None:
    """The label whose match sits closest to ``anchor``, or ``None``."""
    best: str | None = None
    best_distance = _CONTEXT_WINDOW + 1
    for label, pattern in patterns:
        for match in pattern.finditer(haystack):
            distance = abs(match.start() - anchor)
            if distance < best_distance:
                best = label
                best_distance = distance
    return best if best_distance <= _CONTEXT_WINDOW else None


def read_measurements(text: str) -> tuple[Measurement, ...]:
    """Every percentile/millisecond reading stated in ``text``.

    A percentile with no millisecond value near it is ignored: "p95" alone is a
    target or a label, not a measurement, and inventing a value for it is exactly
    the fabrication this module exists to prevent.
    """
    if not isinstance(text, str) or not text:
        return ()
    readings: list[Measurement] = []
    for percentile in _PERCENTILE.finditer(text):
        window_start = percentile.end()
        window_end = min(len(text), window_start + _VALUE_WINDOW)
        value = _MILLISECONDS.search(text, window_start, window_end)
        value_start = window_start
        if value is None:
            back_start = max(0, percentile.start() - _VALUE_WINDOW)
            found = list(_MILLISECONDS.finditer(text, back_start, percentile.start()))
            if not found:
                continue
            value = found[-1]
            value_start = value.start()
        context_start = max(0, min(value_start, percentile.start()) - _CONTEXT_WINDOW)
        context_end = min(len(text), max(value.end(), percentile.end()) + _CONTEXT_WINDOW)
        context = text[context_start:context_end]
        anchor = percentile.start() - context_start
        readings.append(
            Measurement(
                percentile=percentile.group(1),
                value_ms=float(value.group(1)),
                direction=_nearest(context, _DIRECTIONS, anchor),
                environment=_nearest(context, _ENVIRONMENTS, anchor),
                quote=_quote(context),
            )
        )
    return tuple(readings)


def _quote(context: str) -> str:
    """A bounded, single-line quotation of the clause a reading came from."""
    collapsed = re.sub(r"\s+", " ", context).strip(" ,;:-")
    if len(collapsed) > 160:
        collapsed = collapsed[:157].rstrip(" ,;:-") + "\u2026"
    return collapsed


def find_conflicts(measurements: tuple[Measurement, ...]) -> tuple[Conflict, ...]:
    """Group readings that disagree, in a stable order.

    Divergence is reported first: a number that changed is a bigger problem for a
    reader than a number whose label is ambiguous.
    """
    conflicts: list[Conflict] = []

    same_measurement: dict[tuple[str, str | None, str | None], list[Measurement]] = {}
    for reading in measurements:
        # A divergence claim needs to know *what* is being measured. Two "p95"
        # figures with no stated direction are most likely a read and a write, and
        # calling that a contradiction would be the fabrication this module exists
        # to prevent. Unlabelled readings still participate in misattribution,
        # where the shared value is itself the signal.
        if reading.direction is None:
            continue
        key = (reading.percentile, reading.direction, reading.environment)
        same_measurement.setdefault(key, []).append(reading)
    for (percentile, _direction, _environment), group in same_measurement.items():
        if len(group) < 2:
            continue
        values = [reading.value_ms for reading in group]
        highest = max(values)
        if highest <= 0:
            continue
        if (highest - min(values)) / highest > DIVERGENCE_TOLERANCE:
            conflicts.append(
                Conflict(
                    kind=ConflictKind.DIVERGENT,
                    percentile=percentile,
                    readings=tuple(group),
                )
            )

    same_value: dict[tuple[str, float], list[Measurement]] = {}
    for reading in measurements:
        same_value.setdefault((reading.percentile, reading.value_ms), []).append(reading)
    for (percentile, _value), group in same_value.items():
        directions = {reading.direction for reading in group if reading.direction is not None}
        if len(directions) > 1:
            conflicts.append(
                Conflict(
                    kind=ConflictKind.MISATTRIBUTED,
                    percentile=percentile,
                    readings=tuple(group),
                )
            )

    conflicts.sort(
        key=lambda conflict: (
            0 if conflict.kind is ConflictKind.DIVERGENT else 1,
            conflict.percentile,
            conflict.values,
        )
    )
    return tuple(conflicts)


__all__ = [
    "DIVERGENCE_TOLERANCE",
    "Conflict",
    "ConflictKind",
    "Measurement",
    "find_conflicts",
    "read_measurements",
]
