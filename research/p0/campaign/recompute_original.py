#!/usr/bin/env python3
"""Recompute the committed version-1 campaign records under the corrected verdict rules.

This does not execute anything and does not rewrite `raw/results.jsonl`, `raw/summary.json` or
`raw/environment.json`. It reads the 109 committed records, derives the independent fields the
version-1 harness conflated, and publishes the corrected accounting to
`raw/recomputed-original/recomputed.json`.

The point of the exercise is the seventh counterexample: the version-1 harness let a failed warm
control take precedence over a decision-stage divergence, so `PROC-08` (Reused, 20/20 guards,
restored 0644 against a fresh 0600) was filed as `control_failed`.
"""
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import p0_harness as harness  # noqa: E402

RESULTS = HERE / "raw" / "results.jsonl"
MATRIX = HERE / "matrix.json"
OUT = HERE / "raw" / "recomputed-original"


def decision_result(summary):
    if summary.get("kind") == "Reused":
        return "hit"
    if summary.get("cache_decision") == "Deoptimized":
        return "deoptimized"
    if summary.get("cache_decision") == "Ineligible":
        return "refused"
    if summary.get("kind") == "Executed":
        return "miss"
    return "unknown"


def main():
    matrix = json.loads(MATRIX.read_text())
    cases = {case["id"]: case for case in matrix["cases"]}
    records = [json.loads(line) for line in RESULTS.read_text().splitlines() if line.strip()]

    counts = {}
    recount = []
    transitions = []
    for record in records:
        identifier = record["id"]
        case = cases[identifier]
        decision = decision_result(record["runs"]["decision"])
        warm = decision_result(record["runs"]["warm"])
        diverged = bool(record.get("differences"))
        mtime_only = bool(record.get("mtime_differences")) and not diverged
        planted = case.get("control") == "planted_mismatch"
        hit = decision == "hit"

        if hit and diverged:
            outcome = "false_hit_boundary" if planted else "false_hit"
        elif hit and mtime_only:
            outcome = "matching_hit_mtime_boundary"
        elif hit:
            outcome = "matching_hit"
        elif diverged:
            outcome = "executed_divergence"
        else:
            outcome = "no_hit"

        counts["cases"] = counts.get("cases", 0) + 1
        bucket = {
            "matching_hit": "hits_matching_core",
            "matching_hit_mtime_boundary": "hits_matching_with_restored_mtime_difference",
            "false_hit": "false_hits_supported",
            "false_hit_boundary": "false_hits_planted_control",
            "no_hit": f"no_hit_{decision}",
            "executed_divergence": "executed_divergence",
        }[outcome]
        counts[bucket] = counts.get(bucket, 0) + 1
        if warm != "hit":
            counts["warm_control_failed"] = counts.get("warm_control_failed", 0) + 1
            if hit:
                counts["warm_control_failed_but_decision_hit"] = (
                    counts.get("warm_control_failed_but_decision_hit", 0) + 1
                )
            if outcome in ("false_hit", "false_hit_boundary"):
                counts["false_hits_concealed_by_control_precedence"] = (
                    counts.get("false_hits_concealed_by_control_precedence", 0) + 1
                )

        if record.get("verdict") != outcome and not (
            record.get("verdict") == "control_failed" and outcome != "control_failed"
        ):
            pass
        if record.get("verdict") in ("control_failed", "unsupported") and hit:
            transitions.append({
                "id": identifier,
                "v1_verdict": record.get("verdict"),
                "corrected_outcome": outcome,
                "decision": decision,
                "diverged": diverged,
            })

        recount.append({
            "id": identifier,
            "family": record["family"],
            "control": case.get("control"),
            "v1_verdict": record.get("verdict"),
            "decision_result": decision,
            "warm_result": warm,
            "diverged": diverged,
            "mtime_only": mtime_only,
            "corrected_outcome": outcome,
        })

    # Prediction accounting, using the declared v1 predictions and an explicit mapping.
    prediction_rows = []
    mapping_note = (
        "prediction HIT <=> decision-stage reuse; DEOPT <=> cache_decision Deoptimized; "
        "MISS <=> any no-hit outcome (identity miss or refusal)"
    )
    for record in records:
        case = cases[record["id"]]
        prediction = case.get("prediction")
        if not isinstance(prediction, dict):
            prediction_rows.append({
                "id": record["id"], "interpretable": False,
                "reason": "v1 prediction field is prose (see RENAME-11)",
            })
            continue
        runs = {"warm": {"summary": record["runs"]["warm"]},
                "decision": {"summary": record["runs"]["decision"]}}
        # v1 stored differences as {"stdout"|"stderr"|"exit"|"manifest": ...}. The manifest
        # map is exactly the shape the v2 comparator produces, so reuse it for the mode check.
        differences = record.get("differences") or {}
        observation = {
            "status": "differs" if differences else "matches",
            "state": {"differences": differences.get("manifest") or {}},
            "restored_mtime_candidates": [],
        }
        evaluated = harness.evaluate_prediction(case, runs, observation)
        prediction_rows.append({
            "id": record["id"],
            "interpretable": True,
            "declared": prediction,
            "satisfied": evaluated["satisfied"],
            "deviations": evaluated["deviations"],
        })

    interpretable = [row for row in prediction_rows if row["interpretable"]]
    deviations = [row for row in interpretable if not row["satisfied"]]
    by_stage = {"warm": [], "decision": [], "observation": []}
    for row in deviations:
        for stage in by_stage:
            if any(item.startswith(stage) for item in row["deviations"]):
                by_stage[stage].append(row["id"])
    any_stage = sorted({identifier for identifiers in by_stage.values() for identifier in identifiers})
    document = {
        "source": {
            "results": "raw/results.jsonl",
            "results_sha256": harness.sha256_file(RESULTS),
            "matrix": "matrix.json",
            "matrix_sha256": harness.sha256_file(MATRIX),
            "records": len(records),
        },
        "corrected_counts": dict(sorted(counts.items())),
        "verdict_transitions": transitions,
        "per_case": recount,
        "prediction_accounting": {
            "mapping": mapping_note,
            "interpretable_predictions": len(interpretable),
            "uninterpretable_predictions": len(prediction_rows) - len(interpretable),
            "deviations": deviations,
            "rows_with_any_deviation": len(any_stage),
            "by_stage": {stage: {"count": len(ids), "ids": ids}
                         for stage, ids in by_stage.items()},
        },
    }
    OUT.mkdir(parents=True, exist_ok=True)
    harness.dump_json(OUT / "recomputed.json", document)

    print(json.dumps(document["corrected_counts"], indent=2, sort_keys=True))
    print("transitions:", json.dumps(transitions, indent=1))
    print(f"prediction deviations: {len(deviations)} of {len(interpretable)} interpretable")
    for row in deviations:
        print(f"  {row['id']}: {'; '.join(row['deviations'])}")
    print(f"wrote {OUT / 'recomputed.json'}")


if __name__ == "__main__":
    main()
