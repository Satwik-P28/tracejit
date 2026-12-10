"""Audited phase-counter mapping for TJ-E001 revision 1.3.5 (E001-B7.4).

The amendment is registered for review and is not applied. This module is the
concrete mapping the amendment would use. It never invents a protocol
component. A missing counter is unavailable with a reason. A measured zero is
an explicit zero. Nested work is reported once in the total and once in an
explicit subdivision; it is never subtracted from the total.

Overhead is reconstructed from retained paired observations, not supplied as a
caller-chosen number. A total attribution larger than the measured end-to-end
cost is refused.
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
    "sqlite": "sqlite",
    "restoration": "restoration",
    "delivery": "delivery",
}


class InstrumentationMappingError(ValueError):
    """A phase mapping is ambiguous, missing or inconsistent."""


def _phase(phases: Mapping[str, int], name: str):
    if name not in phases:
        return None
    value = phases[name]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InstrumentationMappingError("phase %s is not a non-negative count" % name)
    return value


def map_phase_counters(phases: Mapping[str, int], *, baseline_ns: int,
                       instrumented_ns: int, end_to_end_ns: int) -> dict:
    """Return available components, subdivisions, unavailable reasons and overhead."""
    for name, value in (("baseline_ns", baseline_ns),
                        ("instrumented_ns", instrumented_ns),
                        ("end_to_end_ns", end_to_end_ns)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise InstrumentationMappingError("%s is not a non-negative count" % name)
    if instrumented_ns < baseline_ns:
        raise InstrumentationMappingError("instrumented run is shorter than its baseline")
    unknown = sorted(set(phases) - set(PHASE_COUNTERS))
    if unknown:
        raise InstrumentationMappingError(
            "unregistered phase counter(s): %s" % ", ".join(unknown))

    unavailable = dict(UNAVAILABLE_COMPONENTS)
    components = {}
    subdivisions = {}
    guard_total = _phase(phases, "guard_validation")
    recheck = _phase(phases, "guard_recheck")
    if guard_total is None:
        unavailable["guard_validation"] = "guard validation counter is missing"
    else:
        components["guard_validation"] = guard_total
        if recheck is None:
            unavailable["guard_recheck"] = "guard recheck counter is missing"
        else:
            if recheck > guard_total:
                raise InstrumentationMappingError(
                    "guard recheck exceeds total guard validation")
            subdivisions["guard_validation_exclusive"] = guard_total - recheck
            subdivisions["guard_recheck"] = recheck
    for name in ("cache_creation", "lookup", "restoration", "delivery"):
        value = _phase(phases, name)
        if value is not None:
            components[name] = value
    sqlite = _phase(phases, "sqlite")
    if sqlite is not None:
        subdivisions["sqlite"] = sqlite

    attributed = sum(components.values())
    if attributed > end_to_end_ns:
        raise InstrumentationMappingError(
            "attributed components exceed the measured end-to-end cost")
    return {
        "procedure": PROCEDURE_ID,
        "components": components,
        "subdivisions": subdivisions,
        "unavailable": unavailable,
        "overhead_ns": instrumented_ns - baseline_ns,
        "overhead_baseline_ns": baseline_ns,
        "overhead_instrumented_ns": instrumented_ns,
        "end_to_end_ns": end_to_end_ns,
        "overlap_rule": "nested guard recheck is a subdivision of total guard validation",
        "applied": False,
    }
