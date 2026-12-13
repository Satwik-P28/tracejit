#!/usr/bin/env python3
"""TJ-EXP-001: break-even pass rate from recorded timings.

p* = V / (M - R) with V the recorded guard-validation median, R the rest of the
recorded hit (H - V) and M the recorded miss cost (direct, or traced if the
harness recorded one). No timing is invented: every input comes from a committed
file, and a missing input is reported as missing.
"""

import argparse
import json
import sys


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--warm", required=True)
    ap.add_argument("--benchmark", required=True)
    ap.add_argument("--record-baseline", default=None)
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
    with open(args.out, "w") as fh:
        json.dump(out, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    sys.exit(main())
