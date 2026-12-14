#!/usr/bin/env python3
"""Apply the adaptive admission rule offline to two sets of measured rows.

Part A — the local matrix (`evidence/host_calibration.json`). These are this host's own measured
direct, cold and hit costs for five representative commands, so the decision inputs and the costs
charged come from the same machine. Each row is simulated as 5 invocations on an unchanged input:
invocation 1 runs directly and records D, and from invocation 2 the rule decides. An admitted
invocation pays the row's measured C, and every later invocation pays the measured H. A bootstrap
trace pays C as well and is charged to the exploration budget before it runs.

Part B — the revision-1 historical benchmark. The 20 timed Phase AA rows are host A's
measurements, and the revision-1 rule's inputs were host A's fitted line, so this evaluation is
internally consistent and is kept as the record of what revision 1 measured. It is not this host's
evaluation and the fit is no longer implemented.

Both parts assume every admission after the trace is reused: the recorded workload reuses the
input, so no deopt cycle is simulated. A deopt cycle pays the premium again.

Writes research/tj-admit-001/evidence/offline_eval.json.
"""

from __future__ import annotations

import json
from pathlib import Path

from admission_rule import (
    BOOTSTRAP_BUDGET_NS,
    HOST_HIT_CEILING_NS,
    HOST_PREMIUM_CEILING_NS,
    abandonment,
    bootstrap_charge_ns,
    decide,
    decide_b2_fit,
    decide_late_horizon,
)

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = Path(__file__).resolve().parent / "evidence"
ARTIFACT = ROOT / "benchmarks/results/phaseaa/results.json"
REPS = 5


def simulate_local(
    direct_ns: float, cold_ns: float, hit_ns: float, reps: int = REPS, abandon: bool = True
) -> dict:
    """One identity invoked `reps` times, with the local rule and one exploration budget.

    `abandon=False` reproduces revision 2, which served every later hit: the record states what
    reconsideration costs and what it saves by comparing the two.
    """
    total = direct_ns
    measured_cold = None
    measured_hit = None
    hits = 0
    # The direct run records itself as a skip, so the second invocation already sees o = 1.
    skips = 1
    deopts = 0
    spent = 0
    traced = False
    abandoned = False
    admit_at = None
    bootstrap_at = None
    abandon_at = None
    abandon_reason = None
    first_refusal_gate = None
    decisions = ["MEASURE"]
    for invocation in range(2, reps + 1):
        if abandoned:
            total += direct_ns
            skips += 1
            decisions.append("SKIP-ABANDONED")
            continue
        if traced:
            total += hit_ns
            hits += 1
            measured_hit = hit_ns
            # Bounded reconsideration: one decision, taken on the first hit after the trace.
            reason = (
                abandonment(
                    direct_ns=direct_ns,
                    measured_cold_ns=measured_cold,
                    measured_hit_ns=measured_hit,
                    hits=hits,
                    skips=skips,
                    deopts=deopts,
                )
                if abandon and abandon_at is None
                else None
            )
            if reason:
                abandoned = True
                abandon_at = invocation
                abandon_reason = reason
                decisions.append("HIT-ABANDON")
            else:
                decisions.append("HIT")
            continue
        charge = bootstrap_charge_ns(direct_ns)
        budget_ok = spent + charge <= BOOTSTRAP_BUDGET_NS
        decision = decide(
            direct_ns=direct_ns,
            measured_cold_ns=measured_cold,
            measured_hit_ns=measured_hit,
            hits=hits,
            skips=skips,
            deopts=deopts,
            budget_ok=budget_ok,
        )
        if decision["admit"]:
            total += cold_ns
            traced = True
            measured_cold = cold_ns
            admit_at = invocation
            decisions.append("TRACE")
        elif decision["bootstrap"]:
            total += cold_ns
            traced = True
            measured_cold = cold_ns
            spent += charge
            bootstrap_at = invocation
            decisions.append("BOOTSTRAP")
        else:
            total += direct_ns
            skips += 1
            if first_refusal_gate is None:
                first_refusal_gate = decision["gate"]
            decisions.append("SKIP" + decision["gate"])

    always = cold_ns + (reps - 1) * hit_ns
    never = reps * direct_ns
    return {
        "policy_ms": round(total / 1e6, 4),
        "always_ms": round(always / 1e6, 4),
        "never_ms": round(never / 1e6, 4),
        "saving_vs_always_ms": round((always - total) / 1e6, 4),
        "saving_vs_never_ms": round((never - total) / 1e6, 4),
        "admit_at": admit_at,
        "bootstrap_at": bootstrap_at,
        "abandon_at": abandon_at,
        "abandon_reason": abandon_reason,
        "first_refusal_gate": first_refusal_gate,
        "exploration_spent_ms": round(spent / 1e6, 4),
        "decisions": decisions,
    }


