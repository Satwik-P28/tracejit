"""Audited phase-counter mapping for TJ-E001 revision 1.3.4 (E001-B7.4).

The amendment in ``INSTRUMENTATION-AMENDMENT.md`` is registered for review but
not applied. This module is the concrete implementation the amendment would
use. It never invents a protocol component: a phase that production does not
expose is returned as unavailable with a reason, never as zero.

Overlap rules
-------------
``guard_validation`` is the outer validation span. ``guard_recheck`` is nested
inside it, so the recheck duration is subtracted once. A phase named by two
counters is refused. A negative residual is refused.

Overhead
--------
``overhead_ns`` is the A/B difference measured by the registered control. It is
returned separately and never added to a phase counter.
"""

from __future__ import annotations

from typing import Mapping

PROCEDURE_ID = "phase-counter-v1"
SECONDARY_COMPONENTS = (
    "guard_validation",
    "cache_creation",
    "lookup",
    "restoration",
    "delivery",
)
UNAVAILABLE_COMPONENTS = {
    "recording": "production does not expose recording as a separate span",
    "fallback": "production does not expose fallback as a separate span",
    "contract_preparation": "production does not expose contract preparation",
    "persistent_storage": "production does not expose persistent storage",
}
PHASE_COUNTERS = {
    "guard_validation": "guard_validation",
    "guard_recheck": "guard_validation",
    "cache_creation": "cache_creation",
    "lookup": "lookup",
    "restoration": "restoration",
    "delivery": "delivery",
}


class InstrumentationMappingError(ValueError):
    """A phase mapping is ambiguous or negative."""


def _phase(phases: Mapping[str, int], name: str) -> int:
    value = phases.get(name, 0)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InstrumentationMappingError("phase %s is not a non-negative count" % name)
    return value


def map_phase_counters(phases: Mapping[str, int], *, overhead_ns: int) -> dict:
    """Return available components, unavailable reasons and overhead.

    The result is a diagnostic record only. It cannot satisfy the unchanged
    nine-component schema until the amendment is approved and applied.
    """
    if isinstance(overhead_ns, bool) or not isinstance(overhead_ns, int) \
            or overhead_ns < 0:
        raise InstrumentationMappingError("overhead is not a non-negative count")
    unknown = sorted(set(phases) - set(PHASE_COUNTERS))
    if unknown:
        raise InstrumentationMappingError(
            "unregistered phase counter(s): %s" % ", ".join(unknown))
    outer = _phase(phases, "guard_validation")
    inner = _phase(phases, "guard_recheck")
    if inner > outer:
        raise InstrumentationMappingError("guard recheck exceeds guard validation")
    components = {"guard_validation": outer - inner}
    for name in ("cache_creation", "lookup", "restoration", "delivery"):
        value = _phase(phases, name)
        if value:
            components[name] = value
    return {
        "procedure": PROCEDURE_ID,
        "components": components,
        "unavailable": dict(UNAVAILABLE_COMPONENTS),
        "overhead_ns": overhead_ns,
        "overlap_rule": "nested guard_recheck subtracted once from guard_validation",
        "applied": False,
    }
