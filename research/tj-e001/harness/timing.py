"""Monotonic timing collection for TJ-E001 revision 1.3.0 (review item E001-B8).

All timings are integer nanoseconds from ``CLOCK_MONOTONIC``. Nonfinite,
negative and non-integer values are rejected; they are never coerced.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

CLOCK_NAME = "CLOCK_MONOTONIC"
NS_PER_SECOND = 1_000_000_000


class TimingError(ValueError):
    """A timing value is not a usable measurement."""


def monotonic_ns() -> int:
    return time.monotonic_ns()


def valid_ns(value, name: str = "duration") -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        if isinstance(value, float):
            if not math.isfinite(value):
                raise TimingError("%s is not finite" % name)
            raise TimingError("%s must be an integer nanosecond count" % name)
        raise TimingError("%s must be an integer nanosecond count" % name)
    if value < 0:
        raise TimingError("%s is negative" % name)
    return value


def component_sum(components: dict) -> int:
    total = 0
    for name, value in components.items():
        total += valid_ns(value, "component %s" % name)
    return total


@dataclass(frozen=True)
class Measurement:
    start_ns: int
    end_ns: int

    def __post_init__(self) -> None:
        valid_ns(self.start_ns, "start")
        valid_ns(self.end_ns, "end")
        if self.end_ns < self.start_ns:
            raise TimingError("end precedes start")

    @property
    def duration_ns(self) -> int:
        return self.end_ns - self.start_ns


class Span:
    """Context manager producing one measured span."""

    def __init__(self, clock=monotonic_ns):
        self._clock = clock
        self._start = None

    def __enter__(self) -> "Span":
        self._start = self._clock()
        return self

    def __exit__(self, *exc_info) -> None:
        self.measurement = Measurement(self._start, self._clock())

    @property
    def duration_ns(self) -> int:
        return self.measurement.duration_ns


def per_invocation_ok(duration_ns: int, limit_ns: int) -> bool:
    return valid_ns(duration_ns, "invocation duration") <= limit_ns