def simulate_historical(row: dict, rule_fn) -> dict:
    """The revision-1 simulation, unchanged, so its numbers stay reproducible."""
    timing = row["timing"]
    direct = timing["direct"]["median_ns"] / 1e6
    cold = timing["cold"]["median_ns"] / 1e6
    hit = timing["warm"]["median_ns"] / 1e6
    reps = int(timing["reps"])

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


def local_evaluation() -> dict:
    calibration = json.loads((EVIDENCE / "host_calibration.json").read_text())
    rows = []
    for row in calibration["rows"]:
        direct = row["direct_ms"] * 1e6
        cold = row["cold_ms"] * 1e6
        hit = row["hit_ms"] * 1e6
        result = simulate_local(direct, cold, hit)
        without = simulate_local(direct, cold, hit, abandon=False)
        rows.append(
            {
                "workload": row["workload"],
                "direct_ms": row["direct_ms"],
                "cold_ms": row["cold_ms"],
                "hit_ms": row["hit_ms"],
                "premium_ms": row["premium_ms"],
                "policy_without_abandonment_ms": without["policy_ms"],
                **result,
            }
        )
    totals = {
        "rows": len(rows),
        "admitted": sum(1 for row in rows if row["admit_at"] is not None),
        "bootstrapped": sum(1 for row in rows if row["bootstrap_at"] is not None),
        "policy_ms": round(sum(row["policy_ms"] for row in rows), 4),
        "always_ms": round(sum(row["always_ms"] for row in rows), 4),
        "never_ms": round(sum(row["never_ms"] for row in rows), 4),
        "exploration_spent_ms": round(sum(row["exploration_spent_ms"] for row in rows), 4),
        "abandoned": sum(1 for row in rows if row["abandon_at"] is not None),
        "policy_without_abandonment_ms": round(
            sum(row["policy_without_abandonment_ms"] for row in rows), 4
        ),
    }
    totals["saving_vs_always_ms"] = round(totals["always_ms"] - totals["policy_ms"], 4)
    totals["saving_vs_never_ms"] = round(totals["never_ms"] - totals["policy_ms"], 4)
    return {"reps": REPS, "rows": rows, "totals": totals}


