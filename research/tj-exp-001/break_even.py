#!/usr/bin/env python3
"""TJ-EXP-001: break-even pass rate from recorded timings.

p* = V / (M - R) with V the recorded guard-validation median, R the rest of the
recorded hit (H - V) and M the recorded miss cost (direct, or traced if the
harness recorded one). No timing is invented: every input comes from a committed
file, and a missing input is reported as missing.
"""

import argparse
import json
import os
import sys


def per_workload_rows(phase_dir):
    """p* per workload from the phase-AA raw session records.

    Every input is a recorded median from one committed file per (workload, contract):
    V = guard_validation + guard_recheck, H = warm median, R = H - V,
    M = direct median (Auto declines) and M = cold median (traced miss, Admission::Always).
    """
    import glob

    rows = []
    for path in sorted(glob.glob(os.path.join(phase_dir, "*__compiler-runtime-v1.json"))):
        d = json.load(open(path))
        timing = d.get("timing") or {}
        stages = (timing.get("cost_model") or {}).get("stages_ns") or {}
        warm = (timing.get("warm") or {}).get("median_ns")
        direct = (timing.get("direct") or {}).get("median_ns")
        cold = (timing.get("cold") or {}).get("median_ns")
        if not warm or "guard_validation_ns" not in stages:
            continue
        V = (stages["guard_validation_ns"] + stages.get("guard_recheck_ns", 0)) / 1e6
        H = warm / 1e6
        R = H - V
        row = {
            "workload": d.get("workload_id") or os.path.basename(path),
            "file": path,
            "V_ms": V,
            "H_ms": H,
            "R_ms": R,
            "restore_ms": stages.get("cas_restore_ns", 0) / 1e6,
            "restore_share_of_hit": (
                stages.get("cas_restore_ns", 0) / warm if warm else None
            ),
            "direct_ms": (direct / 1e6) if direct else None,
            "cold_ms": (cold / 1e6) if cold else None,
        }
        for label, M in (("auto", row["direct_ms"]), ("always", row["cold_ms"])):
            if M is None:
                row[f"p_star_{label}"] = None
                continue
            denom = M - R
            row[f"p_star_{label}"] = (V / denom) if denom > 0 else None
            row[f"admissible_{label}"] = bool(denom > 0 and V / denom < 1.0)
        rows.append(row)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--warm", required=True)
    ap.add_argument("--benchmark", required=True)
    ap.add_argument("--record-baseline", default=None)
    ap.add_argument("--phase-dir", default=None)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    warm = json.load(open(args.warm))
    bench = json.load(open(args.benchmark))

    phases = warm.get("phases_ms_median") or {}
    V = phases.get("guard_validation_ns")
    restore = phases.get("cas_restore_ns")
    hit = warm.get("warm_wall_ms_median")

    baseline_ns = (bench.get("baseline") or {}).get("median_ns")
    cached_ns = (bench.get("cached") or {}).get("median_ns")
    M_direct = baseline_ns / 1e6 if baseline_ns else None
    H = cached_ns / 1e6 if cached_ns else None
    R = (H - V) if (H is not None and V is not None) else None

    rows = []
    if M_direct is not None and V is not None and R is not None:
        denom = M_direct - R
        rows.append(
            {
                "workload": " ".join(bench.get("command") or ["<unknown>"]),
                "M_ms": M_direct,
                "M_source": "baseline.median_ns of " + args.benchmark,
                "V_ms": V,
                "R_ms": R,
                "H_ms": H,
                "denominator_ms": denom,
                "p_star": (V / denom) if denom > 0 else None,
                "admissible": denom > 0 and V / denom < 1.0,
                "V_plus_R_vs_M": (V + R) - M_direct,
            }
        )

    record_baseline = None
    if args.record_baseline:
        if args.record_baseline.endswith(".gz"):
            import gzip

            rec = json.loads(gzip.open(args.record_baseline, "rb").read())
        else:
            rec = json.load(open(args.record_baseline))
        record_baseline = {
            "record": args.record_baseline,
            "baseline_runtime_ns": rec.get("baseline_runtime_ns"),
            "baseline_ms": (rec.get("baseline_runtime_ns") or 0) / 1e6,
            "has_hit_timing": False,
            "note": "the record stores the direct runtime only; no hit or validation timing",
        }

    out = {
        "protocol": "research/tj-exp-001-protocol.md",
        "formula": "p* = V / (M - R), R = H - V; a workload admits H1 only if 0 <= p* < 1",
        "warm_hit": {
            "file": args.warm,
            "n": warm.get("n"),
            "warm_wall_ms_median": hit,
            "guard_validation_ms": V,
            "cas_restore_ms": restore,
            "record_decode_ms": phases.get("record_decode_ns"),
            "sqlite_query_ms": phases.get("sqlite_query_ns"),
        },
        "benchmark": {
            "file": args.benchmark,
            "command": bench.get("command"),
            "baseline_median_ms": M_direct,
            "cached_median_ms": H,
        },
        "rows": rows,
        "record_baseline": record_baseline,
        "per_workload": (per_workload_rows(args.phase_dir) if args.phase_dir else []),
        "missing_inputs": [
            name
            for name, value in (
                ("V (guard_validation_ns)", V),
                ("H (cached median)", H),
                ("M (baseline median)", M_direct),
            )
            if value is None
        ],
    }
    rows_pw = out["per_workload"]
    if rows_pw:
        out["per_workload_summary"] = {
            "workloads": len(rows_pw),
            "admissible_auto": sum(1 for r in rows_pw if r.get("admissible_auto")),
            "admissible_always": sum(1 for r in rows_pw if r.get("admissible_always")),
            "p_star_auto_below_1": sum(
                1 for r in rows_pw if r.get("p_star_auto") is not None and r["p_star_auto"] < 1
            ),
            "p_star_always_below_1": sum(
                1 for r in rows_pw if r.get("p_star_always") is not None and r["p_star_always"] < 1
            ),
            "restore_ms_ge_5": sorted(
                ({"workload": r["workload"], "restore_ms": r["restore_ms"]} for r in rows_pw),
                key=lambda x: -x["restore_ms"],
            )[:5],
        }

    with open(args.out, "w") as fh:
        json.dump(out, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print(json.dumps({k: v for k, v in out.items() if k != "per_workload"}, indent=2))
    if rows_pw:
        for r in rows_pw:
            print(
                f"{r['workload']}: V={r['V_ms']:.2f} H={r['H_ms']:.2f} R={r['R_ms']:.2f} "
                f"M_direct={r['direct_ms']:.2f} M_cold={r['cold_ms']:.2f} "
                f"p_auto={r.get('p_star_auto')} p_always={r.get('p_star_always')} "
                f"restore={r['restore_ms']:.2f}"
            )


if __name__ == "__main__":
    sys.exit(main())
