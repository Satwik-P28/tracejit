#!/usr/bin/env python3
"""Recompute the committed amended campaigns under the version-3 rules, without executing.

The corrected rules change three things that can be decided from the stored records alone:

* reconstruction validity now treats unknown content as partial (review R2-1);
* timestamp differences are classified as output boundary, measurement-induced or unexplained
  (review R2-2), using the paths the decision demonstrably wrote;
* control satisfaction separates demonstrated invalidation from non-reuse without a warm hit, and
  verified from unverified positive hits (review R2-3).

Hardlink *topology* cannot be compared from these records: the version-2 manifest stored alias
counts, not inode groups. That limitation is recorded per run and the fresh campaigns (run-c,
run-d) carry the topology-comparable manifest.

Nothing is re-executed and no historical file is modified.
"""
import argparse
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import p0_harness as harness  # noqa: E402

NAMED_CASES = ("RENAME-11", "FD-04", "ORDER-04", "RESTORE-06", "RESTORE-10", "CANDIDATE-06")


def load_cases():
    return {case["id"]: case for case in json.loads((HERE / "matrix_v2.json").read_text())["cases"]}


def recompute_record(record, case):
    stored = record["verdict"]
    written = harness.modified_paths(record["pre_decision_state"], record["cached_workspace"])
    oracle_written = harness.modified_paths(record["reconstructed_state"],
                                             record["oracle_workspace"])
    state = harness.compare_states(record["cached_workspace"], record["oracle_workspace"])
    observation = harness.compare_observations(
        {}, {}, written | oracle_written, state=state,
        streams_differ=bool(record["observation"]["stream_differences"]),
    )
    verdict = harness.classify(case, record["runs"], observation, stored["equivalence"],
                               record.get("equivalence_scope", "native"))
    prediction = harness.evaluate_prediction(case, record["runs"], observation,
                                             record.get("equivalence_scope", "native"))
    case_status = harness.reconstruction_status(stored["equivalence"])
    updated = dict(record)
    updated.update({
        "verdict": verdict,
        "prediction": prediction,
        "case_status": case_status,
        "observation_recomputed": observation,
        "written_paths": sorted(written | oracle_written),
    })
    return updated, observation, prediction


def topology_blind_spots(record):
    """Paths whose alias topology could not be compared in a version-2 manifest."""
    aliases = set()
    for manifest in (record["cached_workspace"], record["oracle_workspace"]):
        for relative, entry in manifest.items():
            if (entry.get("links_in_workspace") or 1) > 1 or (entry.get("nlink") or 1) > 1:
                aliases.add(relative)
    return aliases


def recompute_run(path, cases):
    records = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    updated = []
    changes = {"case_status": [], "control_status": [], "outcome": []}
    named = {}
    blind_spot_records = {}
    for record in records:
        case = cases[record["id"]]
        new, observation, prediction = recompute_record(record, case)
        updated.append(new)
        if new["case_status"] != record["case_status"]:
            changes["case_status"].append({
                "id": record["id"], "stored": record["case_status"],
                "recomputed": new["case_status"],
                "unverified_content": observation["unverified_content"],
            })
        old_satisfied = record["prediction"].get("control_satisfied")
        new_control = (prediction.get("control_status"), prediction.get("control_satisfied"))
        if old_satisfied != new_control[1]:
            changes["control_status"].append({
                "id": record["id"], "stored_satisfied": old_satisfied,
                "recomputed": list(new_control),
            })
        if new["verdict"]["outcome"] != record["verdict"]["outcome"]:
            changes["outcome"].append({
                "id": record["id"], "stored": record["verdict"]["outcome"],
                "recomputed": new["verdict"]["outcome"],
            })
        if record["id"] in NAMED_CASES:
            named[record["id"]] = {
                "outcome": new["verdict"]["outcome"],
                "full_equality": observation["full_equality"],
                "output_timestamp_differences": observation["output_timestamp_differences"],
                "measurement_induced_atime_differences":
                    observation["measurement_induced_atime_differences"],
                "unexplained_timestamp_differences":
                    observation["unexplained_timestamp_differences"],
                "written_paths": new["written_paths"],
            }
        aliases = topology_blind_spots(record)
        if aliases:
            blind_spot_records[record["id"]] = sorted(aliases)

    hits = [record for record in updated
            if record["case_status"] == "valid" and record["verdict"]["decision_result"] == "hit"]
    buckets = {}
    for record in hits:
        buckets.setdefault(record["verdict"]["observational_equality"], []).append(record["id"])
    counts = harness.aggregate(updated)
    document = {
        "source": str(path.relative_to(HERE)),
        "source_sha256": harness.sha256_file(path),
        "records": len(records),
        "counts": counts,
        "hits_by_full_equality": {key: sorted(value) for key, value in sorted(buckets.items())},
        "hits_with_output_timestamp_differences": sorted(
            record["id"] for record in hits
            if record["observation_recomputed"]["output_timestamp_differences"]),
        "hits_with_unexplained_timestamp_differences": sorted(
            record["id"] for record in hits
            if record["observation_recomputed"]["unexplained_timestamp_differences"]),
        "reconstruction_status_changes": changes["case_status"],
        "control_status_changes": changes["control_status"],
        "outcome_changes": changes["outcome"],
        "named_cases": named,
        "hardlink_topology_not_comparable": {
            "reason": "version-2 manifests stored alias counts, not inode groups",
            "records_with_aliases": len(blind_spot_records),
            "cases": blind_spot_records,
        },
    }
    return document, updated


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default=str(HERE / "raw" / "recomputed-amended"))
    arguments = parser.parse_args()
    out_dir = pathlib.Path(arguments.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cases = load_cases()

    summaries = {}
    for name in ("run-a", "run-b"):
        document, _ = recompute_run(HERE / "raw" / name / "results.jsonl", cases)
        harness.dump_json(out_dir / f"{name}.json", document)
        summaries[name] = document

    reference = summaries["run-a"]["counts"]
    print(json.dumps(reference, indent=1, sort_keys=True))
    print("run-a/run-b counts equal:",
          summaries["run-a"]["counts"] == summaries["run-b"]["counts"])
    for name, document in summaries.items():
        print(f"{name}: reconstruction changes {document['reconstruction_status_changes']}")
        print(f"{name}: control changes {len(document['control_status_changes'])}"
              f", outcome changes {document['outcome_changes']}")
        print(f"{name}: hits by equality {document['hits_by_full_equality']}")
        print(f"{name}: output-timestamp hits {document['hits_with_output_timestamp_differences']}")
        print(f"{name}: unexplained-timestamp hits "
              f"{document['hits_with_unexplained_timestamp_differences']}")
        for case, detail in document["named_cases"].items():
            print(f"  {case}: {detail['full_equality']} written={detail['written_paths']} "
                  f"output_ts={list(detail['output_timestamp_differences'])} "
                  f"atime_only={list(detail['measurement_induced_atime_differences'])} "
                  f"unexplained={list(detail['unexplained_timestamp_differences'])}")


if __name__ == "__main__":
    main()
