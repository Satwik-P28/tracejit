#!/usr/bin/env python3
"""Compare the four admission policies per host, then across hosts, for TJ-ADMIT-002.

Frozen with `PROTOCOL.md`. Reads the per-host JSON files written by `measure_host.py` and applies,
unchanged, the rule in `research/tj-admit-001/admission_rule.py`. Two calibrations are used:

* `borrowed` — the constants shipped in the rule, derived from host A's committed TJ-ADMIT-001 runs.
  This is the current adaptive rule.
* `local` — ceilings recomputed from this host's own calibration rows by the same method as
  `calibrate_host.py::ceilings`.

Policy totals are per round from that round's measured D, C and H, so every arm answers the same
question on the same data. The real `--admission adaptive` arm is measured too, and its decisions are
printed beside the borrowed simulation's decisions.

Usage:

    python3 research/tj-admit-002/analyze.py evidence/host-a.json evidence/host-b.json ...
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


def costs(row: dict, round_index: int) -> dict:
    round_arm = row["rounds"][round_index]
    direct = statistics.median(item["wall_ns"] for item in round_arm["native"]["invocations"])
    cold = round_arm["always"]["invocations"][0]["wall_ns"]
    hits = [item["wall_ns"] for item in round_arm["always"]["invocations"][1:]]
    return {"direct_ns": direct, "cold_ns": cold, "hit_ns": statistics.median(hits)}


def ceilings_from(rows: list[dict]) -> dict:
    """Same method as calibrate_host.py::ceilings, over this host's own calibration rows."""
    per_row = []
    for row in rows:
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
                "hit": statistics.median(hits),
                "direct": statistics.median(directs),
                "cold": statistics.median(colds),
            }
        )
    hit_ns = max(row["hit"] for row in per_row)
    premium_ns = max(0.0, max(row["cold"] - row["direct"] for row in per_row))
    hit_min_ns = min(row["hit"] for row in per_row)
    return {"hit_ns": hit_ns, "premium_ns": premium_ns, "hit_min_ns": hit_min_ns}


def with_ceilings(ceilings: dict):
    admission_rule.HOST_HIT_CEILING_NS = float(ceilings["hit_ns"])
    admission_rule.HOST_PREMIUM_CEILING_NS = float(ceilings["premium_ns"])
    admission_rule.HOST_HIT_MIN_NS = float(ceilings["hit_min_ns"])


def simulated_totals(row: dict, ceilings: dict) -> dict:
    with_ceilings(ceilings)
    totals, decisions = [], []
    for index in range(len(row["rounds"])):
        cost = costs(row, index)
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


def analyse_host(payload: dict, borrowed: dict) -> dict:
    local = ceilings_from(payload["calibration"])
    workloads = []
    for row in payload["holdout"]:
        native = real_totals(row, "native")
        always = real_totals(row, "always")
        adaptive_real = real_totals(row, "adaptive")
        borrowed_sim = simulated_totals(row, borrowed)
        local_sim = simulated_totals(row, local)
        workloads.append(
            {
                "workload": row["workload"],
                "native": native,
                "always": always,
                "adaptive_real": adaptive_real,
                "adaptive_borrowed": borrowed_sim,
                "adaptive_local": local_sim,
                "verdict": {
                    "always": classify(always["median_ms"], native["median_ms"]),
                    "adaptive_real": classify(adaptive_real["median_ms"], native["median_ms"]),
                    "adaptive_borrowed": classify(borrowed_sim["median_ms"], native["median_ms"]),
                    "adaptive_local": classify(local_sim["median_ms"], native["median_ms"]),
                },
                "saving_vs_native_pct": {
                    "always": round((native["median_ms"] - always["median_ms"]) / native["median_ms"] * 100, 2),
                    "adaptive_real": round(
                        (native["median_ms"] - adaptive_real["median_ms"]) / native["median_ms"] * 100, 2
                    ),
                    "adaptive_borrowed": round(
                        (native["median_ms"] - borrowed_sim["median_ms"]) / native["median_ms"] * 100, 2
                    ),
                    "adaptive_local": round(
                        (native["median_ms"] - local_sim["median_ms"]) / native["median_ms"] * 100, 2
                    ),
                },
            }
        )
    local_wins = sum(1 for row in workloads if row["verdict"]["adaptive_local"] == "win")
    local_losses = sum(1 for row in workloads if row["verdict"]["adaptive_local"] == "loss")
    local_not_worse = sum(
        1
        for row in workloads
        if row["adaptive_local"]["median_ms"] <= row["adaptive_borrowed"]["median_ms"]
    )
    return {
        "role": payload["role"],
        "host": payload["host"],
        "tracejit_sha256": payload["tracejit_sha256"],
        "git_commit": payload["git_commit"],
        "cost_unit": payload["cost_unit"],
        "ceilings_local": local,
        "ceilings_borrowed": borrowed,
        "workloads": workloads,
        "summary": {
            "local_wins": local_wins,
            "local_losses": local_losses,
            "local_not_worse_than_borrowed": local_not_worse,
            "correctness_failures": len(payload["failures"]),
        },
        "failures": payload["failures"],
    }