def historical_evaluation() -> dict:
    document = json.loads(ARTIFACT.read_text())
    rows = [
        row for row in document["workloads"] if (row.get("timing") or {}).get("status") == "measured"
    ]
    rows.sort(key=lambda row: (row["workload_id"], str(row["timing"].get("policy"))))

    results = []
    late_results = []
    for index, row in enumerate(rows):
        timing = row["timing"]
        sim = simulate_historical(row, decide_b2_fit)
        late = simulate_historical(row, decide_late_horizon)
        late_results.append(
            {
                "index": index,
                "workload_id": row["workload_id"],
                "late_admit_at": late["admit_at"],
                "late_policy_ms": late["sim_policy_ms"],
                "late_saving_vs_never_ms": round(
                    timing["reps"] * timing["direct"]["median_ns"] / 1e6 - late["sim_policy_ms"], 4
                ),
                "late_saving_vs_always_ms": round(late["always_ms"] - late["sim_policy_ms"], 4),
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
    return {
        "rows": results,
        "totals": {
            "rows": len(results),
            "admitted": sum(1 for row in results if row["admit_at"] is not None),
            "policy_ms": round(policy_total, 4),
            "always_ms": round(always_total, 4),
            "never_ms": round(never_total, 4),
            "saving_vs_always_ms": round(always_total - policy_total, 4),
            "saving_vs_never_ms": round(never_total - policy_total, 4),
        },
        "rejected_variant_late_horizon": late_results,
    }


def main() -> int:
    local = local_evaluation()
    historical = historical_evaluation()

    print("Part A — this host's measured matrix, local rule, %d invocations per identity\n" % local["reps"])
    print("| workload | D ms | C ms | H ms | first decision | admit at | bootstrap at | policy ms | always ms | never ms | saving vs always | abandon at |")
    print("| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for row in local["rows"]:
        first = row["decisions"][1] if len(row["decisions"]) > 1 else "-"
        print(
            f"| {row['workload']} | {row['direct_ms']:.2f} | {row['cold_ms']:.2f} | {row['hit_ms']:.2f} | "
            f"{first} | {row['admit_at'] or '-'} | {row['bootstrap_at'] or '-'} | {row['policy_ms']:.2f} | "
            f"{row['always_ms']:.2f} | {row['never_ms']:.2f} | {row['saving_vs_always_ms']:+.2f} | "
            f"{row['abandon_at'] or '-'} |"
        )
    totals = local["totals"]
    print()
    print(
        f"local totals: rule {totals['policy_ms']:.2f} ms | always {totals['always_ms']:.2f} ms | "
        f"never {totals['never_ms']:.2f} ms"
    )
    print(
        f"local net saving of the rule vs always: {totals['saving_vs_always_ms']:+.2f} ms "
        f"| vs never: {totals['saving_vs_never_ms']:+.2f} ms | exploration spent {totals['exploration_spent_ms']:.2f} ms"
    )
    print(
        f"records abandoned after measurement: {totals['abandoned']}; without abandonment the rule "
        f"would total {totals['policy_without_abandonment_ms']:.2f} ms "
        f"({totals['policy_without_abandonment_ms'] - totals['policy_ms']:+.2f} ms)"
    )
    threshold = HOST_HIT_CEILING_NS + 2.5 * HOST_PREMIUM_CEILING_NS
    print(
        f"ceilings: hit {HOST_HIT_CEILING_NS / 1e6:.3f} ms, premium {HOST_PREMIUM_CEILING_NS / 1e6:.3f} ms; "
        f"an identity with no measurement is admitted only above D = {threshold / 1e6:.3f} ms"
    )

    print("\nPart B — revision-1 historical benchmark (host A rows, imported fit), kept for the record\n")
    print("| # | workload | D ms | C ms | H ms | reps | first decision | admit at | policy ms | always ms | saving vs always |")
    print("| ---: | --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |")
    for row in historical["rows"]:
        first = row["decisions"][1] if len(row["decisions"]) > 1 else "-"
        print(
            f"| {row['index']} | {row['workload_id']} | {row['direct_ms']:.2f} | {row['cold_ms']:.2f} | "
            f"{row['hit_ms']:.2f} | {row['reps']} | {first} | {row['admit_at'] or '-'} | "
            f"{row['sim_policy_ms']:.2f} | {row['always_ms']:.2f} | {row['saving_vs_always_ms']:+.2f} |"
        )
    totals = historical["totals"]
    print()
    print(
        f"historical totals: rule {totals['policy_ms']:.2f} ms | always {totals['always_ms']:.2f} ms | "
        f"never {totals['never_ms']:.2f} ms"
    )
    print(f"historical net saving of the rule vs always: {totals['saving_vs_always_ms']:+.2f} ms")

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "offline_eval.json").write_text(
        json.dumps(
            {
                "local": {
                    "rule": {
                        "hit_ceiling_ms": HOST_HIT_CEILING_NS / 1e6,
                        "premium_ceiling_ms": HOST_PREMIUM_CEILING_NS / 1e6,
                        "prior_alpha": 0.5,
                        "wrong_cost_margin": 0.25,
                        "horizon": "one reuse",
                        "bootstrap_budget_ms": BOOTSTRAP_BUDGET_NS / 1e6,
                        "admit_threshold_ms": round(
                            (HOST_HIT_CEILING_NS + 2.5 * HOST_PREMIUM_CEILING_NS) / 1e6, 4
                        ),
                    },
                    **local,
                },
                "historical_b2": historical,
            },
            indent=2,
        )
        + "\n"
    )
    print(f"\nwrote {EVIDENCE / 'offline_eval.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
