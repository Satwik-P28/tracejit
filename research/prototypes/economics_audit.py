"""Phase 15 audit of the Phase 14 economic model.

The Phase 14 report quoted a "break-even survival probability" of 0.957 for maximum flow against a
reported hit rate of 0.938, which reads as a contradiction: the mechanism was described as
economically indefensible yet measured 6.5x faster than the warm start. This script recomputes every
quantity from the stored artifacts, identifies the formula error, and separates the remaining
modelling error from population and accounting differences.

Run: python3 research/prototypes/economics_audit.py
"""

from __future__ import annotations

import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / "research" / "evidence"
OUT = ROOT / "research" / "evidence15"


def load(name: str) -> dict:
    return json.loads((EVIDENCE / name).read_text())


def main() -> None:
    economics = load("economics.json")
    holdout = load("holdout.json")
    summary = load("summary.json")
    scaling = load("scaling.json")

    # Population hit rate used by the Phase 14 model: passes B and C only.
    pilot_hits = 0
    pilot_total = 0
    for key, bucket in summary.items():
        family = key.split("/")[0]
        if family in ("shortest_path", "max_flow", "topk"):
            pass
    # The model used the ratio oracle_valid/trials over passes B and C, which is what
    # economics["p_survival"] already stores; recover it from the same summary buckets.
    for key, bucket in summary.items():
        family = key.split("/")[0]
        bucket_p = bucket["oracle_valid"] / max(1, bucket["trials"])
        if family == "max_flow":
            pilot_hits += bucket["oracle_valid"]
            pilot_total += bucket["trials"]

    families = {
        "shortest_path": "shortest_path",
        "max_flow": "max_flow",
        "topk": "topk",
    }

    audit = {}
    for family, key in families.items():
        model = economics[family]
        n = model["recompute_ms"]
        h = model["delta_verify_ms"]
        failed = model["failed_attempt_ms"]
        # The Phase 14 code: breakeven_p = (n - h) / (failed - h), and failed = h + n.
        reported = (n - h) / (failed - h)
        # The model's own cost is  p*h + (1-p)*(h+n) = h + (1-p)*n.  Setting it equal to the
        # recompute cost n gives the true break-even p = h/n.
        correct = h / n
        speedup_at_p = n / (h + (1 - model["p_survival"]) * n)

        agg = holdout["aggregate"].get(f"{family}/delta")
        measured_mean = None
        measured_total = None
        if agg is not None:
            sessions = [
                s
                for s in holdout["sessions"]
                if s["family"] == family and s["policy"] == "delta"
            ]
            measured_mean = statistics.mean(s["per_query_ms"] for s in sessions)
            measured_total = sum(s["total_ms"] for s in sessions)

        # Population and accounting decomposition for max flow, the only family with a warm start.
        detail = {}
        if family == "max_flow" and agg is not None:
            p_pilot = model["p_survival"]
            p_holdout = agg["hit_rate"]
            construction = n  # one full solve amortised over a 20-query session
            predicted_pilot = h + (1 - p_pilot) * n + construction / 20
            predicted_holdout = h + (1 - p_holdout) * n + construction / 20
            predicted_holdout_no_construction = h + (1 - p_holdout) * n
            detail = {
                "p_pilot": p_pilot,
                "p_holdout": p_holdout,
                "pilot_predicted_per_query_ms": predicted_pilot,
                "holdout_predicted_per_query_ms_charged_construction": predicted_holdout,
                "holdout_predicted_no_construction": predicted_holdout_no_construction,
                "holdout_measured_mean_per_query_ms": measured_mean,
                "handset_model_error_ms": predicted_holdout - (measured_mean or 0.0),
                "construction_share_of_model_ms": construction / 20,
                "pilot_n": model["n"],
                "pilot_recompute_ms": n,
                "holdout_recompute_ms": holdout["aggregate"]["max_flow/recompute"][
                    "median_per_query_ms"
                ],
                "holdout_warm_start_ms": holdout["aggregate"]["max_flow/dynamic"][
                    "median_per_query_ms"
                ],
                "holdout_speedup_vs_warm_start": holdout["aggregate"]["max_flow/dynamic"][
                    "median_per_query_ms"
                ]
                / (measured_mean or 1.0),
                "holdout_speedup_vs_recompute": holdout["aggregate"]["max_flow/recompute"][
                    "median_per_query_ms"
                ]
                / (measured_mean or 1.0),
            }

        audit[family] = {
            "reported_breakeven_p": reported,
            "reported_equals_one_minus_h_over_n": abs(reported - (1 - correct)) < 1e-12,
            "correct_breakeven_p": correct,
            "hit_rate_used_by_model": model["p_survival"],
            "holdout_hit_rate": None if agg is None else agg["hit_rate"],
            "nominal_speedup_vs_recompute_at_model_p": speedup_at_p,
            "holdout_measured_mean_per_query_ms": measured_mean,
            "holdout_total_ms": measured_total,
            "detail": detail,
        }

    verdict = {
        "primary_cause": "formula inversion: (N-H)/(M-H) with M=H+N equals 1-H/N, the complement of the break-even p*=H/N",
        "secondary_cause": "the model charges certificate construction over 20 queries while the holdout session times exclude the initial solve",
        "tertiary_cause": "pilot population (n=82, single-arc mutations, pass B/C) differs from the holdout population (n=60, session mutations); recompute cost differs by 1.44x",
        "mathematical_inconsistency": False,
        "reading": "hit rate 0.938 clears the true threshold 0.043 by 21.6x; the reported 0.957 is the probability at which the certificate would STOP winning, not the probability it needs",
    }

    OUT.mkdir(parents=True, exist_ok=True)
    payload = {"families": audit, "verdict": verdict}
    (OUT / "economics_audit.json").write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    print(json.dumps(payload, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
