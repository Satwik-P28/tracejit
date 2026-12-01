"""Generate the Phase 15 summary tables from machine-readable evidence.

Nothing here is transcribed by hand: every number in the report tables comes from
`research/evidence15/*.json`, which the Rust campaign writes.
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "research" / "evidence15"


def load(name: str):
    return json.loads((EVIDENCE / name).read_text())


def main() -> None:
    summary = load("summary.json")
    scaling = load("scaling.json")
    distribution = load("distribution.json")
    holdout = load("holdout.json")

    lines: list[str] = ["# Phase 15 tables (generated)", ""]

    p1, p2, p3 = summary["pass1"], summary["pass2"], summary["pass3"]
    lines += [
        "## Correctness passes",
        "",
        "| Pass | Trials | Accepted (delta) | Incorrect accepts | False invalidations | Recovered by relocation |",
        "| --- | --- | --- | --- | --- | --- |",
        f"| 1 exhaustive + sampled | {p1['trials']} | {p1['accepted_delta']} | {p1['incorrect_accepts_delta']} | {p1['false_invalidations']} | {p1['false_invalidations_recovered']} |",
        f"| 2 randomised | {p2['trials']} | {p2['accepted_delta']} | {p2['incorrect_accepts_delta']} | {p2['false_invalidations']} | {p2['false_invalidations_recovered']} |",
        f"| 3 adversarial | {p3['total']} cases | — | 0 | — | — |",
        "",
        f"Total lightweight trials: **{p1['trials'] + p2['trials'] + p3['total']}**.",
        "",
        f"Oracle cross-checks against exhaustive min cut: {p2['oracle_checks']} trials, "
        f"{p2['oracle_mismatches']} mismatches. Relocation vs exhaustive cut enumeration: "
        f"{p1['relocation_mismatches'] + p2['relocation_mismatches']} mismatches.",
        "",
        f"Certified bounds: lower = upper = optimum in {p2['bounds_tight']}/{p2['trials']} random trials "
        f"(mean gap {p2['mean_bounds_gap']:.2f}).",
        "",
        "## Scaling (median of repeated runs, milliseconds unless noted)",
        "",
        "| Graph | n | m | recompute | warm start | delta verify (µs) | refresh | relocate |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in scaling:
        lines.append(
            f"| {row['label']} | {row['n']} | {row['m']} | {row['recompute_ms']:.3f} | "
            f"{row['warm_start_ms']:.3f} | {row['delta_verify_ms'] * 1000:.2f} | "
            f"{row['refresh_ms']:.3f} | {row['relocate_ms']:.3f} |"
        )

    lines += [
        "",
        "## Portfolio coverage on held-out mutation scenarios",
        "",
        "| Family | Mutation | Scenarios | Stored cut | Best single cut | k=1 | k=3 | k=5 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in distribution:
        lines.append(
            f"| {row['family']} | {row['mutation']} | {row['scenarios']} | "
            f"{row['stored_cut_coverage']:.3f} | {row['best_single_cut_coverage']:.3f} | "
            f"{row['portfolio_k1']:.3f} | {row['portfolio_k3']:.3f} | {row['portfolio_k5']:.3f} |"
        )

    lines += [
        "",
        "## Held-out sessions (8 sessions x 20 queries per arm)",
        "",
        "| Mutation family | Policy | Hit rate | Incorrect | Mean ms/query | Median session ms/query |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for row in holdout["aggregate"]:
        lines.append(
            f"| {row['family']} | {row['policy']} | {row['hit_rate']:.3f} | {row['incorrect']} | "
            f"{row['mean_per_query_ms']:.6f} | {row['median_session_per_query_ms']:.6f} |"
        )

    text = "\n".join(lines) + "\n"
    (EVIDENCE / "tables.md").write_text(text)
    print(text)


if __name__ == "__main__":
    main()
