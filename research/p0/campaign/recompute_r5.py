#!/usr/bin/env python3
"""Recompute the Revision 5 campaign's control accounting from its stored records.

Executes nothing and does not rewrite the committed `results.jsonl`, `summary.json` or
`environment.json`. It reads the 111 records the campaign committed, recomputes the control
populations with the audited convention in `p0_harness.control_accounting` (verified and partial
reconstructions kept apart), and writes `raw/revision5/control-accounting.json`.

It also compares the recomputed populations with the ones the campaign summary recorded, so the
summary cannot silently drift from the records it claims to aggregate. The point is the review
requirement (Revision 5, correction 3): the original PR #78 acceptance evidence is the 111-record
amended campaign, and its control accounting has to be recomputed from the new execution
records rather than carried over from the 109-record version 1 records.
"""
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import p0_harness as harness  # noqa: E402

REVISION5 = HERE / "raw" / "revision5"
RESULTS = REVISION5 / "campaign" / "results.jsonl"
SUMMARY = REVISION5 / "campaign" / "summary.json"
ENVIRONMENT = REVISION5 / "campaign" / "environment.json"
MATRIX = HERE / "matrix_v2.json"
OUT = REVISION5 / "control-accounting.json"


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
    summary = json.loads(SUMMARY.read_text())
    environment = json.loads(ENVIRONMENT.read_text())

    populations = harness.control_accounting(records)
    rows = []
    for record in records:
        identifier = record["id"]
        case = cases[identifier]
        control_status = (record.get("prediction") or {}).get("control_status")
        rows.append({
            "id": identifier,
            "family": record["family"],
            "control": case.get("control"),
            "control_status": control_status,
            "case_status": record["case_status"],
            "population": "verified" if record["case_status"] == "valid" else "partial",
            "decision": decision_result(record["runs"]["decision"]["summary"]),
            "warm": decision_result(record["runs"]["warm"]["summary"]),
            "outcome": record["verdict"]["outcome"],
            "diverged": bool(record.get("differences")),
        })

    recorded = summary["control_populations"]
    mismatches = []
    for population in ("verified", "partial"):
        for key, value in populations[population].items():
            if recorded[population].get(key) != value:
                mismatches.append({
                    "population": population,
                    "key": key,
                    "summary": recorded[population].get(key),
                    "recomputed": value,
                })
    if recorded["observed_invalidation_transitions"] != populations["observed_invalidation_transitions"]:
        mismatches.append({
            "population": "observed_invalidation_transitions",
            "summary": recorded["observed_invalidation_transitions"],
            "recomputed": populations["observed_invalidation_transitions"],
        })

    document = {
        "source": {
            "results": "raw/revision5/campaign/results.jsonl",
            "results_sha256": harness.sha256_file(RESULTS),
            "summary": "raw/revision5/campaign/summary.json",
            "summary_sha256": harness.sha256_file(SUMMARY),
            "environment": "raw/revision5/campaign/environment.json",
            "environment_sha256": harness.sha256_file(ENVIRONMENT),
            "matrix": "matrix_v2.json",
            "matrix_sha256": harness.sha256_file(MATRIX),
            "records": len(records),
            "repo_head": environment.get("repo_head"),
            "tracejit_sha256": environment.get("tracejit_sha256"),
        },
        "convention": (
            "verified population = records whose reconstruction is fully verified; partial = the "
            "rest. A demonstrated invalidation is a warm hit followed by decision-stage non-reuse "
            "inside those populations; observed_invalidation_transitions counts both populations "
            "and is not the verified-control count. Controlled-execution positive hits are kept "
            "apart from native core-matching positives."
        ),
        "populations": populations,
        "summary_matches_recomputation": not mismatches,
        "mismatches": mismatches,
        "per_case": rows,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    harness.dump_json(OUT, document)

    print(json.dumps(populations["verified"], indent=2, sort_keys=True))
    print(json.dumps(populations["partial"], indent=2, sort_keys=True))
    print("observed invalidation transitions:", populations["observed_invalidation_transitions"])
    print("summary matches recomputation:", not mismatches)
    for mismatch in mismatches:
        print("  MISMATCH", mismatch)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
