#!/usr/bin/env python3
"""TJ-Q002 verifier tamper tests.

Each case copies the study's machine-readable evidence, applies one mutation, runs verify.py on the
copy, and requires nonzero exit plus the expected integrity gate. The unmodified copy must be
accepted (exit 0) with the recorded INCOMPLETE decision: that is the positive control that the
verifier does not reject valid evidence.
"""
from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
STUDY = REPO / "research/tj-q002"
VERIFY = STUDY / "verify.py"
TMP = REPO / "target/tj-q002-testtmp/verifier-tamper"
COPY = [
    "protocol.json", "PROTOCOL.md", "pair-manifest.json", "representability.json",
    "environment.json", "model-production-correspondence.md",
    "evidence/native/reconciliation.json", "evidence/native/native_sample.json",
    "evidence/production/pairs.json",
]


def load(path):
    return json.loads(path.read_text())


def dump(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def edit(path, mutation):
    value = load(path)
    mutation(value)
    dump(path, value)


def run(case_dir):
    completed = subprocess.run(
        [sys.executable, str(VERIFY), "--study", str(case_dir)],
        capture_output=True, text=True,
    )
    payload = None
    try:
        payload = json.loads(completed.stdout)
    except ValueError:
        pass
    return completed.returncode, payload


def pairs_path(case_dir):
    return case_dir / "evidence/production/pairs.json"


def record(data, identifier):
    return next(item for item in data["pairs"] if item["id"] == identifier)


def mutation_omit_pair(data):
    data["pairs"].pop()


def mutation_duplicate_pair(data):
    data["pairs"].append(json.loads(json.dumps(data["pairs"][0])))


def mutation_invalid_state(data):
    data["pairs"][0]["source_state"]["dest"] = "0o777"


def mutation_mismatched_prestate(data):
    data["pairs"][0]["target_prestate"]["dest_mode"] = "0o600"


def mutation_missing_oracle(data):
    data["pairs"][0]["oracle"]["observation"] = None


def mutation_fabricated_positive(data):
    item = record(data, "P43")
    item["production_decision"] = "reused"
    item["correctness"] = "verified_matching_reuse"
    item["delivered_matches_oracle"] = True
    item["delivered_observation"] = item["oracle"]["observation"]


def mutation_skipped_as_pass(data):
    item = record(data, "P45")
    item["production_decision"] = "miss"
    item["correctness"] = "verified_matching_reuse"


def mutation_hidden_incorrect_hit(data):
    item = record(data, "P01")
    item["oracle"]["observation"]["final_mode"] = "0o600"


def mutation_contradictory_agreement(data):
    record(data, "P10")["model_agreement"] = "disagrees"


def mutation_manifest_observation(data):
    data["pairs"][0]["model_source_observation"]["events"][0][0] = 1


CASES = [
    ("omitted_pair", "pairs_accounted", "pairs", mutation_omit_pair, "evidence/production/pairs.json"),
    ("duplicated_pair", "pairs_accounted", "pairs", mutation_duplicate_pair, "evidence/production/pairs.json"),
    ("mismatched_prestate", "pair_records_recomputed", "pairs", mutation_mismatched_prestate, "evidence/production/pairs.json"),
    ("missing_native_oracle", "pair_records_recomputed", "pairs", mutation_missing_oracle, "evidence/production/pairs.json"),
    ("fabricated_positive_reuse", "pair_records_recomputed", "pairs", mutation_fabricated_positive, "evidence/production/pairs.json"),
    ("skipped_counted_as_pass", "pair_records_recomputed", "pairs", mutation_skipped_as_pass, "evidence/production/pairs.json"),
    ("hidden_incorrect_hit", "pair_records_recomputed", "pairs", mutation_hidden_incorrect_hit, "evidence/production/pairs.json"),
    ("contradictory_model_agreement", "pair_records_recomputed", "pairs", mutation_contradictory_agreement, "evidence/production/pairs.json"),
    ("manifest_observation_changed", "manifest_observations_recomputed", "manifest", mutation_manifest_observation, "pair-manifest.json"),
]


def main() -> int:
    if TMP.exists():
        shutil.rmtree(TMP)
    TMP.mkdir(parents=True)
    results = []

    # positive control: the unmodified evidence must be accepted
    control = TMP / "control"
    for item in COPY:
        target = control / item
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(STUDY / item, target)
    code, payload = run(control)
    control_ok = code == 0 and payload is not None and payload.get("integrity_passed") is True
    results.append({
        "case": "unmodified_control", "expected": "accepted", "exit": code,
        "decision": (payload or {}).get("summary", {}).get("decision"),
        "rejected": not control_ok, "passed": control_ok,
    })

    for name, gate, target_file, mutation, relative in CASES:
        case_dir = TMP / name
        for item in COPY:
            destination = case_dir / item
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(STUDY / item, destination)
        edit(case_dir / relative, mutation)
        code, payload = run(case_dir)
        failed = (payload or {}).get("failed_gates", [])
        rejected = code != 0 and gate in failed
        results.append({
            "case": name, "expected_gate": gate, "exit": code,
            "failed_gates": failed,
            "decision": (payload or {}).get("summary", {}).get("decision"),
            "rejected": rejected, "passed": rejected,
        })

    # an invalid modeled state identity, present in both the manifest and the record
    case_dir = TMP / "invalid_modeled_state"
    for item in COPY:
        destination = case_dir / item
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(STUDY / item, destination)
    def invalid_manifest(data):
        data["pairs"][0]["source_state"]["dest"] = "0o777"
    def invalid_record(data):
        data["pairs"][0]["source_state"]["dest"] = "0o777"
    edit(case_dir / "pair-manifest.json", invalid_manifest)
    edit(case_dir / "evidence/production/pairs.json", invalid_record)
    code, payload = run(case_dir)
    failed = (payload or {}).get("failed_gates", [])
    results.append({"case": "invalid_modeled_state", "expected_gate": "manifest_states_valid",
                    "exit": code, "failed_gates": failed,
                    "rejected": code != 0 and "manifest_states_valid" in failed,
                    "passed": code != 0 and "manifest_states_valid" in failed})

    def pair_case(name, mutation, expected="pair_records_recomputed"):
        case_dir = TMP / name
        for item in COPY:
            destination = case_dir / item
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(STUDY / item, destination)
        edit(case_dir / "evidence/production/pairs.json", mutation)
        code, payload = run(case_dir)
        failed = (payload or {}).get("failed_gates", [])
        results.append({"case": name, "expected_gate": expected, "exit": code,
                        "failed_gates": failed,
                        "rejected": code != 0 and expected in failed,
                        "passed": code != 0 and expected in failed})

    def record_p01(data):
        return next(item for item in data["pairs"] if item["id"] == "P01")

    def stdout_changed(data):
        item = record_p01(data)
        item["decision_run"]["report"]["stdout_bytes"] = list(
            b'{"events":[[0,null,null]],"present":true,"final_mode":"0o600"}\n')

    def stderr_changed(data):
        record_p01(data)["decision_run"]["report"]["stderr_bytes"] = [120]

    def exit_changed(data):
        record_p01(data)["decision_run"]["report"]["exit_code"] = 7

    def workspace_mode_changed(data):
        record_p01(data)["delivered_workspace"]["dest_mode"] = "0o600"

    def workspace_content_changed(data):
        record_p01(data)["delivered_workspace"]["dest_sha256"] = "0" * 64

    def observation_unbound(data):
        record_p01(data)["delivered_observation"]["final_mode"] = "0o600"

    def workspace_missing(data):
        record_p01(data).pop("delivered_workspace")

    pair_case("delivered_stdout_digest_changed", stdout_changed)
    pair_case("delivered_stderr_changed", stderr_changed)
    pair_case("delivered_exit_status_changed", exit_changed)
    pair_case("delivered_workspace_mode_changed", workspace_mode_changed)
    pair_case("delivered_workspace_content_changed", workspace_content_changed)
    pair_case("delivered_observation_not_bound_to_report", observation_unbound)
    def missing_stderr(data):
        record_p01(data)["decision_run"]["report"].pop("stderr_bytes")

    def missing_exit_code(data):
        record_p01(data)["decision_run"]["report"].pop("exit_code")

    def missing_oracle_stdout_digest(data):
        record_p01(data)["oracle"].pop("stdout_sha256")

    def missing_oracle_returncode(data):
        record_p01(data)["oracle"].pop("returncode")

    def missing_oracle_stderr_text(data):
        record_p01(data)["oracle"].pop("stderr_text")

    pair_case("delivered_workspace_missing", workspace_missing,
              expected="observation_scope_complete")
    pair_case("missing_stderr_field", missing_stderr, expected="observation_scope_complete")
    pair_case("missing_exit_status_field", missing_exit_code, expected="observation_scope_complete")
    pair_case("missing_oracle_stdout_digest", missing_oracle_stdout_digest,
              expected="observation_scope_complete")
    pair_case("missing_oracle_returncode", missing_oracle_returncode,
              expected="observation_scope_complete")
    pair_case("missing_oracle_stderr_text", missing_oracle_stderr_text,
              expected="observation_scope_complete")

    # a binary that does not match the recorded bytes must be rejected
    case_dir = TMP / "wrong_binary_bytes"
    for item in COPY:
        destination = case_dir / item
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(STUDY / item, destination)
    edit(case_dir / "environment.json", lambda data: data["binary"].__setitem__("sha256", "0" * 64))
    code, payload = run(case_dir)
    failed = (payload or {}).get("failed_gates", [])
    results.append({"case": "wrong_binary_provenance", "expected_gate": "binary_provenance",
                    "exit": code, "failed_gates": failed, "rejected": code != 0 and "binary_provenance" in failed,
                    "passed": code != 0 and "binary_provenance" in failed})

    # a model artifact that no longer matches its frozen hash must be rejected
    case_dir = TMP / "wrong_model_provenance"
    for item in COPY:
        destination = case_dir / item
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(STUDY / item, destination)
    def flip_model(data):
        data["inputs_sha256"]["research/tj-r001/model/perm_model.py"] = "f" * 64
    edit(case_dir / "protocol.json", flip_model)
    code, payload = run(case_dir)
    failed = (payload or {}).get("failed_gates", [])
    results.append({"case": "wrong_model_provenance", "expected_gate": "model_artifacts_frozen",
                    "exit": code, "failed_gates": failed, "rejected": code != 0 and "model_artifacts_frozen" in failed,
                    "passed": code != 0 and "model_artifacts_frozen" in failed})

    # a native record whose stated agreement contradicts its own values must be rejected
    case_dir = TMP / "hidden_native_disagreement"
    for item in COPY:
        destination = case_dir / item
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(STUDY / item, destination)
    edit(case_dir / "evidence/native/reconciliation.json",
         lambda data: data["cases"][0].__setitem__("agreement", "disagrees"))
    code, payload = run(case_dir)
    failed = (payload or {}).get("failed_gates", [])
    results.append({"case": "hidden_native_disagreement", "expected_gate": "native_sample_complete",
                    "exit": code, "failed_gates": failed,
                    "rejected": code != 0 and "native_sample_complete" in failed,
                    "passed": code != 0 and "native_sample_complete" in failed})

    # an edited protocol must break the frozen-manifest binding
    case_dir = TMP / "edited_protocol"
    for item in COPY:
        destination = case_dir / item
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(STUDY / item, destination)
    (case_dir / "PROTOCOL.md").write_text((case_dir / "PROTOCOL.md").read_text() + "\nedited after freeze\n")
    code, payload = run(case_dir)
    failed = (payload or {}).get("failed_gates", [])
    results.append({"case": "edited_protocol", "expected_gate": "manifest_frozen",
                    "exit": code, "failed_gates": failed,
                    "rejected": code != 0 and "manifest_frozen" in failed,
                    "passed": code != 0 and "manifest_frozen" in failed})

    summary = {
        "study": "TJ-Q002",
        "cases": len(results),
        "tamper_cases": len(results) - 1,
        "rejected": sum(1 for item in results if item["case"] != "unmodified_control" and item["rejected"]),
        "control_accepted": control_ok,
        "all_passed": all(item["passed"] for item in results),
        "results": results,
    }
    out = STUDY / "evidence/verification/tamper-tests.json"
    out.write_text(json.dumps(summary, indent=2) + "\n")
    for item in results:
        print("%-32s exit=%d %s %s" % (item["case"], item["exit"],
                                       "PASS" if item["passed"] else "FAIL",
                                       item.get("failed_gates", item.get("decision", ""))))
    print("all_passed", summary["all_passed"], "rejected", summary["rejected"], "of", summary["tamper_cases"])
    return 0 if summary["all_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
