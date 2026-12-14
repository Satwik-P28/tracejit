#!/usr/bin/env python3
"""Fit and grade a host-independent repayment predictor for TJ-COST-001.

Frozen with `PROTOCOL.md`. Labels come from the samples already measured in TJ-ADMIT-001 and
TJ-ADMIT-002: for one 5-invocation window,

    R = (C + 4 H) / (5 D)

with D, C and H taken in one unit per row, so the ratio is unit-free. The label is `repays` iff
R < 1, which is the frozen cut. Features are the structural quantities in `evidence/features.json`.

PROTOCOL §1 fixes the ratio but not the unit nor which sample is D, so three defensible
constructions of the label are graded side by side:

    child-runtime-adaptive-D  unit child runtime, D = adaptive invocation 0  (the first record)
    wall-adaptive-D           unit wall clock,    D = adaptive invocation 0
    wall-native-D             unit wall clock,    D = median of the five native runs

`wall-native-D` is primary, because it is the construction TJ-ADMIT-002 froze for its own primary
result (wall clock, D = median of the five native runs). See REPORT §1 and PROTOCOL §10.

The model is ordinary least squares of log R on log1p of each feature, with one intercept and no
host term, fitted on the training hosts only. It is evaluated on whole held-out hosts, in the three
rotations fixed in PROTOCOL §4.

Writes research/tj-cost-001/evidence/analysis.json.
"""

from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = Path(__file__).resolve().parent / "evidence"
TJ1 = ROOT / "research/tj-admit-001/evidence"
TJ2 = ROOT / "research/tj-admit-002/evidence"
FEATURES = [
    ("input_bytes", "dependency volume: bytes of the regular files the command reads"),
    ("output_bytes", "output size: stdout, stderr and declared output files"),
    ("tracing_events", "number of recorded effects: reads + writes + controls"),
    ("restore_files", "restoration work: number of pieces a hit must restore"),
]
REUSED = ("MISS", "HIT", "Executed", "Reused")
GATE_ROW_ACCURACY = 0.75
GATE_WORKLOADS_FROZEN = "4 of 5"
GATE_WORKLOAD_FRACTION = 0.8

CONSTRUCTIONS = [
    {
        "name": "child-runtime-adaptive-D",
        "unit": "child runtime (runtime_ns)",
        "direct_cost": "adaptive invocation 0",
        "primary": False,
        "note": (
            "The construction published in the first version of this record. Child runtime is the "
            "unit TJ-ADMIT-002 records as A1, its post-hoc amendment, so this is not that study's "
            "primary unit."
        ),
    },
    {
        "name": "wall-adaptive-D",
        "unit": "wall clock (wall_ns, process startup included)",
        "direct_cost": "adaptive invocation 0",
        "primary": False,
        "note": "Same direct sample as the first construction, in the wall-clock unit.",
    },
    {
        "name": "wall-native-D",
        "unit": "wall clock (wall_ns, process startup included)",
        "direct_cost": "median of the five native invocations in the same round",
        "primary": True,
        "note": (
            "Primary. TJ-ADMIT-002's frozen primary unit is wall clock and its D is the median of "
            "the five native runs, so this is the only construction named by a frozen definition."
        ),
    },
]


def tj2_rows(construction: dict) -> tuple[list[dict], list[dict]]:
    unit = "runtime_ns" if construction["unit"].startswith("child") else "wall_ns"
    rows, dropped = [], []
    for role in ("host-a", "host-b", "host-c"):
        payload = json.loads((TJ2 / f"{role}.json").read_text())
        for group in ("holdout", "calibration"):
            for row in payload[group]:
                for index, round_arm in enumerate(row["rounds"]):
                    always = round_arm["always"]["invocations"]
                    adaptive = round_arm["adaptive"]["invocations"]
                    native = round_arm["native"]["invocations"]
                    blocked = [item for item in always if item["decision"] not in REUSED]
                    if blocked:
                        dropped.append(
                            {
                                "source": "tj-admit-002",
                                "host": role,
                                "group": group,
                                "workload": f"tj2:{row['workload']}",
                                "round": index,
                                "decision": blocked[0]["decision"],
                                "reason": blocked[0].get("reason", ""),
                                "reasons": sorted({item.get("reason", "") for item in blocked}),
                            }
                        )
                        continue
                    if construction["direct_cost"].startswith("median of the five native"):
                        direct = statistics.median(item["wall_ns"] for item in native)
                    else:
                        direct = adaptive[0][unit]
                    cold = always[0][unit]
                    hits = [item[unit] for item in always[1:]]
                    if not direct or not cold or not hits:
                        continue
                    rows.append(
                        {
                            "source": "tj-admit-002",
                            "host": role,
                            "workload": f"tj2:{row['workload']}",
                            "round": index,
                            "unit": construction["unit"],
                            "construction": construction["name"],
                            "D_ms": direct / 1e6,
                            "C_ms": cold / 1e6,
                            "H_ms": statistics.median(hits) / 1e6,
                        }
                    )
    return rows, dropped


