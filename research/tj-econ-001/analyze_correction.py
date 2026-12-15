#!/usr/bin/env python3
"""TJ-ECON-001 corrected retrospective analysis (separately versioned, correction-1).

Reads the committed raw record `evidence/raw.json` without changing it and writes a separate
derived result file (default `evidence/analysis-correction.json`). It does not modify the
original analyzer `analyze.py`, the historical result `evidence/analysis.json`, the protocol,
the raw data or any frozen evidence. It runs no measurement: every value is a retrospective
recomputation from the committed timing rows.

Correction: `process_startup_ns` is computed from `/proc/self/stat` field 22 in `_SC_CLK_TCK`
ticks (10 ms on the study host). The field is tick-quantised and biased up by up to one tick, so
it is not a valid measurement of startup cost. It is excluded from every sum here, reported
separately as an upper-bound diagnostic only, and never used to grade a hypothesis. True process
startup time remains unknown, and the retrospective residual `H - sum(non-startup phases)` still
includes startup; it is one combined block that also includes loader, exit and phase-boundary
gaps.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from statistics import median

ANALYZER_VERSION = "correction-1"
STARTUP = "process_startup_ns"
PHASES = [
    STARTUP,
    "cli_parse_ns",
    "identity_prepare_ns",
    "cache_prepare_ns",
    "sqlite_open_ns",
    "sqlite_schema_ns",
    "lookup_key_ns",
    "sqlite_query_ns",
    "record_decode_ns",
    "guard_validation_ns",
    "guard_recheck_ns",
    "cas_restore_ns",
    "stdio_replay_ns",
    "decision_persist_ns",
    "present_ns",
]
NON_STARTUP_PHASES = [phase for phase in PHASES if phase != STARTUP]
# Non-startup fixed sum. This is a lower bound on a full fixed block because it excludes true
# process startup, which the record does not measure.
FIXED_NON_STARTUP = [
    "cli_parse_ns",
    "cache_prepare_ns",
    "sqlite_open_ns",
    "sqlite_schema_ns",
    "lookup_key_ns",
    "sqlite_query_ns",
]
DELIVERY = ["guard_validation_ns", "guard_recheck_ns", "cas_restore_ns", "stdio_replay_ns"]
WITHDRAWN_FIXED_WITH_STARTUP = [STARTUP] + FIXED_NON_STARTUP

H3_WORDING = (
    "UNGRADABLE_MEASUREMENT_DEFECT. The original phase-closure calculation includes an invalid "
    "tick-quantised startup measurement. The reported 2.6% closure for gzip-c-16m is withdrawn. "
    "Excluding startup yields a retrospective unattributed residual of 18.7%, exceeding 10%. "
    "This demonstrates incomplete non-startup accounting, but does not constitute a valid test "
    "of the original frozen H3."
)


def med(values: list[int]) -> int:
    return int(round(median(values)))


def break_even(direct: int, cold: int, hit: int) -> int | None:
    if direct <= hit:
        return None
    return max(1, math.ceil((cold - direct) / (direct - hit)))


def decompose(workload: dict, census: dict, rows: list[dict]) -> dict:
    native = [row for row in rows if row["arm"] == "native"]
    traced = [row for row in rows if row["arm"] == "traced"]
    cold = traced[0]
    warm = traced[1:]

    native_digests = {row["stdout_sha256"] for row in native}
    native_exits = {row["exit"] for row in native}
    warm_digests = {row["stdout_sha256"] for row in warm}
    warm_exits = {row["exit"] for row in warm}
    phases_present = all(row.get("phases") for row in warm)

    failures: list[str] = []
    if census["warm"].get("decision") != "Reused":
        failures.append(f"the census warm run decided {census['warm'].get('decision')}")
    if len(native_digests) != 1 or len(native_exits) != 1:
        failures.append("the native arm is not deterministic")
    if not all(row["hit"] for row in warm):
        failures.append("a warm run did not report a cache HIT")
    if warm_digests != native_digests:
        failures.append("warm stdout differs from native stdout")
    if warm_exits != native_exits:
        failures.append("warm exit status differs from native exit status")
    if not phases_present:
        failures.append("a warm run wrote no phase file")
    for name in workload["outputs"]:
        native_output = {row["output_sha256"].get(name) for row in native}
        warm_output = {row["output_sha256"].get(name) for row in warm}
        if native_output != warm_output:
            failures.append(f"warm output {name} differs from native")

    entry = {
        "workload": workload["name"],
        "argv": workload["argv"],
        "outputs": workload["outputs"],
        "admitted": not failures,
        "failures": failures,
        "classification": census["warm"].get("classification"),
        "cold_decision": census["cold"].get("decision"),
        "refusal_reasons": census["warm"].get("reasons"),
        "native_runs": len(native),
        "warm_runs": len(warm),
        "stdout_bytes": med([row["stdout_bytes"] for row in warm]),
    }
    if failures:
        return entry

    direct = med([row["wall_ns"] for row in native])
    cold_wall = cold["wall_ns"]
    hit = med([row["wall_ns"] for row in warm])
    phase_medians = {phase: med([row["phases"].get(phase, 0) for row in warm]) for phase in PHASES}
    startup = phase_medians[STARTUP]
    accounted_non_startup = sum(phase_medians[name] for name in NON_STARTUP_PHASES)
    residual = hit - accounted_non_startup
    fixed_non_startup = sum(phase_medians[name] for name in FIXED_NON_STARTUP)
    fixed_with_startup = sum(phase_medians[name] for name in WITHDRAWN_FIXED_WITH_STARTUP)
    accounted_with_startup = sum(phase_medians.values())
    delivery = sum(phase_medians[name] for name in DELIVERY)
    produces_output = bool(workload["outputs"]) or entry["stdout_bytes"] > 0

    entry.update(
        {
            "direct_ns": direct,
            "cold_ns": cold_wall,
            "hit_ns": hit,
            "phase_medians_ns": phase_medians,
            "accounted_non_startup_ns": accounted_non_startup,
            "residual_excluding_startup_ns": residual,
            "residual_fraction": residual / hit if hit else None,
            "fixed_non_startup_ns": fixed_non_startup,
            "fixed_non_startup_fraction": fixed_non_startup / hit if hit else None,
            "fixed_non_startup_is_lower_bound": True,
            "delivery_ns": delivery,
            "delivery_fraction": delivery / hit if hit else None,
            "produces_output": produces_output,
            "hit_over_direct": hit / direct if direct else None,
            "break_even": break_even(direct, cold_wall, hit),
            "break_even_per_sample": [
                break_even(direct, cold_wall, row["wall_ns"]) for row in warm
            ],
            "withdrawn_including_startup": {
                "process_startup_ns": startup,
                "process_startup_fraction_of_hit": startup / hit if hit else None,
                "process_startup_exceeds_wall": startup > hit,
                "fixed_with_startup_ns": fixed_with_startup,
                "fixed_with_startup_fraction": fixed_with_startup / hit if hit else None,
                "accounted_with_startup_ns": accounted_with_startup,
                "unaccounted_with_startup_ns": hit - accounted_with_startup,
                "unaccounted_fraction": (hit - accounted_with_startup) / hit if hit else None,
                "status": "WITHDRAWN_NOT_A_MEASUREMENT",
            },
            "phase_share_non_startup": {
                phase: (value / hit if hit else None)
                for phase, value in phase_medians.items()
                if phase != STARTUP
            },
        }
    )
    return entry


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    arguments = parser.parse_args()

    raw = json.loads(arguments.raw.read_text())
    census = {entry["workload"]: entry for entry in raw["census"]}
    by_workload: dict[str, list[dict]] = {}
    for row in raw["rows"]:
        by_workload.setdefault(row["workload"], []).append(row)

    results = [
        decompose(workload, census[workload["name"]], by_workload[workload["name"]])
        for workload in raw["workloads"]
    ]
    admitted = [entry for entry in results if entry["admitted"]]
    output_admitted = [entry for entry in admitted if entry["produces_output"]]

    h1_rows = [entry for entry in output_admitted if (entry["delivery_fraction"] or 0) > 0.5]
    h1 = len(h1_rows) * 2 >= len(output_admitted) and bool(output_admitted)
    tiny = next((entry for entry in admitted if entry["workload"] == "true"), None)
    h2 = bool(tiny) and tiny["fixed_non_startup_ns"] > tiny["direct_ns"]
    h3_residuals = {
        entry["workload"]: entry["residual_fraction"] for entry in admitted
    }
    h4 = all(
        len({value for value in entry["break_even_per_sample"] if value is not None}) <= 1
        for entry in admitted
    )

    analysis = {
        "study": "TJ-ECON-001",
        "analysis": "retrospective_correction",
        "analyzer": "research/tj-econ-001/analyze_correction.py",
        "analyzer_version": ANALYZER_VERSION,
        "historical_result_unchanged": "research/tj-econ-001/evidence/analysis.json",
        "protocol": "research/tj-econ-001/PROTOCOL.md",
        "amendment": raw.get("amendment"),
        "raw": str(arguments.raw),
        "binary_sha256": raw["binary"]["sha256"],
        "measured_at_utc": raw["measured_at_utc"],
        "host": raw["host"],
        "correction": {
            "date": "2026-12-15",
            "scope": "retrospective reanalysis of committed rows only; no new measurement",
            "invalid_field": STARTUP,
            "invalid_reason": (
                "process_startup_ns uses /proc/self/stat field 22 in _SC_CLK_TCK ticks (10 ms "
                "on the study host), is biased up by up to one tick and exceeds the hit wall on "
                "3 of 4 admitted workload medians. It is not a measurement of startup cost."
            ),
            "excluded_from_sums": [STARTUP],
            "reported_separately_as": "invalid upper-bound diagnostic only",
            "true_startup_time": "UNKNOWN",
            "residual_includes_startup": True,
            "residual_definition": (
                "H minus the sum of all non-startup phase medians; one combined block that "
                "includes true startup, loader, exit and phase-boundary gaps"
            ),
            "withdrawn_values": [
                "process_startup phase median as startup cost",
                "fixed total and fixed share that include startup",
                "accounted total that includes startup",
                "every U/H value",
                "H2 evidence number 4.817 ms",
                "H3 closure row 2.6 % for gzip-c-16m",
            ],
            "non_startup_fixed_definition": (
                "cli_parse + cache_prepare + sqlite_open + sqlite_schema + lookup_key + "
                "sqlite_query; a lower bound on a full fixed block because it excludes true "
                "startup"
            ),
            "delivery_definition": (
                "guard_validation + guard_recheck + cas_restore + stdio_replay; present is "
                "separate and is not part of delivery"
            ),
        },
        "workloads": results,
        "summary": {
            "workloads_measured": len(results),
            "workloads_admitted": len(admitted),
            "workloads_refused_or_failed": len(results) - len(admitted),
            "refused": [entry["workload"] for entry in results if not entry["admitted"]],
        },
        "hypotheses": {
            "H1": {
                "disposition": "REJECTED_UNCHANGED",
                "rows": [entry["workload"] for entry in h1_rows],
                "population": [entry["workload"] for entry in output_admitted],
                "note": (
                    "delivery/H > 0.5 on 1 of 3 output workloads (gzip-c-16m 52.9 %); "
                    "27.9 % and 36.0 % on the other two"
                ),
            },
            "H2": {
                "disposition": "SUPPORTED_BY_POSTHOC_LOWER_BOUND",
                "non_startup_fixed_ns": tiny["fixed_non_startup_ns"] if tiny else None,
                "non_startup_fixed_ms": (
                    round(tiny["fixed_non_startup_ns"] / 1_000_000, 3) if tiny else None
                ),
                "native_direct_ns": tiny["direct_ns"] if tiny else None,
                "native_direct_ms": round(tiny["direct_ns"] / 1_000_000, 3) if tiny else None,
                "non_startup_fixed_gt_native": h2,
                "note": (
                    "true: non-startup fixed sum 0.527 ms next to 0.401 ms native latency. "
                    "The non-startup fixed sum is a lower bound because it excludes true "
                    "startup; the difference is not attributed to any supervisor phase. This is "
                    "post-hoc and not a valid test of the frozen H2 definition that included "
                    "the invalid startup field."
                ),
            },
            "H3": {
                "disposition": "UNGRADABLE_MEASUREMENT_DEFECT",
                "wording": H3_WORDING,
                "residual_fraction_by_workload": h3_residuals,
                "row_2_6_percent_withdrawn": "gzip-c-16m",
                "frozen_threshold": 0.10,
                "note": (
                    "The frozen H3 cannot be graded with the tick-quantised startup field. The "
                    "corrected non-startup residual is 18.7 % at minimum, above 10 %."
                ),
            },
            "H4": {
                "disposition": "CONSISTENCY_CHECK_ONLY",
                "note": (
                    "Frozen H4 is a consistency check: the sign of D - H and the break-even "
                    "computed from D, C, H agree by construction. The non-frozen "
                    "break-even stability across the ten warm samples is reported separately."
                ),
            },
        },
        "non_frozen_checks": {
            "break_even_stability_across_samples": {
                "failed": not h4,
                "note": (
                    "gzip-c-1m gives 2 on the first warm sample and 1 on the other nine; this "
                    "is the variant the original analyze.py grades under "
                    "H4_break_even_consistent_across_samples, not the frozen H4"
                ),
            },
        },
    }
    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    arguments.out.write_text(json.dumps(analysis, indent=2, sort_keys=True) + "\n")
    print(json.dumps(analysis["summary"], sort_keys=True))
    print(json.dumps(analysis["hypotheses"], sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
