"""Audited phase-counter mapping for TJ-E001 revision 1.3.11 (E001-B7.4).

The amendment is registered for review and is not applied. The mapping uses
the pinned production PhaseTimings field names. It does not assume that guard
recheck is nested inside guard validation: the production documentation
describes recheck as a separate additional validation pass, so both are
reported side by side. No value is subtracted from another.

Overhead is reconstructed from retained paired observations. A caller cannot
supply a precomputed overhead. A total attribution larger than the measured
end-to-end cost is refused. A missing counter is unavailable with a reason. A
measured zero is an explicit zero. No unavailable measurement is manufactured.
"""

from __future__ import annotations

from typing import Mapping, Sequence

PROCEDURE_ID = "phase-counter-v2"
ACTUAL_FIELDS = {
    "guard_validation": "guard_validation_ns",
    "guard_recheck": "guard_recheck_ns",
    "cache_creation": "cache_prepare_ns",
    "sqlite": "sqlite_query_ns",
    "lookup": "lookup_key_ns",
    "record_decode": "record_decode_ns",
    "restoration": "cas_restore_ns",
    "delivery": "stdio_replay_ns",
    "present": "present_ns",
}
PROTOCOL_COMPONENTS = {
    "guard_validation": ("guard_validation",),
    "cache_creation": ("cache_creation",),
    "lookup": ("lookup", "record_decode"),
    "restoration": ("restoration",),
    "delivery": ("delivery", "present"),
}
UNAVAILABLE_COMPONENTS = {
    "recording": "production does not expose recording as a separate span",
    "fallback": "production does not expose fallback as a separate span",
    "contract_preparation": "production does not expose contract preparation",
    "persistent_storage": "production does not expose persistent storage separately",
}


class InstrumentationMappingError(ValueError):
    """A phase mapping is ambiguous, missing or inconsistent."""


# The registered A/B control (INSTRUMENTATION-AMENDMENT.md, "Instrumentation
# overhead"): A is the controlled arm without phase instrumentation, B is the
# same controlled arm with the approved instrumentation settings. A pair is a
# measurement of one arm, so the two attempts must name that arm and their own
# instrumentation condition.
CONDITIONS = ("phase_instrumentation_off", "phase_instrumentation_on")
ROLE_CONDITIONS = {"baseline": "phase_instrumentation_off",
                   "instrumented": "phase_instrumentation_on"}


COORDINATE_FIELDS = ("workload_id", "n", "trial", "index")


def attempt_coordinate(attempt: Mapping):
    """Rebuild a registered coordinate from the retained attempt itself.

    The attempt is the evidence. A supplied coordinate that its own attempts do
    not produce is refused, so a caller cannot pair two unrelated attempts and
    name any coordinate it likes.
    """
    values = [attempt.get(name) for name in COORDINATE_FIELDS]
    if all(value is not None for value in values):
        workload, n, trial, index = values
        return "%s/n=%s/t=%s/i=%s" % (workload, n, trial, index)
    parts = str(attempt.get("attempt_id") or "").split(":")
    if len(parts) >= 5:
        try:
            return "%s/n=%d/t=%d/i=%d" % (parts[0], int(parts[1]), int(parts[2]),
                                          int(parts[4]))
        except ValueError:
            return None
    return None


def _phase(timings: Mapping[str, int], name: str):
    field = ACTUAL_FIELDS[name]
    if field not in timings:
        return None
    value = timings[field]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InstrumentationMappingError("%s is not a non-negative count" % field)
    return value