def tj1_calibration_rows() -> list[dict]:
    rows = []
    for name in ("host_calibration.json", "host_calibration_remeasure.json", "host_calibration_r3.json"):
        payload = json.loads((TJ1 / name).read_text())
        for row in payload["rows"]:
            rows.append(
                {
                    "source": "tj-admit-001 calibration",
                    "host": "host-a",
                    "workload": f"tj1cal:{row['workload']}",
                    "round": name,
                    "unit": "child runtime (raw_*_ms), fixed for this study",
                    "construction": "not varied",
                    "D_ms": statistics.median(row["raw_direct_ms"]),
                    "C_ms": statistics.median(row["raw_cold_ms"]),
                    "H_ms": statistics.median(row["raw_hits_ms"]),
                }
            )
    return rows


def tj1_e2e_rows() -> list[dict]:
    payload = json.loads((TJ1 / "e2e.json").read_text())
    rows = []
    for row in payload["workloads"]:
        for index, round_arm in enumerate(row["rounds"]):
            native = [item["wall_ms"] for item in round_arm["native"]["invocations"]]
            always = round_arm["always"]["invocations"]
            rows.append(
                {
                    "source": "tj-admit-001 e2e",
                    "host": "host-a",
                    "workload": f"tj1e2e:{row['workload']}",
                    "round": index,
                    "unit": "wall clock (wall_ms), fixed for this study",
                    "construction": "not varied",
                    "D_ms": statistics.median(native),
                    "C_ms": always[0]["wall_ms"],
                    "H_ms": statistics.median(item["wall_ms"] for item in always[1:]),
                }
            )
    return rows


