#!/usr/bin/env python3
"""Recompute the committed campaigns under the R3 control-population rules, without executing.

Reviews R3-1 and R3-2 change accounting only, and every input needed is stored in the committed
records:

* control populations are split into fully verified and partially reconstructed cases, so the
  verified aggregate never contains a partial case;
* a controlled-execution hit whose observation the native oracle cannot certify is reported as
  `positive_hit_unverified_equivalence`, not `verified_positive_hit`.

Campaigns C and D are re-summarised from `raw/run-c|d/results.jsonl`; campaigns A and B are
recomputed exactly as `recompute_amended.py` does (their version-2 manifests cannot compare
hardlink topology). Nothing is re-executed and no historical file is modified: the output goes to
`raw/recomputed-r3/`.
"""
import argparse
import collections
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import p0_harness as harness  # noqa: E402
import recompute_amended  # noqa: E402


def load_cases():
    return {case["id"]: case for case in json.loads((HERE / "matrix_v2.json").read_text())["cases"]}


def load_records(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def recompute_stored(record, case):
    """C/D: the observation and validity are already recorded; only accounting is recomputed."""
    prediction = harness.evaluate_prediction(case, record["runs"], record["observation"],
                                             record.get("equivalence_scope", "native"))
    updated = dict(record)
    updated["prediction"] = prediction
    updated["case_status"] = harness.reconstruction_status(record["verdict"]["equivalence"])
    return updated


def summarise(source, stored, updated, topology_comparable):
    hits = [record for record in updated
            if record["case_status"] == "valid" and record["verdict"]["decision_result"] == "hit"]
    buckets = collections.defaultdict(list)
    for record in hits:
        buckets[record["verdict"]["observational_equality"]].append(record["id"])
    control_changes = [
        {"id": before["id"],
         "stored": (before["prediction"] or {}).get("control_status"),
         "recomputed": after["prediction"]["control_status"]}
        for before, after in zip(stored, updated)
        if ((before["prediction"] or {}).get("control_status") is not None
            and (before["prediction"] or {}).get("control_status")
            != after["prediction"]["control_status"])
    ]
    stored_absent = sum(1 for before in stored
                        if (before["prediction"] or {}).get("control_status") is None)
    populations = harness.control_accounting(updated)
    return {
        "source": str(source.relative_to(HERE)),
        "source_sha256": harness.sha256_file(source),
        "records": len(updated),
        "reconstruction_status": dict(collections.Counter(
            record["case_status"] for record in updated)),
        "counts": harness.aggregate(updated),
        "control_populations": populations,
        "control_status_changes": control_changes,
        "records_without_stored_control_status": stored_absent,
        "hits_by_full_equality": {key: sorted(value) for key, value in sorted(buckets.items())},
        "hardlink_topology_comparable": topology_comparable,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default=str(HERE / "raw" / "recomputed-r3"))
    arguments = parser.parse_args()
    out_dir = pathlib.Path(arguments.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cases = load_cases()

    documents = {}
    for name in ("run-c", "run-d"):
        path = HERE / "raw" / name / "results.jsonl"
        stored = load_records(path)
        updated = [recompute_stored(record, cases[record["id"]]) for record in stored]
        document = summarise(path, stored, updated, topology_comparable=True)
        harness.dump_json(out_dir / f"{name}.json", document)
        documents[name] = document

    for name in ("run-a", "run-b"):
        path = HERE / "raw" / name / "results.jsonl"
        stored = load_records(path)
        updated = [recompute_amended.recompute_record(record, cases[record["id"]])[0]
                   for record in stored]
        document = summarise(path, stored, updated, topology_comparable=False)
        harness.dump_json(out_dir / f"{name}.json", document)
        documents[name] = document

    for name, document in documents.items():
        populations = document["control_populations"]
        verified, partial = populations["verified"], populations["partial"]
        print(f"{name}: records={document['records']} "
              f"status={document['reconstruction_status']}")
        print(f"  verified positive hits: native {verified['native_core_matching_positive_hits']}"
              f", controlled-unverified {verified['controlled_hits_unverified_equivalence']}"
              f", failed {verified['positive_hit_failures']}")
        print(f"  verified invalidations: demonstrated {verified['demonstrated_invalidations']}"
              f"/{verified['forced_invalidation_cases']}"
              f", without warm hit {verified['non_reuse_without_warm_hit']}")
        print(f"  partial invalidations: demonstrated {partial['demonstrated_invalidations']}"
              f"/{partial['forced_invalidation_cases']}")
        print(f"  observed invalidation transitions (all populations): "
              f"{populations['observed_invalidation_transitions']}")
        print(f"  control status changes: {document['control_status_changes']}")
    print("run-c/run-d populations equal:",
          documents["run-c"]["control_populations"] == documents["run-d"]["control_populations"])
    print("run-a/run-b populations equal:",
          documents["run-a"]["control_populations"] == documents["run-b"]["control_populations"])


if __name__ == "__main__":
    main()
