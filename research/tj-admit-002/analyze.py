#!/usr/bin/env python3
"""Compare the four admission policies per host, then across hosts, for TJ-ADMIT-002.

All four arms use one aggregation, the one PROTOCOL.md §5 defines: for each round,
native = 5 D, always = C + 4 H, and both adaptive arms come from the same rule applied to the same
D, C and H. A workload's value is the median of the three round values, with min–max as the interval.
A row whose `always` arm never reused is reported as not measured and is excluded from every count.

Two calibrations of the rule are used:

* `borrowed` — the constants shipped in the rule, derived from host A's TJ-ADMIT-001 runs.
* `local` — ceilings recomputed from this host's own calibration rows by the method of
  `calibrate_host.py::ceilings`. Calibration rows that never reused are excluded, and the result is
  reported both with and without them.

The measured `--admission adaptive` binary is kept as a diagnostic in its own wall-clock unit; it is
not one of the four arms.

`--unit runtime` repeats everything in the product's own unit (child runtime, startup excluded) and is
the post-hoc A1 check, never the primary result.

Usage:

    python3 research/tj-admit-002/analyze.py evidence/host-a.json evidence/host-b.json evidence/host-c.json
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "research/tj-admit-001"))

import admission_rule  # noqa: E402
from evaluate_rule import simulate_local  # noqa: E402

REPS = 5
WIN = 0.95
LOSS = 1.05


def costs(row: dict, round_index: int, unit: str = "wall") -> dict:
    round_arm = row["rounds"][round_index]
    if unit == "wall":
        direct = statistics.median(item["wall_ns"] for item in round_arm["native"]["invocations"])
        cold = round_arm["always"]["invocations"][0]["wall_ns"]
        hits = [item["wall_ns"] for item in round_arm["always"]["invocations"][1:]]
    else:
        direct = round_arm["adaptive"]["invocations"][0]["runtime_ns"]
        cold = round_arm["always"]["invocations"][0]["runtime_ns"]
        hits = [item["runtime_ns"] for item in round_arm["always"]["invocations"][1:]]
    return {"direct_ns": direct, "cold_ns": cold, "hit_ns": statistics.median(hits)}


def not_measured(row: dict) -> str | None:
    """Why this row is not a measurement, or None when every round reused."""
    for index, round_arm in enumerate(row["rounds"]):
        invocations = round_arm["always"]["invocations"]
        if invocations[0]["decision"] not in ("MISS", "Executed"):
            return (
                f"round {index} cold decision {invocations[0]['decision']}: "
                + (invocations[0].get("reason") or "")
            )
        for item in invocations[1:]:
            if item["decision"] not in ("HIT", "Reused"):
                return f"round {index} decision {item['decision']}: " + (item.get("reason") or "")
    return None


def ceilings_from(rows: list[dict], skip: set[str] | None = None) -> dict:
    """Same method as calibrate_host.py::ceilings: pooled per-row medians of H, C and D."""
    skip = skip or set()
    per_row = []
    for row in rows:
        if row["workload"] in skip:
            continue
        hits = [
            item["wall_ns"]
            for round_arm in row["rounds"]
            for item in round_arm["always"]["invocations"][1:]
        ]
        directs = [
            item["wall_ns"]
            for round_arm in row["rounds"]
            for item in round_arm["native"]["invocations"]
        ]
        colds = [round_arm["always"]["invocations"][0]["wall_ns"] for round_arm in row["rounds"]]
        per_row.append(
            {
                "workload": row["workload"],
                "hit": statistics.median(hits),
                "direct": statistics.median(directs),
                "cold": statistics.median(colds),
            }
        )
    hit_ns = max(row["hit"] for row in per_row)
    premium_ns = max(0.0, max(row["cold"] - row["direct"] for row in per_row))
    hit_min_ns = min(row["hit"] for row in per_row)
    return {"hit_ns": hit_ns, "premium_ns": premium_ns, "hit_min_ns": hit_min_ns}


def with_ceilings(ceilings: dict, hit_min_ns: float | None = None):
    admission_rule.HOST_HIT_CEILING_NS = float(ceilings["hit_ns"])
    admission_rule.HOST_PREMIUM_CEILING_NS = float(ceilings["premium_ns"])
    admission_rule.HOST_HIT_MIN_NS = float(hit_min_ns if hit_min_ns is not None else ceilings["hit_min_ns"])


def uniform_arm(row: dict, arm: str, unit: str = "wall") -> dict:
    """native = 5 D, always = C + 4 H, both from the same per-round medians."""
    totals = []
    for index in range(len(row["rounds"])):
        cost = costs(row, index, unit)
        if arm == "native":
            totals.append(round(REPS * cost["direct_ns"] / 1e6, 3))
        else:
            totals.append(round((cost["cold_ns"] + (REPS - 1) * cost["hit_ns"]) / 1e6, 3))
    return {"median_ms": round(statistics.median(totals), 3), "totals_ms": totals}


def simulated_totals(row: dict, ceilings: dict, unit: str = "wall", hit_min_ns=None) -> dict:
    with_ceilings(ceilings, hit_min_ns)
    totals, decisions = [], []
    for index in range(len(row["rounds"])):
        cost = costs(row, index, unit)
        result = simulate_local(cost["direct_ns"], cost["cold_ns"], cost["hit_ns"])
        totals.append(result["policy_ms"])
        if index == 0:
            decisions = result["decisions"]
    return {"median_ms": round(statistics.median(totals), 3), "totals_ms": totals, "decisions": decisions}


def real_totals(row: dict, arm: str) -> dict:
    totals = [round_arm[arm]["total_ms"] for round_arm in row["rounds"]]
    decisions = [item["decision"] for item in row["rounds"][0][arm]["invocations"]]
    return {"median_ms": round(statistics.median(totals), 3), "totals_ms": totals, "decisions": decisions}


def classify(value: float, native: float) -> str:
    if value <= WIN * native:
        return "win"
    if value >= LOSS * native:
        return "loss"
    return "tie"


def analyse_host(payload: dict, borrowed: dict, unit: str = "wall", borrow_hit_min_ns=None) -> dict:
    skipped_calibration = {
        row["workload"] for row in payload["calibration"] if not_measured(row) is not None
    }
    local = ceilings_from(payload["calibration"], skipped_calibration)
    local_without_skip = ceilings_from(payload["calibration"]) if skipped_calibration else local
    workloads = []
    for row in payload["holdout"]:
        reason = not_measured(row)
        if reason:
            workloads.append({"workload": row["workload"], "verdict": "not_measured", "reason": reason})
            continue
        native = uniform_arm(row, "native", unit)
        always = uniform_arm(row, "always", unit)
        borrowed_sim = simulated_totals(row, borrowed, unit, borrow_hit_min_ns)
        local_sim = simulated_totals(row, local, unit)
        workloads.append(
            {
                "workload": row["workload"],
                "native": native,
                "always": always,
                "adaptive_borrowed": borrowed_sim,
                "adaptive_local": local_sim,
                "adaptive_real": real_totals(row, "adaptive"),
                "verdict": {
                    "always": classify(always["median_ms"], native["median_ms"]),
                    "adaptive_borrowed": classify(borrowed_sim["median_ms"], native["median_ms"]),
                    "adaptive_local": classify(local_sim["median_ms"], native["median_ms"]),
                    "adaptive_real": classify(
                        real_totals(row, "adaptive")["median_ms"], native["median_ms"]
                    ),
                },
                "delta_pct": {
                    "always": round((native["median_ms"] - always["median_ms"]) / native["median_ms"] * 100, 2),
                    "adaptive_borrowed": round(
                        (native["median_ms"] - borrowed_sim["median_ms"]) / native["median_ms"] * 100, 2
                    ),
                    "adaptive_local": round(
                        (native["median_ms"] - local_sim["median_ms"]) / native["median_ms"] * 100, 2
                    ),
                    "adaptive_real": round(
                        (native["median_ms"] - real_totals(row, "adaptive")["median_ms"])
                        / native["median_ms"]
                        * 100,
                        2,
                    ),
                },
            }
        )
    measured = [row for row in workloads if row["verdict"] != "not_measured"]
    summary = {
        "holdout_measured": len(measured),
        "holdout_not_measured": len(workloads) - len(measured),
        "local_wins": sum(1 for row in measured if row["verdict"]["adaptive_local"] == "win"),
        "local_ties": sum(1 for row in measured if row["verdict"]["adaptive_local"] == "tie"),
        "local_losses": sum(1 for row in measured if row["verdict"]["adaptive_local"] == "loss"),
        "current_wins": sum(1 for row in measured if row["verdict"]["adaptive_borrowed"] == "win"),
        "current_losses": sum(1 for row in measured if row["verdict"]["adaptive_borrowed"] == "loss"),
        "local_not_worse_than_borrowed": sum(
            1 for row in measured if row["adaptive_local"]["median_ms"] <= row["adaptive_borrowed"]["median_ms"]
        ),
        "correctness_failures": len(payload["failures"]),
    }
    summary["criterion_1_no_loss"] = summary["local_losses"] == 0
    summary["criterion_2_at_least_4_of_5"] = summary["local_not_worse_than_borrowed"] >= 4
    return {
        "role": payload["role"],
        "host": payload["host"],
        "tracejit_sha256": payload["tracejit_sha256"],
        "git_commit": payload["git_commit"],
        "cost_unit": payload["cost_unit"],
        "ceilings_local": local,
        "ceilings_local_with_skipped_calibration_rows": local_without_skip,
        "skipped_calibration_rows": sorted(skipped_calibration),
        "ceilings_borrowed": borrowed,
        "workloads": workloads,
        "summary": summary,
        "failures": payload["failures"],
    }


def cross_host(hosts: list[dict]) -> dict:
    """Criterion 3 by the frozen definition: 'win' against 'not win', per host that measured the row."""
    names = [row["workload"] for host in hosts for row in host["workloads"]]
    names = sorted(set(names))
    per_workload = {}
    for name in names:
        wins = {}
        for host in hosts:
            row = next(item for item in host["workloads"] if item["workload"] == name)
            wins[host["role"]] = None if row["verdict"] == "not_measured" else row["verdict"]["adaptive_local"]
        present = {role: value for role, value in wins.items() if value is not None}
        same = len(set(value == "win" for value in present.values())) == 1 if present else False
        per_workload[name] = {"class": wins, "same_win_status": same}
    valid = [host for host in hosts if host["summary"]["holdout_not_measured"] == 0]
    complete = 0
    complete_same = 0
    for name in names:
        classes = []
        for host in hosts:
            row = next(item for item in host["workloads"] if item["workload"] == name)
            if row["verdict"] != "not_measured":
                classes.append(row["verdict"]["adaptive_local"])
        if len(classes) == len(hosts):
            complete += 1
            if len(set(value == "win" for value in classes)) == 1:
                complete_same += 1
    all_same = complete_same
    valid_same = 0
    if valid:
        for name in names:
            classes = []
            for host in valid:
                row = next(item for item in host["workloads"] if item["workload"] == name)
                if row["verdict"] != "not_measured":
                    classes.append(row["verdict"]["adaptive_local"] == "win")
            if classes and len(set(classes)) == 1:
                valid_same += 1
    reproducing = [
        host
        for host in hosts
        if host["summary"]["correctness_failures"] == 0
        and host["summary"]["holdout_not_measured"] == 0
        and host["summary"]["criterion_1_no_loss"]
        and host["summary"]["criterion_2_at_least_4_of_5"]
    ]
    return {
        "per_workload": per_workload,
        "same_win_status_on_hosts_that_measured_every_row": {
            "agree": all_same,
            "workloads": complete,
        },
        "same_win_status_on_valid_hosts": {"agree": valid_same, "workloads": len(names)},
        "valid_hosts": [host["role"] for host in valid],
        "hosts_meeting_frozen_criteria": [host["role"] for host in reproducing],
        "criterion_3_met_on_valid_hosts": valid_same >= 4,
        "reproduces": len(reproducing) == len(hosts) and valid_same >= 4,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("hosts", nargs="+")
    parser.add_argument("--out", default="research/tj-admit-002/evidence/analysis.json")
    parser.add_argument("--unit", choices=("wall", "runtime"), default="wall")
    args = parser.parse_args()
    borrowed = {
        "hit_ns": admission_rule.HOST_HIT_CEILING_NS,
        "premium_ns": admission_rule.HOST_PREMIUM_CEILING_NS,
        "hit_min_ns": admission_rule.HOST_HIT_MIN_NS,
        "source": "committed host-A constants in research/tj-admit-001/admission_rule.py",
    }
    payloads = [json.loads(Path(path).read_text()) for path in args.hosts]
    hosts = [analyse_host(payload, borrowed, args.unit) for payload in payloads]
    sensitivity = None
    if args.unit == "wall":
        # Frozen PROTOCOL.md §4 states the borrowed hit minimum as 1,100,000 ns; the shipped rule
        # carries 919,000 ns. Report what the frozen value would change on host-a.
        frozen = {**borrowed, "hit_min_ns": 1_100_000.0}
        host_a = payloads[0]
        rows = []
        for row in host_a["holdout"]:
            if not_measured(row):
                continue
            base = simulated_totals(row, borrowed, "wall")
            alt = simulated_totals(row, frozen, "wall")
            direct_ms = [round(costs(row, index, "wall")["direct_ns"] / 1e6, 3) for index in range(len(row["rounds"]))]
            rows.append(
                {
                    "workload": row["workload"],
                    "direct_ms_per_round": direct_ms,
                    "shipped_hit_min_decisions": base["decisions"],
                    "frozen_hit_min_decisions": alt["decisions"],
                    "shipped_total_ms": base["median_ms"],
                    "frozen_total_ms": alt["median_ms"],
                    "decisions_changed": base["decisions"] != alt["decisions"],
                }
            )
        sensitivity = {
            "host": "host-a",
            "shipped_hit_min_ns": 919_000.0,
            "frozen_hit_min_ns": 1_100_000.0,
            "rows_changed": rows,
        }
    result = {
        "study": "TJ-ADMIT-002",
        "unit": "wall clock including startup" if args.unit == "wall"
        else "child runtime, startup excluded (product unit; post-hoc, see PROTOCOL §11 A1)",
        "aggregation": (
            "one aggregation for all four arms: per round, native = 5 D, always = C + 4 H, both "
            "adaptive arms from the same D, C and H; median of three rounds; interval min..max"
        ),
        "reps": REPS,
        "thresholds": {"win": WIN, "loss": LOSS},
        "borrowed_ceilings": borrowed,
        "borrowed_hit_min_sensitivity": sensitivity,
        "hosts": hosts,
        "cross_host": cross_host(hosts),
    }
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(result, indent=2) + "\n")

    print(f"borrowed ceilings: hit {borrowed['hit_ns'] / 1e6:.3f} ms, premium "
          f"{borrowed['premium_ns'] / 1e6:.3f} ms, hit min {borrowed['hit_min_ns'] / 1e6:.3f} ms")
    for host in hosts:
        local = host["ceilings_local"]
        print(f"\n{host['role']}: {host['host']['cpu_model']} / kernel {host['host']['kernel']} / "
              f"{host['host']['cpus']} cpus")
        print(f"  local ceilings: hit {local['hit_ns'] / 1e6:.3f} ms, premium "
              f"{local['premium_ns'] / 1e6:.3f} ms, hit min {local['hit_min_ns'] / 1e6:.3f} ms; "
              f"skipped calibration rows {host['skipped_calibration_rows']}")
        if host["ceilings_local"] != host["ceilings_local_with_skipped_calibration_rows"]:
            other = host["ceilings_local_with_skipped_calibration_rows"]
            print(f"  with every calibration row: hit {other['hit_ns'] / 1e6:.3f} ms, premium "
                  f"{other['premium_ns'] / 1e6:.3f} ms, hit min {other['hit_min_ns'] / 1e6:.3f} ms")
        print(f"  {'workload':15} {'native':>9} {'always':>9} {'current':>9} {'recal':>9} "
              f"{'real':>9}  {'class':>6} {'recal %':>8}")
        for row in host["workloads"]:
            if row["verdict"] == "not_measured":
                print(f"  {row['workload']:15} not measured: {row['reason'][:80]}")
                continue
            print(f"  {row['workload']:15} {row['native']['median_ms']:9.1f} "
                  f"{row['always']['median_ms']:9.1f} {row['adaptive_borrowed']['median_ms']:9.1f} "
                  f"{row['adaptive_local']['median_ms']:9.1f} {row['adaptive_real']['median_ms']:9.1f} "
                  f"{row['verdict']['adaptive_local']:>6} {row['delta_pct']['adaptive_local']:8.2f}")
        print(f"  summary: {host['summary']}")
    print(f"\ncross-host: {json.dumps(result['cross_host'], indent=2)}")
    if sensitivity:
        print(f"\nborrowed hit-min sensitivity: {json.dumps(sensitivity, indent=2)}")
    print(f"\nwrote {args.out}")
    return 1 if any(host["failures"] for host in hosts) else 0


if __name__ == "__main__":
    raise SystemExit(main())