def solve(matrix: list[list[float]], vector: list[float]) -> list[float]:
    n = len(vector)
    a = [row[:] + [vector[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(a[r][col]))
        if abs(a[pivot][col]) < 1e-12:
            raise SystemExit("singular design matrix")
        a[col], a[pivot] = a[pivot], a[col]
        for r in range(n):
            if r == col:
                continue
            factor = a[r][col] / a[col][col]
            for c in range(col, n + 1):
                a[r][c] -= factor * a[col][c]
    return [a[i][n] / a[i][i] for i in range(n)]


def design(features: dict) -> list[float]:
    return [1.0] + [math.log1p(features[key]) for key, _ in FEATURES]


def fit(rows: list[dict]) -> list[float]:
    xs = [design(row["features"]) for row in rows]
    ys = [math.log(row["R"]) for row in rows]
    k = len(xs[0])
    xtx = [[sum(x[i] * x[j] for x in xs) for j in range(k)] for i in range(k)]
    xty = [sum(x[i] * y for x, y in zip(xs, ys)) for i in range(k)]
    return solve(xtx, xty)


def predict(beta: list[float], features: dict) -> float:
    x = design(features)
    return math.exp(sum(b * v for b, v in zip(beta, x)))


def gate(result: dict) -> dict:
    """Apply the frozen gate, and show both readings of its workload term.

    PROTOCOL §7 says "workload agreement is at least 4 of 5". The held-out splits here hold 9, 6
    and 19 workloads, so the literal count and a fraction of 4/5 disagree. Both are printed, and
    every rotation is graded under both; neither reading is chosen after seeing a result.
    """
    accuracy = result["row_accuracy"]
    agreed = result["workload_agreement"]
    workloads = result["workloads"]
    row_ok = accuracy >= GATE_ROW_ACCURACY
    literal = agreed >= 4
    fraction = agreed / workloads >= GATE_WORKLOAD_FRACTION
    return {
        "row_accuracy_at_least_0_75": row_ok,
        "workload_literal_at_least_4": literal,
        "workload_fraction_at_least_0_8": fraction,
        "passes_both_literal_reading": row_ok and literal,
        "passes_both_fraction_reading": row_ok and fraction,
        "workloads_visited": workloads,
        "frozen_denominator": GATE_WORKLOADS_FROZEN,
    }


def grade(train: list[dict], test: list[dict], label: str) -> dict:
    beta = fit(train)
    for row in test:
        row["predicted_R"] = predict(beta, row["features"])
        row["predicted"] = row["predicted_R"] < 1.0
        row["measured"] = row["R"] < 1.0
        row["correct"] = row["predicted"] == row["measured"]
    correct = sum(1 for row in test if row["correct"])
    by_workload = {}
    for row in test:
        by_workload.setdefault(row["workload"], []).append(row)
    workload_rows = []
    for workload, group in by_workload.items():
        measured = statistics.median(1 if row["measured"] else 0 for row in group) >= 0.5
        predicted = statistics.median(1 if row["predicted"] else 0 for row in group) >= 0.5
        workload_rows.append(
            {
                "workload": workload,
                "host": group[0]["host"],
                "rounds": len(group),
                "measured": measured,
                "predicted": predicted,
                "correct": measured == predicted,
            }
        )
    result = {
        "rotation": label,
        "train_rows": len(train),
        "test_rows": len(test),
        "beta": dict(zip(["intercept"] + [key for key, _ in FEATURES], beta)),
        "row_agreement": correct,
        "row_accuracy": round(correct / len(test), 4),
        "false_repays": sum(1 for row in test if row["predicted"] and not row["measured"]),
        "false_refusals": sum(1 for row in test if row["measured"] and not row["predicted"]),
        "workload_denominator": len(workload_rows),
        "workload_rows": workload_rows,
        "workload_agreement": sum(1 for row in workload_rows if row["correct"]),
        "workloads": len(workload_rows),
        "failures": [
            {
                "workload": row["workload"],
                "host": row["host"],
                "round": str(row["round"]),
                "measured_R": round(row["R"], 3),
                "predicted_R": round(row["predicted_R"], 3),
            }
            for row in test
            if not row["correct"]
        ],
    }
    result["gates"] = gate(result)
    return result


ROTATIONS = [
    ("fit without host-c: train host-a + host-b, test host-c", {"host-a", "host-b"}, {"host-c"}),
    ("fit without host-b: train host-a + host-c, test host-b", {"host-a", "host-c"}, {"host-b"}),
    ("fit without host-a: train host-b + host-c, test host-a", {"host-b", "host-c"}, {"host-a"}),
]


def build(construction: dict, features: dict) -> tuple[dict, list[dict]]:
    tj2, dropped = tj2_rows(construction)
    rows = tj2 + tj1_calibration_rows() + tj1_e2e_rows()
    kept = []
    for row in rows:
        feature = features.get(row["workload"])
        if feature is None:
            raise SystemExit(f"no features for {row['workload']}")
        row = dict(row)
        row["R"] = (row["C_ms"] + 4.0 * row["H_ms"]) / (5.0 * row["D_ms"])
        row["features"] = feature
        kept.append(row)
    hosts = sorted({row["host"] for row in kept})
    results = []
    for label, train_hosts, test_hosts in ROTATIONS:
        train = [row for row in kept if row["host"] in train_hosts]
        test = [row for row in kept if row["host"] in test_hosts]
        results.append(grade(train, [dict(row) for row in test], label))
    grouped = {}
    for row in kept:
        grouped.setdefault((row["host"], row["workload"]), []).append(row["R"])
    stability = []
    for (host, workload), values in sorted(grouped.items()):
        move = max(values) / min(values) if min(values) > 0 else float("inf")
        if len(values) > 1 and move >= 2.0:
            stability.append(
                {
                    "host": host,
                    "workload": workload,
                    "rounds": len(values),
                    "min_R": round(min(values), 3),
                    "max_R": round(max(values), 3),
                    "move": round(move, 2),
                }
            )
    payload = {
        "name": construction["name"],
        "unit": construction["unit"],
        "direct_cost": construction["direct_cost"],
        "primary": construction["primary"],
        "note": construction["note"],
        "hosts": hosts,
        "rows": len(kept),
        "tj2_rows": len(tj2),
        "rotations": results,
        "unstable_same_host": stability,
        "rows_detail": [
            {
                "source": row["source"],
                "host": row["host"],
                "workload": row["workload"],
                "round": str(row["round"]),
                "unit": row["unit"],
                "construction": row["construction"],
                "D_ms": round(row["D_ms"], 3),
                "C_ms": round(row["C_ms"], 3),
                "H_ms": round(row["H_ms"], 3),
                "R": round(row["R"], 3),
                "repays": row["R"] < 1.0,
            }
            for row in kept
        ],
    }
    return payload, dropped


def main() -> int:
    features_payload = json.loads((EVIDENCE / "features.json").read_text())
    features = {row["workload"]: row for row in features_payload["rows"]}
    constructions = []
    dropped = None
    for construction in CONSTRUCTIONS:
        payload, this_dropped = build(construction, features)
        if dropped is None:
            dropped = this_dropped
        elif this_dropped != dropped:
            raise SystemExit("the dropped-row list changed between constructions")
        constructions.append(payload)
    primary = next(item for item in constructions if item["primary"])
    payload = {
        "study": "TJ-COST-001",
        "label": "R = (C + 4H) / (5 D), repays iff R < 1 (frozen)",
        "row_accounting": {
            "tj2_candidate": 81,
            "tj2_dropped": len(dropped),
            "tj2_kept": 81 - len(dropped),
            "tj1_rows": 30,
            "total": primary["rows"],
            "arithmetic": f"81 - {len(dropped)} + 30 = {81 - len(dropped) + 30}",
        },
        "dropped_rows": dropped,
        "primary_construction": primary["name"],
        "primary_choice": (
            "PROTOCOL §1 fixes R but names no unit and no sample for D, so this study has no frozen "
            "choice of its own. wall-native-D is primary because it is the only construction that a "
            "frozen definition names: TJ-ADMIT-002 measured wall clock as its primary unit and "
            "defined D as the median of the five native runs."
        ),
        "gate_note": (
            "PROTOCOL §7 fixes '4 of 5 workloads' against splits of 9, 6 and 19 workloads. The "
            "literal count and a 4/5 fraction disagree; both are graded and both are printed, and "
            "no reading is chosen after a result. PROTOCOL §10 records the change a future freeze "
            "needs."
        ),
        "features": [{"name": key, "meaning": meaning} for key, meaning in FEATURES],
        "constructions": constructions,
        "dropped_rows_note": (
            "Every dropped row is listed above with the decision that blocked it. Nine rows are "
            "dropped: three host-b workloads, three rounds each, all Ineligible on permission "
            "completeness in the always arm."
        ),
    }
    (EVIDENCE / "analysis.json").write_text(json.dumps(payload, indent=2) + "\n")

    print(f"candidate rows 111; dropped {len(dropped)}; kept {primary['rows']}")
    for item in dropped:
        print(f"  drop {item['host']} {item['workload']} round {item['round']} {item['decision']}")
    for construction in constructions:
        print(f"\n=== {construction['name']} ({construction['unit']}, D = {construction['direct_cost']})"
              f"{' [primary]' if construction['primary'] else ''}")
        for result in construction["rotations"]:
            gates = result["gates"]
            print(f"  {result['rotation']}")
            print(f"    rows {result['test_rows']} agreement {result['row_agreement']} "
                  f"({result['row_accuracy'] * 100:.1f} %), workload agreement "
                  f"{result['workload_agreement']}/{result['workloads']} "
                  f"({result['workload_agreement'] / result['workloads'] * 100:.1f} %)")
            print(f"    false repays {result['false_repays']}, false refusals {result['false_refusals']}")
            print(f"    literal gate row {gates['row_accuracy_at_least_0_75']} workload "
                  f"{gates['workload_literal_at_least_4']} -> both {gates['passes_both_literal_reading']}")
            print(f"    fraction gate row {gates['row_accuracy_at_least_0_75']} workload "
                  f"{gates['workload_fraction_at_least_0_8']} -> both "
                  f"{gates['passes_both_fraction_reading']}")
    print(f"\nunstable same-host rows in the primary construction: {len(primary['unstable_same_host'])}")
    for item in primary["unstable_same_host"]:
        print(f"  {item['host']} {item['workload']:22} R {item['min_R']} -> {item['max_R']} ({item['move']}x)")
    print(f"\nwrote {EVIDENCE / 'analysis.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
