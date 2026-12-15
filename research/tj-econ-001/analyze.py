#!/usr/bin/env python3
"""TJ-ECON-001 analysis: decompose the measured hit cost and grade the frozen hypotheses.

Reads the raw record written by `measure.py` and writes `analysis.json`. Every number here is a
median over the invocations of one arm; no number is imputed. A workload that fails a gate is
reported as refused or as a gate failure and is excluded from the decomposition.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from statistics import median

PHASES = [
    "process_startup_ns",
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
FIXED = [
    "process_startup_ns",
    "cli_parse_ns",
    "cache_prepare_ns",
    "sqlite_open_ns",
    "sqlite_schema_ns",
    "lookup_key_ns",
    "sqlite_query_ns",
]
DELIVERY = ["guard_validation_ns", "guard_recheck_ns", "cas_restore_ns", "stdio_replay_ns"]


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
    accounted = sum(phase_medians.values())
    unaccounted = hit - accounted
    without_startup = accounted - phase_medians["process_startup_ns"]
    residual = hit - without_startup
    fixed = sum(phase_medians[name] for name in FIXED)
    delivery = sum(phase_medians[name] for name in DELIVERY)
    produces_output = bool(workload["outputs"]) or entry["stdout_bytes"] > 0

    entry.update(
        {
            "direct_ns": direct,
            "cold_ns": cold_wall,
            "hit_ns": hit,
            "phase_medians_ns": phase_medians,
            "accounted_ns": accounted,
            "unaccounted_ns": unaccounted,
            "unaccounted_fraction": unaccounted / hit if hit else None,
            "accounted_without_startup_ns": without_startup,
            "residual_excluding_startup_ns": residual,
            "residual_fraction": residual / hit if hit else None,
            "startup_exceeds_wall": phase_medians["process_startup_ns"] > hit,
            "fixed_ns": fixed,
            "delivery_ns": delivery,
            "delivery_fraction": delivery / hit if hit else None,
            "fixed_fraction": fixed / hit if hit else None,
            "produces_output": produces_output,
            "hit_over_direct": hit / direct if direct else None,
            "break_even": break_even(direct, cold_wall, hit),
            "break_even_per_sample": [
                break_even(direct, cold_wall, row["wall_ns"]) for row in warm
            ],
            "phase_share": {
                phase: (value / hit if hit else None) for phase, value in phase_medians.items()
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
    h2 = bool(tiny) and tiny["fixed_ns"] > tiny["direct_ns"]
    h3_rows = [entry for entry in admitted if abs(entry["unaccounted_fraction"] or 0) <= 0.10]
    h3 = bool(admitted) and len(h3_rows) == len(admitted)
    h4 = all(
        len({value for value in entry["break_even_per_sample"] if value is not None}) <= 1
        for entry in admitted
    )

    analysis = {
        "study": "TJ-ECON-001",
        "protocol": "research/tj-econ-001/PROTOCOL.md",
        "amendment": raw.get("amendment"),
        "raw": str(arguments.raw),
        "binary_sha256": raw["binary"]["sha256"],
        "measured_at_utc": raw["measured_at_utc"],
        "host": raw["host"],
        "workloads": results,
        "summary": {
            "workloads_measured": len(results),
            "workloads_admitted": len(admitted),
            "workloads_refused_or_failed": len(results) - len(admitted),
            "refused": [entry["workload"] for entry in results if not entry["admitted"]],
        },
        "hypotheses": {
            "H1_delivery_dominates": {
                "accepted": h1,
                "rows": [entry["workload"] for entry in h1_rows],
                "population": [entry["workload"] for entry in output_admitted],
            },
            "H2_fixed_cost_exceeds_tiny_native": {
                "accepted": h2,
                "fixed_ns": tiny["fixed_ns"] if tiny else None,
                "direct_ns": tiny["direct_ns"] if tiny else None,
            },
            "H3_phase_record_accounts_for_hit": {
                "accepted": h3,
                "rows_within_ten_percent": [entry["workload"] for entry in h3_rows],
                "startup_exceeds_wall": [
                    entry["workload"] for entry in admitted if entry["startup_exceeds_wall"]
                ],
            },
            "H4_break_even_consistent_across_samples": {"accepted": h4},
        },
    }
    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    arguments.out.write_text(json.dumps(analysis, indent=2, sort_keys=True) + "\n")
    print(json.dumps(analysis["summary"], sort_keys=True))
    print(json.dumps(analysis["hypotheses"], sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
