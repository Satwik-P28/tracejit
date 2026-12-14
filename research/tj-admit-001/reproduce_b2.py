#!/usr/bin/env python3
"""Reproduce the B2 end-to-end cost model from the committed Phase AA artifact.

B2 (research/b2-e2e-cost-model.md, commit ecdf99d) states, for the 20 timed rows of
benchmarks/results/phaseaa/results.json:

    C = 95.93 + 1.119 D  ms      (cold traced invocation, OLS, R^2 = 0.871)
    H = 38.18 + 0.048 D  ms      (warm hit,            OLS, R^2 = 0.097)
    14 of 20 rows are net losses
    gcc-noopt-compile needs n* = 128 uses to break even

This script recomputes every one of those numbers from the artifact and refuses to
continue if the artifact digest does not match the one B2 recorded.

Output: research/tj-admit-001/evidence/reproduction.json and a markdown table on stdout.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARTIFACT = ROOT / "benchmarks/results/phaseaa/results.json"
EXPECTED_SHA256 = "9fa3e85f68b4acce5a95b9d780384e584ff0dced01da2c4c63b741087a4b2773"
EVIDENCE = Path(__file__).resolve().parent / "evidence"

# B2's published fit, used only to check this script's own least squares.
B2_COLD = (95.9286, 1.1186, 0.871)
B2_HIT = (38.1779, 0.0478, 0.0966)


def ols(xs: list[float], ys: list[float]) -> tuple[float, float, float]:
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    b = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
    a = my - b * mx
    ss = sum((y - my) ** 2 for y in ys)
    res = sum((y - (a + b * x)) ** 2 for x, y in zip(xs, ys))
    return a, b, 1.0 - res / ss


def break_even(direct_ns: int, cold_ns: int, hit_ns: int) -> int | None:
    """Repeats after the cold run that a stable input needs before the cache repays.

    This is the committed harness definition (`benchmarks/realworld_v2/runner.py:989-994`):
    max(1, ceil((C - D) / (D - H))). It counts repeats *after* the cold invocation, not
    total uses. None means no repeat count repays a hit that costs at least the native run.
    """
    if not direct_ns > hit_ns:
        return None
    return max(1, math.ceil((cold_ns - direct_ns) / (direct_ns - hit_ns)))


def timed_rows() -> list[dict]:
    document = json.loads(ARTIFACT.read_text())
    rows = [
        row
        for row in document["workloads"]
        if (row.get("timing") or {}).get("status") == "measured"
    ]
    # Stable order: workload id, then the recorded policy label.
    rows.sort(key=lambda row: (row["workload_id"], str(row["timing"].get("policy"))))
    return rows


def main() -> int:
    digest = hashlib.sha256(ARTIFACT.read_bytes()).hexdigest()
    print(f"artifact sha256 {digest}")
    if digest != EXPECTED_SHA256:
        print("REFUSING: the artifact digest is not the one B2 recorded", file=sys.stderr)
        return 2

    rows = timed_rows()
    if len(rows) != 20:
        print(f"REFUSING: expected 20 timed rows, found {len(rows)}", file=sys.stderr)
        return 2

    D = [row["timing"]["direct"]["median_ns"] / 1e6 for row in rows]
    C = [row["timing"]["cold"]["median_ns"] / 1e6 for row in rows]
    H = [row["timing"]["warm"]["median_ns"] / 1e6 for row in rows]

    cold_fit = ols(D, C)
    hit_fit = ols(D, H)

    losses = sum(1 for row in rows if row["assessment"] == "loss")
    hit_cheaper = sum(1 for d, h in zip(D, H) if h < d)

    table = []
    for index, row in enumerate(rows):
        timing = row["timing"]
        n_star = break_even(
            timing["direct"]["median_ns"],
            timing["cold"]["median_ns"],
            timing["warm"]["median_ns"],
        )
        recorded = timing.get("break_even_repeats")
        table.append(
            {
                "index": index,
                "workload_id": row["workload_id"],
                "policy": timing.get("policy"),
                "assessment": row["assessment"],
                "classification": row["classification"],
                "reps": timing.get("reps"),
                "direct_ms": round(D[index], 4),
                "cold_ms": round(C[index], 4),
                "hit_ms": round(H[index], 4),
                "n_star_repeats_after_cold": n_star,
                "n_star_total_uses": None if n_star is None else n_star + 1,
                "n_star_recorded": recorded,
                "n_star_agrees": n_star == recorded,
                "repays_inside_recorded_workload": (
                    n_star is not None and n_star < (timing.get("reps") or 0)
                ),
            }
        )

    agrees = sum(1 for row in table if row["n_star_agrees"])
    checks = {
        "artifact_sha256": digest,
        "timed_rows": len(rows),
        "cold_fit": {"intercept_ms": round(cold_fit[0], 4), "slope": round(cold_fit[1], 4), "r2": round(cold_fit[2], 4)},
        "hit_fit": {"intercept_ms": round(hit_fit[0], 4), "slope": round(hit_fit[1], 4), "r2": round(hit_fit[2], 4)},
        "b2_published": {"cold": B2_COLD, "hit": B2_HIT},
        "cold_fit_matches_b2": abs(cold_fit[0] - B2_COLD[0]) < 0.01 and abs(cold_fit[1] - B2_COLD[1]) < 0.001,
        "hit_fit_matches_b2": abs(hit_fit[0] - B2_HIT[0]) < 0.01 and abs(hit_fit[1] - B2_HIT[1]) < 0.001,
        "loss_rows": losses,
        "hit_cheaper_rows": hit_cheaper,
        "n_star_agrees_with_artifact": agrees,
        "n_star_disagreements": [row["workload_id"] for row in table if not row["n_star_agrees"]],
        "gcc_noopt_n_star_repeats": table[7]["n_star_repeats_after_cold"],
        "gcc_noopt_n_star_total_uses": table[7]["n_star_total_uses"],
        "d_range_ms": [round(min(D), 4), round(max(D), 4)],
    }

    print(f"cold fit C = {cold_fit[0]:.2f} + {cold_fit[1]:.3f} D  (R2 {cold_fit[2]:.3f})")
    print(f"hit  fit H = {hit_fit[0]:.2f} + {hit_fit[1]:.3f} D  (R2 {hit_fit[2]:.3f})")
    print(f"net losses {losses} of {len(rows)}; H < D in {hit_cheaper} of {len(rows)}")
    print(f"n* agrees with the artifact's recorded break_even_repeats in {agrees} of {len(rows)}")
    print()
    print("| # | workload | D ms | C ms | H ms | n* repeats | N* uses | reps | repays | n* recorded |")
    print("| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |")
    for row in table:
        n_star = "never" if row["n_star_repeats_after_cold"] is None else row["n_star_repeats_after_cold"]
        uses = "-" if row["n_star_total_uses"] is None else row["n_star_total_uses"]
        repays = "yes" if row["repays_inside_recorded_workload"] else "no"
        recorded = "null" if row["n_star_recorded"] is None else row["n_star_recorded"]
        print(
            f"| {row['index']} | {row['workload_id']} | {row['direct_ms']:.2f} | {row['cold_ms']:.2f} | "
            f"{row['hit_ms']:.2f} | {n_star} | {uses} | {row['reps']} | {repays} | {recorded} |"
        )

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "reproduction.json").write_text(
        json.dumps({"checks": checks, "rows": table}, indent=2) + "\n"
    )
    print(f"\nwrote {EVIDENCE / 'reproduction.json'}")

    # B2's four claims, as pass/fail. Any failure means: stop and report.
    failures = []
    if not checks["cold_fit_matches_b2"]:
        failures.append("cold fit does not reproduce B2")
    if not checks["hit_fit_matches_b2"]:
        failures.append("hit fit does not reproduce B2")
    if losses != 14:
        failures.append(f"net losses {losses} != 14")
    if table[7]["n_star_repeats_after_cold"] != 128:
        failures.append(
            f"gcc-noopt n* {table[7]['n_star_repeats_after_cold']} != 128 repeats after cold"
        )
    if agrees != len(rows):
        failures.append(f"n* formula disagrees with the artifact on {checks['n_star_disagreements']}")
    if failures:
        print("\nB2 DID NOT REPRODUCE: " + "; ".join(failures), file=sys.stderr)
        return 1
    print("\nB2 REPRODUCES: all four claims hold on the committed artifact.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
