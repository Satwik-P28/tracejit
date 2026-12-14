#!/usr/bin/env python3
"""Apply the adaptive admission rule offline to every committed timed workload row.

For each row (B2's 20 Phase AA timed rows) this simulates the recorded workload: the
identity is invoked `reps` times on an unchanged input. The first invocation has no
history, so it runs directly and measures D. From the second invocation the rule decides.
An admitted invocation pays the row's measured cold cost C; every later invocation is a
hit and pays the row's measured warm cost H. A refused invocation pays D.

The decision inputs are the B2 fit (the rule cannot know C and H before it traces). The
costs charged afterwards are the row's measured C and H, so a wrong decision is visible.

The comparison is "always admitting": C + (reps - 1) H.

Output: research/tj-admit-001/evidence/offline_eval.json.
"""

from __future__ import annotations

import json
from pathlib import Path

from admission_rule import decide, decide_late_horizon

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = Path(__file__).resolve().parent / "evidence"
ARTIFACT = ROOT / "benchmarks/results/phaseaa/results.json"


def rule(direct_ns, hits=0, skips=0, deopts=0):
    return decide(direct_ns=direct_ns, hits=hits, skips=skips, deopts=deopts)


def late_rule(direct_ns, hits=0, skips=0, deopts=0):
    return decide_late_horizon(direct_ns=direct_ns, hits=hits, skips=skips, deopts=deopts)


def simulate(row: dict, rule_fn=rule) -> dict:
    timing = row["timing"]
    direct = timing["direct"]["median_ns"] / 1e6
    cold = timing["cold"]["median_ns"] / 1e6
    hit = timing["warm"]["median_ns"] / 1e6
    reps = int(timing["reps"])

    # Invocation 1 has no history, so it runs directly and records a skipped sample; that
    # sample is what makes the second invocation's horizon visible to the rule.
    total = direct
    hits = 0
    skips = 1
    deopts = 0
    traced = False
    admit_at = None
    first_refusal_gate = None
    decisions = ["MEASURE"]
    for invocation in range(2, reps + 1):
        if traced:
            total += hit
            hits += 1
            decisions.append("HIT")
            continue
        decision = rule_fn(direct_ns=direct * 1e6, hits=hits, skips=skips, deopts=deopts)
        if decision["admit"]:
            total += cold
            traced = True
            admit_at = invocation
            decisions.append("TRACE")
        else:
            total += direct
            skips += 1
            if first_refusal_gate is None:
                first_refusal_gate = decision["gate"]
            decisions.append("SKIP" + decision["gate"])

    always = cold + (reps - 1) * hit
    never = reps * direct
    return {
        "sim_policy_ms": round(total, 4),
        "always_ms": round(always, 4),
        "never_ms": round(never, 4),
        "saving_vs_always_ms": round(always - total, 4),
        "saving_vs_never_ms": round(never - total, 4),
        "admit_at": admit_at,
        "first_refusal_gate": first_refusal_gate,
        "decisions": decisions,
    }


def main() -> int:
    document = json.loads(ARTIFACT.read_text())
    rows = [
        row
        for row in document["workloads"]
        if (row.get("timing") or {}).get("status") == "measured"
    ]
    rows.sort(key=lambda row: (row["workload_id"], str(row["timing"].get("policy"))))

    results = []
    late_results = []
    for index, row in enumerate(rows):
        timing = row["timing"]
        sim = simulate(row)
        late = simulate(row, late_rule)
        late_results.append(
            {
                "index": index,
                "workload_id": row["workload_id"],
                "late_admit_at": late["admit_at"],
                "late_policy_ms": late["sim_policy_ms"],
                "late_saving_vs_never_ms": round(
                    timing["reps"] * timing["direct"]["median_ns"] / 1e6 - late["sim_policy_ms"], 4
                ),
                "late_saving_vs_always_ms": round(
                    late["always_ms"] - late["sim_policy_ms"], 4
                ),
            }
        )
        results.append(
            {
                "index": index,
                "workload_id": row["workload_id"],
                "policy": timing.get("policy"),
                "assessment": row["assessment"],
                "reps": timing["reps"],
                "direct_ms": round(timing["direct"]["median_ns"] / 1e6, 4),
                "cold_ms": round(timing["cold"]["median_ns"] / 1e6, 4),
                "hit_ms": round(timing["warm"]["median_ns"] / 1e6, 4),
                **sim,
            }
        )

    always_total = sum(row["always_ms"] for row in results)
    never_total = sum(row["never_ms"] for row in results)
    policy_total = sum(row["sim_policy_ms"] for row in results)
    adjudicated = sum(1 for row in results if row["admit_at"] is not None)

    print("| # | workload | D | C | H | reps | first decision | admit at | policy ms | always ms | saving vs always |")
    print("| ---: | --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |")
    for row in results:
        first = row["decisions"][1] if len(row["decisions"]) > 1 else "-"
        print(
            f"| {row['index']} | {row['workload_id']} | {row['direct_ms']:.2f} | {row['cold_ms']:.2f} | "
            f"{row['hit_ms']:.2f} | {row['reps']} | {first} | {row['admit_at'] or '-'} | "
            f"{row['sim_policy_ms']:.2f} | {row['always_ms']:.2f} | {row['saving_vs_always_ms']:+.2f} |"
        )
    print()
    print(f"rows admitted: {adjudicated} of {len(results)}")
    print(f"policy {policy_total:.2f} ms | always {always_total:.2f} ms | never/direct {never_total:.2f} ms")
    print(f"net saving of the rule vs always admitting: {always_total - policy_total:+.2f} ms")

    worst = min(results, key=lambda row: row["saving_vs_always_ms"])
    print(f"largest loss against always: {worst['workload_id']} row {worst['index']} {worst['saving_vs_always_ms']:+.2f} ms")

    differing = [row for row in late_results if row["late_admit_at"] is not None]
    print("\nrejected variant (horizon = observed repeats):")
    for row in differing:
        print(
            f"  row {row['index']} {row['workload_id']}: admitted at {row['late_admit_at']}, "
            f"{row['late_policy_ms']:.2f} ms, vs never {row['late_saving_vs_never_ms']:+.2f} ms"
        )
    if not differing:
        print("  it admits no row the retained rule refuses")

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "offline_eval.json").write_text(
        json.dumps(
            {
                "rule": {
                    "cold_fit": "C = 95.9286 + 1.1186 D ms",
                    "hit_fit": "H = 38.1779 + 0.0478 D ms",
                    "hit_floor_ms": 6.0,
                    "prior_alpha": 0.5,
                    "wrong_cost_margin": 0.25,
                    "horizon": "observed invocations + 1",
                },
                "totals": {
                    "rows": len(results),
                    "admitted": adjudicated,
                    "policy_ms": round(policy_total, 4),
                    "always_ms": round(always_total, 4),
                    "never_ms": round(never_total, 4),
                    "saving_vs_always_ms": round(always_total - policy_total, 4),
                    "saving_vs_never_ms": round(never_total - policy_total, 4),
                },
                "rows": results,
                "rejected_variant_late_horizon": late_results,
            },
            indent=2,
        )
        + "\n"
    )
    print(f"wrote {EVIDENCE / 'offline_eval.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