def cross_host(hosts: list[dict]) -> dict:
    names = [row["workload"] for row in hosts[0]["workloads"]]
    agreement = {}
    for name in names:
        signs = {}
        for host in hosts:
            row = next(item for item in host["workloads"] if item["workload"] == name)
            signs[host["role"]] = row["saving_vs_native_pct"]["adaptive_local"]
        same = all((value > 0) == (list(signs.values())[0] > 0) for value in signs.values())
        agreement[name] = {"delta_pct": signs, "same_sign": same}
    agreeing = sum(1 for value in agreement.values() if value["same_sign"])
    reproducing = [
        host
        for host in hosts
        if host["summary"]["correctness_failures"] == 0
        and host["summary"]["local_losses"] == 0
        and host["summary"]["local_not_worse_than_borrowed"] >= 4
    ]
    return {
        "per_workload": agreement,
        "same_sign_workloads": agreeing,
        "workloads": len(names),
        "hosts_meeting_frozen_criteria": [host["role"] for host in reproducing],
        "reproduces": len(reproducing) == len(hosts) and agreeing >= 4,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("hosts", nargs="+")
    parser.add_argument("--out", default="research/tj-admit-002/evidence/analysis.json")
    args = parser.parse_args()
    borrowed = {
        "hit_ns": admission_rule.HOST_HIT_CEILING_NS,
        "premium_ns": admission_rule.HOST_PREMIUM_CEILING_NS,
        "hit_min_ns": admission_rule.HOST_HIT_MIN_NS,
        "source": "committed host-A constants in research/tj-admit-001/admission_rule.py",
    }
    payloads = [json.loads(Path(path).read_text()) for path in args.hosts]
    hosts = [analyse_host(payload, borrowed) for payload in payloads]
    result = {
        "study": "TJ-ADMIT-002",
        "reps": REPS,
        "aggregation": "per-round sum of 5 invocations; median of 3 rounds; interval = min..max of the rounds",
        "thresholds": {"win": WIN, "loss": LOSS},
        "borrowed_ceilings": borrowed,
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
              f"{local['premium_ns'] / 1e6:.3f} ms, hit min {local['hit_min_ns'] / 1e6:.3f} ms")
        print(f"  {'workload':15} {'native':>9} {'always':>9} {'a-borrow':>9} {'a-local':>9} "
              f"{'real':>9}  {'local save %':>12}")
        for row in host["workloads"]:
            print(f"  {row['workload']:15} {row['native']['median_ms']:9.1f} "
                  f"{row['always']['median_ms']:9.1f} {row['adaptive_borrowed']['median_ms']:9.1f} "
                  f"{row['adaptive_local']['median_ms']:9.1f} {row['adaptive_real']['median_ms']:9.1f} "
                  f"{row['saving_vs_native_pct']['adaptive_local']:12.1f}")
        print(f"  summary: {host['summary']}")
    print(f"\ncross-host: {json.dumps(result['cross_host'], indent=2)}")
    print(f"\nwrote {args.out}")
    return 1 if any(host["failures"] for host in hosts) else 0


if __name__ == "__main__":
    raise SystemExit(main())
