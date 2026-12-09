#!/usr/bin/env python3
"""Evidence-gate self-test (review finding R2-B4).

The decision gate must reject incomplete, stale or inconsistent artifacts. This
program loads the committed artifacts and checks that the gate accepts them,
then tampers with copies and checks that the gate rejects every tampering with
a named failed check.

It runs no native work and writes only `evidence/gate_selftest.json`.

Usage:  python3 research/tj-r001/model/gate_selftest.py --out research/tj-r001/evidence
Exit status is non-zero if any case does not behave as expected.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import perm_model as M  # noqa: E402


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="research/tj-r001/evidence")
    args = parser.parse_args()

    native_path = os.path.join(args.out, "native_sample.json")
    compiler_path = os.path.join(args.out, "compiler_evidence.json")
    native = load(native_path)
    compiler = load(compiler_path)

    states = M.all_states()
    index = {s: i for i, s in enumerate(states)}
    source_sha = M.model_source_digest()
    analysis_sha = M.analysis_digest(states)

    witness_after = [M.apply_named(M.WITNESS_A, "chmod644"), M.apply_named(M.WITNESS_B, "chmod644")]
    model_witness_differs = M.ext_observe(
        witness_after[0], M.SEQ_OPS[M.WITNESS_SEPARATOR]
    ) != M.ext_observe(witness_after[1], M.SEQ_OPS[M.WITNESS_SEPARATOR])

    cases = []

    def record_case(name, kind, gate, expect_rejection, require_check=None):
        rejected = not gate["passed"]
        named = require_check is None or require_check in gate["failed_checks"]
        cases.append(
            {
                "case": name,
                "artifact": kind,
                "expected": "reject" if expect_rejection else "accept",
                "observed": "reject" if rejected else "accept",
                "required_failed_check": require_check,
                "failed_checks": gate["failed_checks"],
                "ok": rejected == expect_rejection and named,
            }
        )

    real_native = M.verify_native(native, index, source_sha, analysis_sha, model_witness_differs)
    real_compiler = M.verify_compiler(compiler, states, source_sha, analysis_sha)
    record_case("committed native artifact", "native", real_native, False)
    record_case("committed compiler artifact", "compiler", real_compiler, False)

    def tampered_native(name, mutate, require_check=None):
        doc = copy.deepcopy(native)
        mutate(doc)
        gate = M.verify_native(doc, index, source_sha, analysis_sha, model_witness_differs)
        record_case(name, "native", gate, True, require_check)

    def tampered_compiler(name, mutate, require_check=None):
        doc = copy.deepcopy(compiler)
        mutate(doc)
        gate = M.verify_compiler(doc, states, source_sha, analysis_sha)
        record_case(name, "compiler", gate, True, require_check)

    def drop_record(doc):
        doc["records"] = doc["records"][:-1]

    def drop_middle_record(doc):
        del doc["records"][len(doc["records"]) // 2]

    def stale_version(doc):
        doc["model_version"] = "2.0.0-post-review"

    def stale_source(doc):
        doc["model_source_sha256"] = "0" * 64

    def stale_analysis(doc):
        doc["analysis_digest"] = "0" * 64

    def stale_prediction(doc):
        # Run 1 creates 0666 under umask 0000, so the recorded mode must change
        # to a value the current model does not predict.
        doc["records"][0]["model_prediction"]["final_mode"] = "0o111"

    def forged_match(doc):
        # A kernel record that disagrees with the current model, still flagged
        # as a match.
        doc["records"][0]["kernel_native"]["final_mode"] = "0o111"
        doc["records"][0]["match"] = True

    def drop_witness(doc):
        doc["witness_check"] = {}

    def drop_control(doc):
        doc["records"] = doc["records"][::2]

    tampered_native("missing last run", drop_record)
    tampered_native("missing middle run", drop_middle_record)
    tampered_native("stale model version", stale_version)
    tampered_native("stale model source digest", stale_source)
    tampered_native("stale analysis digest", stale_analysis)
    tampered_native("prediction not from the current model", stale_prediction)
    tampered_native("forged match flag", forged_match)
    tampered_native("missing witness check", drop_witness)
    tampered_native("every second run only", drop_control)

    def drop_sequence(doc):
        for entry in doc["compilers"]:
            entry["per_sequence"] = entry["per_sequence"][:-1]

    def drop_false_acceptance_count(doc):
        doc["compilers"][1]["per_sequence"][0]["false_acceptances"] = 0
        doc["compilers"][1]["totals"]["false_acceptances"] = 0
        doc["compilers"][1]["per_sequence"][0]["accepted_pairs"] += 1

    def drop_control_entry(doc):
        doc["controls"] = [c for c in doc["controls"] if c["id"] != M.GATE_CONTROLS[0]]

    def stale_compiler_version(doc):
        doc["model_version"] = "2.0.0-post-review"

    def stale_compiler_source(doc):
        doc["model_source_sha256"] = "0" * 64

    def overclaim_minimality(doc):
        doc["claims"]["minimality_claimed"] = True

    def drop_counterexample(doc):
        doc["controls"] = [
            c for c in doc["controls"] if c["id"] not in M.GATE_COUNTEREXAMPLES
        ]

    tampered_compiler("missing a sequence", drop_sequence, "per_sequence_recomputed")
    tampered_compiler("totals inconsistent with records", drop_false_acceptance_count,
                      "per_sequence_recomputed")
    tampered_compiler("missing a gate control", drop_control_entry, "controls_recomputed")
    tampered_compiler("stale model version", stale_compiler_version, "model_version")
    tampered_compiler("stale model source digest", stale_compiler_source,
                      "model_source_sha256")
    tampered_compiler("minimality overclaim", overclaim_minimality, "claims_qualified")
    tampered_compiler("missing counterexample control", drop_counterexample,
                      "controls_recomputed")

    # R3-B3 bypass (A): every C_dep row replaced by a plausible pair of numbers,
    # with 39 accepted pairs and no refusals in the totals. The revision-3 gate
    # accepted this, because it only summed the reported rows. The gate now
    # derives the counts from the states, the keys and the observations.
    def fabricated_pairs(doc):
        entry = [c for c in doc["compilers"] if c["compiler"] == "C_dep_dependency_rule"][0]
        for row in entry["per_sequence"]:
            row["merged_pairs"] = 1
            row["accepted_pairs"] = 1
            row["merged_minus_accepted"] = 0
            row["false_acceptances"] = 0
            row["false_refusals"] = 0
        entry["totals"] = {
            "merged_pairs": 39,
            "accepted_pairs": 39,
            "merged_minus_accepted": 0,
            "false_acceptances": 0,
            "false_refusals": 0,
        }
        doc["totals"] = dict(entry["totals"])

    tampered_compiler("fabricated C_dep pair counts (bypass A)", fabricated_pairs,
                      "per_sequence_recomputed")

    # R3-B3 bypass (B): the inode numbers of the orphan witness run are made to
    # describe the path's inode, while the summary booleans still claim the
    # required separation. The gate now recomputes identity from the records.
    def contradictory_identity(doc):
        for record in doc["records"]:
            if record.get("witness") == "orphan":
                record["identity"]["dest_dev"] = record["identity"]["fd_dev"]
                record["identity"]["dest_ino"] = record["identity"]["fd_ino"]

    tampered_native("contradictory inode identity (bypass B)", contradictory_identity,
                    "identity_recomputed")

    # The same bypass carried one step further: the summary booleans are forged
    # to match the inconsistent records. Identity is still recomputed.
    def contradictory_identity_and_summary(doc):
        contradictory_identity(doc)
        doc["witness_check"]["orphan_same_inode"] = True

    tampered_native("contradictory inode identity and forged summary (bypass B)",
                    contradictory_identity_and_summary, "witness_identity_recomputed")

    # R4-B2: three fields that the revision-4 gate recomputed or published but
    # did not compare. Each mutation is a plausible single-number edit that a
    # reader inspecting the artifact would not catch.
    def forged_key_facts_mean(doc):
        doc["compilers"][0]["per_sequence"][0]["key_facts_mean"] = 999

    tampered_compiler("forged key_facts_mean (R4-B2)", forged_key_facts_mean,
                      "per_sequence_recomputed")

    def zeroed_obs_false_refusals(doc):
        doc["obs_totals"]["false_refusals"] = 0

    tampered_compiler("zeroed obs_totals false refusals (R4-B2)", zeroed_obs_false_refusals,
                      "obs_totals_recomputed")

    def forged_witness_inode_number(doc):
        doc["witness_check"]["orphan_fd_ino"] = 999999

    tampered_native("forged witness inode number (R4-B2)", forged_witness_inode_number,
                    "witness_inode_numbers_recomputed")

    document = {
        "study": "TJ-R001",
        "generated_by": "research/tj-r001/model/gate_selftest.py",
        "model_version": M.MODEL_VERSION,
        "model_source_sha256": source_sha,
        "analysis_digest": analysis_sha,
        "binding": {
            "model_version": M.MODEL_VERSION,
            "model_source_sha256": source_sha,
            "analysis_digest": analysis_sha,
        },
        "cases": cases,
        "all_cases_ok": all(c["ok"] for c in cases),
        "note": (
            "The first two cases are the committed artifacts and must be accepted. Every other "
            "case is a mutated copy and must be rejected with a named failed check."
        ),
    }
    with open(os.path.join(args.out, "gate_selftest.json"), "w", encoding="utf-8") as fh:
        json.dump(document, fh, indent=2)
        fh.write("\n")

    print(
        json.dumps(
            {
                "cases": len(cases),
                "accepted": sum(1 for c in cases if c["observed"] == "accept"),
                "rejected": sum(1 for c in cases if c["observed"] == "reject"),
                "all_cases_ok": document["all_cases_ok"],
                "failures": [c for c in cases if not c["ok"]],
            },
            indent=2,
        )
    )
    return 0 if document["all_cases_ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
