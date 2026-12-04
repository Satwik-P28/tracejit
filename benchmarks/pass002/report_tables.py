#!/usr/bin/env python3
"""Render the Pass 002 report tables from the committed evidence.

Every number in the report's measurement sections is printed here from
`benchmarks/results/pass002/*.json`, so a table cannot drift from the artifact it
claims to quote (the Pass 002 audit found three numbers transcribed between runs).

    python3 benchmarks/pass002/report_tables.py

The output is Markdown and is meant to be pasted verbatim (the script itself is the
record of how it was produced).
"""

import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESTORE = ROOT / "benchmarks/results/pass002/restore/restore-profiled.json"
ELIGIBILITY = ROOT / "benchmarks/results/pass002/eligibility/eligibility-fstat.json"

PROFILE_FIELDS = [
    "lock_ns",
    "precondition_ns",
    "staging_ns",
    "cas_load_ns",
    "verify_ns",
    "temp_create_ns",
    "temp_write_ns",
    "data_sync_ns",
    "metadata_ns",
    "directory_sync_ns",
    "backup_ns",
    "intent_serialize_ns",
    "intent_sync_ns",
    "apply_ns",
    "cleanup_ns",
]


def ms(ns):
    return "—" if ns is None else f"{ns / 1e6:.3f} ms"


def paired_table(workloads):
    print("| workload | baseline | candidate | paired difference (median, 95% CI) | ratio |")
    print("| --- | --- | --- | --- | --- |")
    for name, w in workloads.items():
        ci = w["difference_median_ci_ns"]
        print(
            f"| {name} | {ms(w['baseline_hit_ns']['median'])} "
            f"| {ms(w['candidate_hit_ns']['median'])} "
            f"| **{w['paired_difference_ns']['median'] / 1e6:+.3f} ms** "
            f"[{ci[0] / 1e6:+.3f}, {ci[1] / 1e6:+.3f}] "
            f"| {w['paired_ratio']['median']:.3f} |"
        )
    print()


def restore_table(workloads):
    print("| workload | restore path | total | staging | data sync | dir sync | apply |")
    print("| --- | --- | --- | --- | --- | --- | --- |")
    for name, w in workloads.items():
        profiles = w["raw"]["restore_profiles"]
        atomic = [
            p for p in profiles if p.get("path") == "atomic_single" and p.get("measured")
        ]
        if not atomic:
            print(f"| {name} | {', '.join(w['restore_paths']) or 'none'} | — | — | — | — | — |")
            continue
        medians = {
            field: statistics.median(p[field] for p in atomic) for field in PROFILE_FIELDS
        }
        total = w["candidate_restore_ns"]["median"]
        print(
            f"| {name} | atomic_single (n={len(atomic)}) | {ms(total)} "
            f"| {ms(medians['staging_ns'])} | {ms(medians['data_sync_ns'])} "
            f"| {ms(medians['directory_sync_ns'])} | {ms(medians['apply_ns'])} |"
        )
    print()


def economics_table(workloads):
    print(
        "| workload | arm | direct | cold | first reuse | steady | invalidation (n=1) "
        "| cumulative 5 / 10 / 25 / 50 |"
    )
    print("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for name, w in workloads.items():
        for arm in ("baseline", "candidate"):
            e = w["economics"][arm]
            cumulative = e["cumulative"]
            counts = " / ".join(
                "—" if cumulative[str(n)]["tracejit_ns"] is None
                else f"{cumulative[str(n)]['tracejit_ns'] / 1e6:.1f} ms"
                for n in (5, 10, 25, 50)
            )
            print(
                f"| {name} | {arm} | {ms(e['native_execution_ns'])} "
                f"| {ms(e['cold_discovery_ns'])} | {ms(e['first_reuse_ns'])} "
                f"| {ms(e['steady_state_reuse_ns'])} "
                f"| {ms(e['invalidation_and_retrace_ns'])} | {counts} |"
            )
    print()


def invalidation_table(workloads):
    print("| workload | baseline decision | baseline | candidate decision | candidate |")
    print("| --- | --- | --- | --- | --- |")
    for name, w in workloads.items():
        inv = w["invalidation"]
        print(
            f"| {name} | {inv['baseline']['decision']} | {ms(inv['baseline']['runtime_ns'])} "
            f"| {inv['candidate']['decision']} | {ms(inv['candidate']['runtime_ns'])} |"
        )
    print()


def headers(workloads):
    print("| workload | samples | refusals | warm-up decisions |")
    print("| --- | --- | --- | --- |")
    for name, w in workloads.items():
        refusals = w["refusals"]
        warmup = w["warmup_decisions"]
        print(
            f"| {name} | {w['paired_samples']} "
            f"| baseline {refusals['baseline']}, candidate {refusals['candidate']} "
            f"| baseline {warmup['baseline']}, candidate {warmup['candidate']} |"
        )
    print()


def main():
    restore = json.loads(RESTORE.read_text())
    workloads = restore["workloads"]
    print(f"artifact: {RESTORE.relative_to(ROOT)} (samples={restore['samples']})")
    print(f"baseline: {restore['binaries']['baseline']['path']}")
    print(f"candidate: {restore['binaries']['candidate']['path']}\n")
    headers(workloads)
    paired_table(workloads)
    restore_table(workloads)
    economics_table(workloads)
    invalidation_table(workloads)
    if ELIGIBILITY.exists():
        eligibility = json.loads(ELIGIBILITY.read_text())
        print(f"eligibility: {ELIGIBILITY.relative_to(ROOT)}")
        for key in ("counterexample", "pipe_identity", "census", "blind"):
            value = eligibility.get(key)
            if value is not None:
                print(f"- {key}: {json.dumps(value, sort_keys=True)}")


if __name__ == "__main__":
    main()
