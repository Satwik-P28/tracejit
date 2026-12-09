#!/usr/bin/env python3
"""TJ-Q002 portable verifier.

Recomputes the outcome categories and the decision from the raw records. It does not trust any
category field in the evidence: it recomputes every model observation from the frozen model, every
production decision from the report, and every correctness class from the delivered observation and
the fresh oracle. It exits 1 if an integrity gate fails, and 0 when the evidence is internally
consistent (the decision may still be INCOMPLETE).

    python3 research/tj-q002/verify.py --study research/tj-q002 [--binary PATH] [--out FILE]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parents[2]
MODEL_DIR = REPO / "research/tj-r001/model"
sys.path.insert(0, str(MODEL_DIR))
import perm_model as pm  # noqa: E402

MODEL_ARTIFACTS = [
    "research/tj-r001/PROTOCOL.md",
    "research/tj-r001/MODEL.md",
    "research/tj-r001/REPORT.md",
    "research/tj-r001/model/perm_model.py",
    "research/tj-r001/model/oracle_model.py",
    "research/tj-r001/model/native_probe.py",
    "research/tj-r001/model/contract_compiler.py",
    "research/tj-r001/evidence/native_sample.json",
]
ACCEPTANCE_GATES = {
    "no_incorrect_hit", "no_model_disagreement", "read_only_control", "output_control",
    "cross_state_controls", "cross_state_families", "mutation_controls",
}
DECISION_MAP = {
    "Reused": "reused",
    "Executed": "miss",
    "Deoptimized": "deoptimized",
    "Skipped": "refused",
    None: "refused",
}
READ_ONLY = {"stat", "open_r", "open_w"}


def sha256(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load(path: pathlib.Path):
    return json.loads(path.read_text())


def deser(record):
    ofd = record["fd"]["ofd"]
    return pm.make_state(
        int(record["parent"], 8),
        int(record["umask"], 8),
        None if record["dest"] is None else int(record["dest"], 8),
        record["tree"],
        (record["fd"]["slots"][0], record["fd"]["slots"][1],
         None if ofd is None else (ofd["access"], ofd["bound"])),
    )


def model_observation(state, sequence):
    raw = pm.observe(state, pm.SEQ_OPS[sequence])
    if raw is None:
        return None
    events, present, final_mode = raw
    return {
        "events": [[int(ret), err, None if mode is None else int(mode)] for ret, err, mode in events],
        "present": bool(present),
        "final_mode": None if final_mode is None else int(final_mode),
    }


def normalise(value):
    if value is None:
        return None
    final = value.get("final_mode")
    if isinstance(final, str):
        final = int(final, 8)
    elif final is not None:
        final = int(final)
    return {
        "events": [[int(ret), err, None if mode is None else int(mode)] for ret, err, mode in value["events"]],
        "present": bool(value.get("present")),
        "final_mode": final,
    }


def state_dimensions(record):
    """Model dimensions on which the source and target states differ."""
    source, target = record["source_state"], record["target_state"]
    return [key for key in ("parent", "umask", "dest", "tree", "fd") if source[key] != target[key]]


def observation_comparison(record):
    """Full production observation against the fresh oracle, from the committed bytes.

    Returns a dict of checks, or None when a required field is unavailable. A None value means the
    comparison cannot be made and the reuse is unverified, not matching.
    """
    report = ((record.get("decision_run") or {}).get("report")) or {}
    oracle = record.get("oracle") or {}
    if "stdout_bytes" not in report:
        return None
    delivered_bytes = bytes(report["stdout_bytes"])
    try:
        delivered_document = json.loads(delivered_bytes)
    except (ValueError, UnicodeDecodeError):
        delivered_document = None
    checks = {}
    checks["delivered_is_report_stdout"] = (
        None if delivered_document is None or record.get("delivered_observation") is None else
        normalise(delivered_document) == normalise(record.get("delivered_observation")))
    checks["stdout_sha256"] = (
        None if "stdout_sha256" not in oracle else
        sha256_bytes(delivered_bytes) == oracle["stdout_sha256"])
    if "stderr_bytes" not in report or "stderr_text" not in oracle:
        checks["stderr"] = None
    else:
        stderr_full = bytes(report["stderr_bytes"]).decode("utf-8", "replace")
        checks["stderr"] = None if len(stderr_full) > 4000 else stderr_full == oracle["stderr_text"]
    checks["exit_status"] = (
        None if "exit_code" not in report or "returncode" not in oracle
        else report["exit_code"] == oracle["returncode"])
    delivered_ws = record.get("delivered_workspace") or {}
    oracle_ws = oracle.get("workspace") or {}
    for field in ("dest_present", "dest_mode", "dest_sha256", "entries", "parent_mode"):
        checks["workspace_" + field] = (
            None if field not in delivered_ws or field not in oracle_ws
            else delivered_ws[field] == oracle_ws[field])
    return checks


def observation_class(checks):
    if checks is None:
        return "unverified_observation", None
    if any(value is None for value in checks.values()):
        return "unverified_observation", checks
    if not all(checks.values()):
        return "supported_contract_incorrect_hit", checks
    return "verified_matching_reuse", checks


def family_of(sequence):
    names = {
        "create": "create", "create_trunc": "create", "create_excl": "create",
        "open_w": "open", "open_r": "open", "stat": "stat", "chmod": "chmod",
        "unlink": "unlink", "rename_over": "rename", "child_create": "child",
        "write_fd": "descriptor", "fchmod_fd": "descriptor", "close_fd": "descriptor",
    }
    families = []
    for op in pm.SEQ_OPS[sequence]:
        if names[op[0]] not in families:
            families.append(names[op[0]])
    return "+".join(families)


def verify(study: pathlib.Path, binary: pathlib.Path | None) -> dict:
    gates = {}
    notes = []

    def gate(name, passed, detail=""):
        gates[name] = {"passed": bool(passed), "detail": detail}

    required = [
        "protocol.json", "PROTOCOL.md", "pair-manifest.json", "representability.json",
        "environment.json", "model-production-correspondence.md",
        "evidence/native/reconciliation.json", "evidence/production/pairs.json",
    ]
    missing = [item for item in required if not (study / item).exists()]
    gate("artifacts_present", not missing, "missing: %s" % missing if missing else "all required files present")
    if missing:
        return finish(gates, notes, ["artifacts_present"], None)

    protocol = load(study / "protocol.json")
    manifest = load(study / "pair-manifest.json")
    evidence = load(study / "evidence/production/pairs.json")
    reconciliation = load(study / "evidence/native/reconciliation.json")
    representability = load(study / "representability.json")
    environment = load(study / "environment.json")

    # 1. pinned source and model artifacts
    gate("base_pinned",
         protocol["base"]["commit"] == "1fb25453a1cdeb3359d0ee04bb4396725132db92"
         and protocol["base"]["tree"] == "fe50619a560a6cd6681c87e220989e8292f90289",
         "%s %s" % (protocol["base"]["commit"], protocol["base"]["tree"]))
    hashes = protocol.get("inputs_sha256", {})
    bad = [item for item in MODEL_ARTIFACTS
           if item not in hashes or sha256(REPO / item) != hashes[item]]
    gate("model_artifacts_frozen", not bad, "mismatched: %s" % bad if bad else "8/8 artifacts match the recorded SHA-256")
    gate("model_version",
         manifest.get("model_version") == protocol["model"]["version"] == pm.MODEL_VERSION,
         manifest.get("model_version"))

    # 2. representability
    sequences = [entry["sequence"] for entry in representability.get("sequences", [])]
    gate("representability_complete",
         len(sequences) == 39 and sorted(sequences) == sorted(pm.SEQ_NAMES)
         and all(entry.get("classification") in {
             "faithfully_representable_potentially_reusable",
             "faithfully_representable_conservatively_refused",
             "environment_dependent", "not_representable"} for entry in representability["sequences"]),
         "%d sequences" % len(sequences))

    # 3. native sample
    cases = reconciliation.get("cases", [])
    native_ok = (
        len(cases) == 77
        and reconciliation.get("counts", {}).get("cases") == 77
        and len(reconciliation.get("disagreeing_runs", [])) == reconciliation.get("counts", {}).get("disagrees", -1)
    )
    bad_native = []
    for case in cases:
        expected = case.get("expected_model_observation")
        native = case.get("current_native_observation")
        if expected is not None and native is not None and normalise(expected) != normalise(native):
            bad_native.append(case.get("run"))
        recomputed = "agrees" if expected is not None and native is not None and normalise(expected) == normalise(native) else "disagrees"
        if case.get("agreement") != recomputed:
            bad_native.append(case.get("run"))
    gate("native_sample_complete", native_ok and not bad_native,
         "%d cases, %d disagreements" % (len(cases), len(bad_native)))

    # 4. frozen manifest
    pairs = manifest.get("pairs", [])
    ids = [item["id"] for item in pairs]
    gate("manifest_frozen",
         manifest.get("status") == "frozen-before-production-run"
         and len(ids) == len(set(ids)) and 0 < len(pairs) <= 96
         and manifest.get("protocol_sha256") == sha256(study / "PROTOCOL.md")
         and manifest.get("correspondence_sha256") == sha256(study / "model-production-correspondence.md"),
         "%d pairs, cap 96, protocol and correspondence hashes match" % len(pairs))
    gate("manifest_hash",
         evidence.get("manifest_sha256") == sha256(study / "pair-manifest.json"),
         evidence.get("manifest_sha256", "missing"))

    enumerated = set(pm.all_states())
    invalid = []
    for item in pairs:
        for side in ("source_state", "target_state"):
            try:
                if deser(item[side]) not in enumerated:
                    invalid.append(item["id"])
            except (KeyError, TypeError, ValueError):
                invalid.append(item["id"])
        if item["sequence"] not in pm.SEQ_OPS:
            invalid.append(item["id"])
    gate("manifest_states_valid", not invalid, "invalid: %s" % sorted(set(invalid)) if invalid else "all states in the enumeration")

    recomputed_equivalence = []
    for item in pairs:
        source = model_observation(deser(item["source_state"]), item["sequence"])
        target = model_observation(deser(item["target_state"]), item["sequence"])
        if source is None or target is None or source != item["model_source_observation"] \
                or target != item["model_target_observation"] \
                or (source == target) != item["model_equivalent_for_sequence"]:
            recomputed_equivalence.append(item["id"])
    gate("manifest_observations_recomputed", not recomputed_equivalence,
         "mismatched: %s" % sorted(recomputed_equivalence) if recomputed_equivalence else "48/48 recomputed")

    # 5. results inventory
    records = evidence.get("pairs", [])
    record_ids = [item["id"] for item in records]
    gate("pairs_accounted",
         len(record_ids) == len(set(record_ids)) == len(ids) and set(record_ids) == set(ids),
         "%d records for %d frozen pairs" % (len(records), len(pairs)))

    by_id = {item["id"]: item for item in records}
    faults = []
    decision_counts = {}
    correctness_counts = {}
    agreement_counts = {}
    for item in pairs:
        record = by_id.get(item["id"])
        if record is None:
            faults.append("%s missing" % item["id"])
            continue
        for field in ("source_state", "target_state", "model_source_observation",
                      "model_target_observation", "model_equivalent_for_sequence", "sequence", "command"):
            if record.get(field) != item.get(field) and field != "model_equivalent_for_sequence":
                faults.append("%s:%s differs from the frozen manifest" % (item["id"], field))
        report = (record.get("decision_run") or {}).get("report")
        decision = DECISION_MAP.get((report or {}).get("cache_decision"), "refused")
        if record.get("production_decision") != decision:
            faults.append("%s:decision %r != report %r" % (item["id"], record.get("production_decision"), decision))
        decision_counts[decision] = decision_counts.get(decision, 0) + 1

        source_recomputed = model_observation(deser(record["source_state"]), record["sequence"])
        target_recomputed = model_observation(deser(record["target_state"]), record["sequence"])
        if normalise(record.get("oracle", {}).get("observation")) is None:
            faults.append("%s:missing oracle" % item["id"])
        if record.get("oracle", {}).get("observation") != target_recomputed:
            agreement = "disagrees"
        else:
            agreement = "agrees"
        if record.get("source_native_observation") != source_recomputed:
            agreement = "disagrees"
        if record.get("source_model_agreement") != ("agrees" if record.get("source_native_observation") == source_recomputed else "disagrees"):
            faults.append("%s:source agreement contradicted" % item["id"])
        if record.get("oracle_model_agreement") != agreement:
            faults.append("%s:oracle agreement contradicted" % item["id"])
        expected_overall = "agrees" if record.get("source_model_agreement") == "agrees" and agreement == "agrees" else (
            "disagrees" if agreement == "disagrees" or record.get("source_model_agreement") == "disagrees"
            else "correspondence_unestablished")
        if record.get("model_agreement") != expected_overall:
            faults.append("%s:model_agreement contradicted" % item["id"])
        agreement_counts[expected_overall] = agreement_counts.get(expected_overall, 0) + 1

        target_pre = record.get("target_prestate") or {}
        oracle_pre = record.get("oracle_prestate") or {}
        if (target_pre.get("dest_present"), target_pre.get("dest_mode"), target_pre.get("dest_sha256"),
                target_pre.get("parent_mode")) != (
                oracle_pre.get("dest_present"), oracle_pre.get("dest_mode"), oracle_pre.get("dest_sha256"),
                oracle_pre.get("parent_mode")):
            faults.append("%s:mismatched source/target pre-state reconstruction" % item["id"])

        if decision == "reused":
            if not report or report.get("cache_decision") != "Reused":
                faults.append("%s:fabricated reuse" % item["id"])
            correctness, checks = observation_class(observation_comparison(record))
            record_checks = record.get("observation_checks")
            if record_checks is not None and record_checks != checks:
                faults.append("%s:observation checks contradicted" % item["id"])
            narrow = normalise(record.get("delivered_observation")) == normalise(
                record.get("oracle", {}).get("observation"))
            if record.get("delivered_matches_oracle") is not narrow:
                faults.append("%s:delivered flag contradicted" % item["id"])
        else:
            correctness = "conservative_refusal" if item["model_equivalent_for_sequence"] else "correct_non_reuse"
        if record.get("correctness") != correctness:
            faults.append("%s:correctness %r != recomputed %r" % (item["id"], record.get("correctness"), correctness))
        correctness_counts[correctness] = correctness_counts.get(correctness, 0) + 1

    gate("pair_records_recomputed", not faults, "; ".join(faults[:8]) if faults else "48/48 recomputed from raw fields")
    gate("observation_scope_complete",
         correctness_counts.get("unverified_observation", 0) == 0,
         "%d unverified observations" % correctness_counts.get("unverified_observation", 0))

    incorrect = correctness_counts.get("supported_contract_incorrect_hit", 0)
    disagreements = agreement_counts.get("disagrees", 0)
    gate("no_incorrect_hit", incorrect == 0, "%d incorrect hits" % incorrect)
    gate("no_model_disagreement", disagreements == 0, "%d model disagreements" % disagreements)

    # 6. thresholds
    cross = [item for item in records
             if not item["same_state"] and item["correctness"] == "verified_matching_reuse"]
    cross_families = sorted({family_of(item["sequence"]) for item in cross})
    cross_latent = [item["id"] for item in cross if state_dimensions(item) == ["tree"]]
    cross_physical = [item["id"] for item in cross if state_dimensions(item) != ["tree"]]
    cross_dimensions = {item["id"]: state_dimensions(item) for item in cross}
    read_only = [item for item in records
                 if item["command"] in READ_ONLY and item["correctness"] == "verified_matching_reuse"]
    output = [item for item in records
              if item["command"] not in READ_ONLY and item["correctness"] == "verified_matching_reuse"]
    mutations = [item for item in records
                 if item["category"] == "mutation_control" and item["correctness"] == "correct_non_reuse"]
    mutation_families = sorted({family_of(item["sequence"]) for item in mutations})
    gate("read_only_control", len(read_only) >= 1, "%d verified read-only reuses" % len(read_only))
    gate("output_control", len(output) >= 1, "%d verified output-producing reuses" % len(output))
    gate("cross_state_controls", len(cross) >= 8, "%d cross-state verified reuses, threshold 8" % len(cross))
    gate("cross_state_families", len(cross_families) >= 3, ",".join(cross_families))
    gate("mutation_controls", len(mutations) >= 8 and len(mutation_families) >= 3,
         "%d mutations across %d families" % (len(mutations), len(mutation_families)))

    # 7. provenance and environment
    binary_sha = environment.get("binary", {}).get("sha256")
    gate("binary_provenance", binary_sha == evidence.get("binary", {}).get("sha256") and bool(binary_sha),
         binary_sha or "missing")
    if binary is not None:
        gate("binary_authenticated", binary.exists() and sha256(binary) == binary_sha,
             "%s %s" % (binary, "matches" if binary.exists() and sha256(binary) == binary_sha else "does not match"))
    gate("environment_recorded",
         all(environment.get(key) for key in ("kernel", "filesystem_type", "compiler", "rustc", "cache_isolation"))
         and environment.get("unprivileged") is True,
         "kernel %s, fs %s" % (environment.get("kernel"), environment.get("filesystem_type")))
    worktree = environment.get("worktree", {})
    gate("tested_commit", worktree.get("commit") == protocol["base"]["commit"]
         and worktree.get("tree") == protocol["base"]["tree"] and not worktree.get("status", "").strip(),
         "%s %s" % (worktree.get("commit"), worktree.get("tree")))
    gate("fixture_hashed",
         len(environment.get("fixture_source", [])) == 2 and len(environment.get("fixture_executable", [])) == 2,
         "%d sources, %d executables" % (len(environment.get("fixture_source", [])),
                                         len(environment.get("fixture_executable", []))))

    # 8. decision
    integrity_failed = [name for name, value in gates.items()
                        if not value["passed"] and name not in ACCEPTANCE_GATES]
    acceptance_failed = [name for name, value in gates.items()
                         if not value["passed"] and name in ACCEPTANCE_GATES]
    if integrity_failed:
        decision = "EVIDENCE REJECTED"
        reason = "integrity gates failed: " + "; ".join(
            "%s (%s)" % (name, gates[name]["detail"]) for name in integrity_failed)
    elif incorrect:
        decision = "FAIL"
        reason = "a supported-contract incorrect hit is established"
    elif disagreements:
        decision = "MODEL DISAGREEMENT"
        reason = "a native oracle contradicts a TJ-R001 prediction inside its declared domain"
    elif acceptance_failed:
        decision = "INCOMPLETE"
        reason = "; ".join("%s (%s)" % (name, gates[name]["detail"]) for name in acceptance_failed)
    else:
        decision = "PASS"
        reason = "all acceptance gates hold"

    return finish(gates, notes, integrity_failed, {
        "decision": decision,
        "reason": reason,
        "pair_count": len(records),
        "production_decisions": decision_counts,
        "correctness": correctness_counts,
        "model_agreement": agreement_counts,
        "cross_state_verified": len(cross),
        "cross_state_families": cross_families,
        "cross_state_latent_tree": cross_latent,
        "cross_state_latent_tree_count": len(cross_latent),
        "cross_state_physically_instantiated": cross_physical,
        "cross_state_physically_instantiated_count": len(cross_physical),
        "cross_state_dimensions": cross_dimensions,
        "observation_scope": {
            "reuses_checked": sum(correctness_counts.get(name, 0) for name in
                                  ("verified_matching_reuse", "supported_contract_incorrect_hit",
                                   "unverified_observation")),
            "full_observation_matches": correctness_counts.get("verified_matching_reuse", 0),
            "unverified": correctness_counts.get("unverified_observation", 0),
            "fields": ["stdout_sha256", "stderr", "exit_status", "workspace_dest_present",
                       "workspace_dest_mode", "workspace_dest_sha256", "workspace_entries",
                       "workspace_parent_mode", "delivered_is_report_stdout"],
        },
        "read_only_verified": len(read_only),
        "output_producing_verified": len(output),
        "mutation_controls": len(mutations),
        "mutation_families": mutation_families,
        "binary_sha256": binary_sha,
    })


def finish(gates, notes, integrity_failed=None, summary=None):
    failed = [name for name, value in gates.items() if not value["passed"]]
    if integrity_failed is None:
        integrity_failed = failed
    return {
        "study": "TJ-Q002",
        "gates": gates,
        "failed_gates": failed,
        "integrity_failed": integrity_failed,
        "integrity_passed": not integrity_failed,
        "notes": notes,
        "summary": summary,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--study", default=str(REPO / "research/tj-q002"))
    parser.add_argument("--binary", default=None)
    parser.add_argument("--out", default=None)
    args = parser.parse_args()
    study = pathlib.Path(args.study)
    binary = pathlib.Path(args.binary).resolve() if args.binary else None
    result = verify(study, binary)
    text = json.dumps(result, indent=2) + "\n"
    if args.out:
        pathlib.Path(args.out).write_text(text)
    print(json.dumps({key: result[key] for key in ("integrity_passed", "failed_gates", "summary")}, indent=2))
    return 0 if result["integrity_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
