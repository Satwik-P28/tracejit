#!/usr/bin/env python3
"""Fit and grade a host-independent repayment predictor for TJ-COST-001.

Frozen with `PROTOCOL.md`. Labels come from the samples already measured in TJ-ADMIT-001 and
TJ-ADMIT-002: for one 5-invocation window,

    R = (C + 4 H) / (5 D)

with D, C and H taken in one unit per row, so the ratio is unit-free. The label is `repays` iff
R < 1, which is the frozen cut. Features are the structural quantities in `evidence/features.json`.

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


def tj2_rows() -> list[dict]:
    rows = []
    for role in ("host-a", "host-b", "host-c"):
        payload = json.loads((TJ2 / f"{role}.json").read_text())
        for group in ("holdout", "calibration"):
            for row in payload[group]:
                for index, round_arm in enumerate(row["rounds"]):
                    always = round_arm["always"]["invocations"]
                    adaptive = round_arm["adaptive"]["invocations"]
                    if any(item["decision"] not in ("MISS", "HIT", "Executed", "Reused") for item in always):
                        continue
                    direct = adaptive[0]["runtime_ns"]
                    cold = always[0]["runtime_ns"]
                    hits = [item["runtime_ns"] for item in always[1:]]
                    if not direct or not cold or not hits:
                        continue
                    rows.append(
                        {
                            "source": "tj-admit-002",
                            "host": role,
                            "workload": f"tj2:{row['workload']}",
                            "round": index,
                            "D_ms": direct / 1e6,
                            "C_ms": cold / 1e6,
                            "H_ms": statistics.median(hits) / 1e6,
                        }
                    )
    return rows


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
            {"workload": workload, "measured": measured, "predicted": predicted, "correct": measured == predicted}
        )
    return {
        "rotation": label,
        "train_rows": len(train),
        "test_rows": len(test),
        "beta": dict(zip(["intercept"] + [key for key, _ in FEATURES], beta)),
        "row_agreement": correct,
        "row_accuracy": round(correct / len(test), 4),
        "false_repays": sum(1 for row in test if row["predicted"] and not row["measured"]),
        "false_refusals": sum(1 for row in test if row["measured"] and not row["predicted"]),
        "workload_rows": workload_rows,
        "workload_agreement": sum(1 for row in workload_rows if row["correct"]),
        "workloads": len(workload_rows),
        "failures": [
            {
                "workload": row["workload"],
                "host": row["host"],
                "measured_R": round(row["R"], 3),
                "predicted_R": round(row["predicted_R"], 3),
            }
            for row in test
            if not row["correct"]
        ],
    }


def main() -> int:
    features_payload = json.loads((EVIDENCE / "features.json").read_text())
    features = {row["workload"]: row for row in features_payload["rows"]}
    rows = tj2_rows() + tj1_calibration_rows() + tj1_e2e_rows()
    kept, dropped = [], []
    for row in rows:
        feature = features.get(row["workload"])
        if feature is None:
            dropped.append(row["workload"])
            continue
        row["R"] = (row["C_ms"] + 4.0 * row["H_ms"]) / (5.0 * row["D_ms"])
        row["features"] = feature
        kept.append(row)
    hosts = sorted({row["host"] for row in kept})
    rotations = [
        ("fit without host-c: train host-a + host-b, test host-c", {"host-a", "host-b"}, {"host-c"}),
        ("fit without host-b: train host-a + host-c, test host-b", {"host-a", "host-c"}, {"host-b"}),
        ("fit without host-a: train host-b + host-c, test host-a", {"host-b", "host-c"}, {"host-a"}),
    ]
    results = []
    for label, train_hosts, test_hosts in rotations:
        train = [row for row in kept if row["host"] in train_hosts]
        test = [row for row in kept if row["host"] in test_hosts]
        results.append(grade(train, [dict(row) for row in test], label))
    stability = []
    grouped = {}
    for row in kept:
        grouped.setdefault((row["host"], row["workload"]), []).append(row["R"])
    for (host, workload), values in sorted(grouped.items()):
        move = max(values) / min(values) if min(values) > 0 else float("inf")
        if len(values) > 1 and move >= 2.0:
            stability.append(
                {"host": host, "workload": workload, "rounds": len(values), "min_R": round(min(values), 3),
                 "max_R": round(max(values), 3), "move": round(move, 2)}
            )
    payload = {
        "study": "TJ-COST-001",
        "hosts": hosts,
        "rows": len(kept),
        "dropped_rows": sorted(set(dropped)),
        "label": "R = (C + 4H) / (5 D), repays iff R < 1 (frozen)",
        "features": [{"name": key, "meaning": meaning} for key, meaning in FEATURES],
        "rotations": results,
        "unstable_same_host": stability,
        "rows_detail": [
            {
                "source": row["source"],
                "host": row["host"],
                "workload": row["workload"],
                "round": str(row["round"]),
                "D_ms": round(row["D_ms"], 3),
                "C_ms": round(row["C_ms"], 3),
                "H_ms": round(row["H_ms"], 3),
                "R": round(row["R"], 3),
                "repays": row["R"] < 1.0,
            }
            for row in kept
        ],
    }
    (EVIDENCE / "analysis.json").write_text(json.dumps(payload, indent=2) + "\n")

    print(f"rows {len(kept)} on hosts {hosts}; dropped {sorted(set(dropped))}")
    for result in results:
        print(f"\n{result['rotation']}")
        print(f"  rows {result['test_rows']} agreement {result['row_agreement']} "
              f"({result['row_accuracy'] * 100:.1f} %), workload agreement "
              f"{result['workload_agreement']}/{result['workloads']}")
        print(f"  false repays {result['false_repays']}, false refusals {result['false_refusals']}")
        for failure in result["failures"]:
            print(f"    miss {failure['workload']:22} {failure['host']:7} measured R "
                  f"{failure['measured_R']:7.3f} predicted {failure['predicted_R']:7.3f}")
    print(f"\nunstable same-host rows (R moved >= 2x): {len(stability)}")
    for item in stability:
        print(f"  {item['host']} {item['workload']:22} R {item['min_R']} -> {item['max_R']} ({item['move']}x)")
    print(f"\nwrote {EVIDENCE / 'analysis.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