def map_phase_counters(timings: Mapping[str, int], *,
                       paired: Sequence[Mapping[str, int]],
                       end_to_end_ns: int,
                       attempts: Sequence[Mapping] = None) -> dict:
    """Map actual PhaseTimings fields and reconstruct paired overhead."""
    if not isinstance(paired, Sequence) or not paired:
        raise InstrumentationMappingError("no retained paired observations")
    if attempts is None:
        raise InstrumentationMappingError("retained original attempts are required")
    # B7.4: an ambiguous retained attempt identity cannot serve as measurement
    # evidence. A missing or repeated id is refused, not silently overwritten.
    retained = {}
    for position, item in enumerate(attempts):
        if not isinstance(item, Mapping):
            raise InstrumentationMappingError(
                "retained attempt %d is not a mapping" % position)
        attempt_id = item.get("attempt_id")
        if not isinstance(attempt_id, str) or not attempt_id:
            raise InstrumentationMappingError(
                "retained attempt %d has no attempt id" % position)
        if attempt_id in retained:
            raise InstrumentationMappingError(
                "retained attempt id %r is ambiguous" % attempt_id)
        retained[attempt_id] = item
    coordinates = set()
    pairs = set()
    participants = {}
    differences = []
    for index, pair in enumerate(paired):
        if not isinstance(pair, Mapping):
            raise InstrumentationMappingError("paired observation %d is not a mapping" % index)
        baseline = pair.get("baseline_ns")
        instrumented = pair.get("instrumented_ns")
        for name, value in (("baseline_ns", baseline),
                            ("instrumented_ns", instrumented)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise InstrumentationMappingError(
                    "paired observation %d %s is not a non-negative count" % (index, name))
        for name in ("coordinate", "arm", "baseline_attempt_id",
                     "instrumented_attempt_id",
                     "baseline_observation_sha256", "instrumented_observation_sha256"):
            value = pair.get(name)
            if not isinstance(value, str) or not value:
                raise InstrumentationMappingError(
                    "paired observation %d lacks %s" % (index, name))
        # B7.4: each role names its registered instrumentation condition. An
        # arm identifier alone does not establish instrumentation on versus off.
        for side in ("baseline", "instrumented"):
            name = "%s_condition" % side
            value = pair.get(name)
            if value not in CONDITIONS:
                raise InstrumentationMappingError(
                    "paired observation %d %s is not a registered condition"
                    % (index, name))
            if value != ROLE_CONDITIONS[side]:
                raise InstrumentationMappingError(
                    "paired observation %d %s role names %r, not the registered %r"
                    % (index, side, value, ROLE_CONDITIONS[side]))
        if pair["baseline_attempt_id"] == pair["instrumented_attempt_id"]:
            raise InstrumentationMappingError(
                "paired observation %d uses one attempt twice" % index)
        if pair["baseline_observation_sha256"] != pair["instrumented_observation_sha256"]:
            raise InstrumentationMappingError(
                "paired observation %d correctness observations disagree" % index)
        if pair["coordinate"] in coordinates:
            raise InstrumentationMappingError(
                "paired observation %d repeats a coordinate" % index)
        coordinates.add(pair["coordinate"])
        identity = (pair["baseline_attempt_id"], pair["instrumented_attempt_id"])
        if identity in pairs:
            raise InstrumentationMappingError(
                "paired observation %d repeats an attempt pair" % index)
        pairs.add(identity)
        pair_coordinates = set()
        pair_arms = set()
        for side, duration in (("baseline", baseline),
                               ("instrumented", instrumented)):
            attempt_id = pair["%s_attempt_id" % side]
            attempt = retained.get(attempt_id)
            if attempt is None:
                raise InstrumentationMappingError(
                    "paired observation %d %s attempt is not retained" % (index, side))
            # B7.4: the attempt itself must name the registered condition of the
            # role it is used in, and the pair must measure one controlled arm.
            condition = attempt.get("instrumentation_condition")
            if condition != ROLE_CONDITIONS[side]:
                raise InstrumentationMappingError(
                    "paired observation %d %s attempt condition %r is not the "
                    "registered %r" % (index, side, condition, ROLE_CONDITIONS[side]))
            arm = attempt.get("arm")
            if not isinstance(arm, str) or not arm:
                raise InstrumentationMappingError(
                    "paired observation %d %s attempt names no controlled arm"
                    % (index, side))
            if arm != pair["arm"]:
                raise InstrumentationMappingError(
                    "paired observation %d %s attempt measures another arm"
                    % (index, side))
            pair_arms.add(arm)
            if attempt.get("duration_ns") != duration:
                raise InstrumentationMappingError(
                    "paired observation %d %s duration does not reconstruct"
                    % (index, side))
            if attempt.get("observation_sha256") != pair[
                    "%s_observation_sha256" % side]:
                raise InstrumentationMappingError(
                    "paired observation %d %s observation disagrees" % (index, side))
            # B7.4: one retained attempt participates in one pair, and the
            # supplied coordinate must reconstruct from the attempts themselves.
            owner = participants.get(attempt_id)
            if owner is not None:
                raise InstrumentationMappingError(
                    "attempt %r participates in paired observations %d and %d"
                    % (attempt_id, owner, index))
            participants[attempt_id] = index
            coordinate = attempt_coordinate(attempt)
            if coordinate is None:
                raise InstrumentationMappingError(
                    "paired observation %d %s attempt has no reconstructable "
                    "coordinate" % (index, side))
            pair_coordinates.add(coordinate)
        if len(pair_coordinates) != 1 or pair["coordinate"] not in pair_coordinates:
            raise InstrumentationMappingError(
                "paired observation %d coordinate does not reconstruct from its "
                "attempts" % index)
        if len(pair_arms) != 1:
            raise InstrumentationMappingError(
                "paired observation %d does not measure one controlled arm" % index)
        # Signed differences are retained. Ordinary measurement variability can
        # make an instrumented run shorter; rejecting it would bias overhead up.
        differences.append(instrumented - baseline)
    if isinstance(end_to_end_ns, bool) or not isinstance(end_to_end_ns, int) \
            or end_to_end_ns < 0:
        raise InstrumentationMappingError("end_to_end_ns is not a non-negative count")
    allowed = set(ACTUAL_FIELDS.values()) | {
        "process_startup_ns", "cli_parse_ns", "decision_persist_ns",
        "sqlite_open_ns", "sqlite_schema_ns",
    }
    unknown = sorted(set(timings) - allowed)
    if unknown:
        raise InstrumentationMappingError(
            "unregistered PhaseTimings field(s): %s" % ", ".join(unknown))

    unavailable = dict(UNAVAILABLE_COMPONENTS)
    components = {}
    source_fields = {}
    partial_components = {}
    for component, names in PROTOCOL_COMPONENTS.items():
        values = []
        missing = []
        for name in names:
            value = _phase(timings, name)
            if value is not None:
                values.append(value)
                source_fields.setdefault(component, []).append(ACTUAL_FIELDS[name])
            else:
                missing.append(ACTUAL_FIELDS[name])
        if values:
            components[component] = sum(values)
            if missing:
                partial_components[component] = missing
        else:
            unavailable[component] = "production phase counters are missing"
    guard = _phase(timings, "guard_validation")
    recheck = _phase(timings, "guard_recheck")
    if guard is None:
        unavailable["guard_validation"] = "guard_validation_ns is missing"
    else:
        components["guard_validation"] = guard
    if recheck is not None:
        # Side by side, never subtracted from guard validation.
        components["guard_recheck"] = recheck
    else:
        unavailable["guard_recheck"] = "guard_recheck_ns is missing"
    sqlite = _phase(timings, "sqlite")
    if sqlite is not None:
        components["sqlite_query"] = sqlite

    attributed = sum(components.values())
    if attributed > end_to_end_ns:
        raise InstrumentationMappingError(
            "attributed components exceed the measured end-to-end cost")
    overhead = sum(differences) / len(differences)
    return {
        "procedure": PROCEDURE_ID,
        "actual_fields": dict(ACTUAL_FIELDS),
        "source_fields": source_fields,
        "components": components,
        "partial_components": partial_components,
        "complete_components": [name for name in components
                                if name not in partial_components],
        "unavailable": unavailable,
        "overhead_ns": overhead,
        "overhead_pairs": len(differences),
        "paired_coordinates": [pair.get("coordinate") for pair in paired],
        "overhead_differences_ns": differences,
        "end_to_end_ns": end_to_end_ns,
        "overlap_rule": "guard recheck is a separate pass, not subtracted from guard validation",
        "applied": False,
    }
