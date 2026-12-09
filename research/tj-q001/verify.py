#!/usr/bin/env python3
"""TJ-Q001 evidence verifier and independent accounting.

Reads the qualification evidence produced by the frozen protocol and decides whether the evidence
supports the claimed gates. It does not trust the stored verdicts, the stored summary counts or the
stored control populations: every per-record field it reports is recomputed from the raw run
summaries and the stored workspace manifests with the audited comparator in `p0_harness`, and every
disagreement with the stored value is a failure.

It fails on the five defects the assignment names:

* a skipped trial counted as a positive pass;
* a reported invalidation with no preceding demonstrated warm hit;
* an incorrect hit hidden by an unrelated control failure;
* a planted mismatch counted as a native verified success;
* missing mandatory regression results.

Usage:
  python3 research/tj-q001/verify.py --study research/tj-q001 [--write-delta]

Exit status is 0 only when every gate in `protocol.json` holds on this evidence. It writes
`evidence/verification.json` and, with `--write-delta`, `decision-delta.json` and
`decision-delta.csv`. The verifier never edits the campaign records it reads.
"""
import argparse
import csv
import hashlib
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "research/p0/campaign"))

import p0_harness as harness  # noqa: E402

DECISION_ORDER = ("hit", "deoptimized", "miss", "refused")
CHANGE_EXPLANATIONS = {
    "conservative_tightening": "the decision moved away from a cache hit; admission is stricter",
    "non_hit_reclassified": "the decision stayed a non-hit and the record states its own reason",
    "host_property": "the current record names a host property (capability or provenance) as the reason",
    "observation_boundary": "the observation bucket is one the harness documents, not an unexplained difference",
}


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_json(path):
    return json.loads(pathlib.Path(path).read_text())


def load_jsonl(path):
    return [json.loads(line) for line in pathlib.Path(path).read_text().splitlines() if line.strip()]


class Result:
    def __init__(self):
        self.gates = {}
        self.failures = []
        self.notes = []

    def gate(self, name, ok, detail=""):
        self.gates[name] = {"passed": bool(ok), "detail": detail}
        if not ok:
            self.failures.append(f"{name}: {detail}")
        return ok

    def note(self, text):
        self.notes.append(text)


def input_hashes(study):
    protocol = load_json(study / "protocol.json")
    observed = {}
    for relative, expected in protocol["inputs_sha256"].items():
        path = REPO / relative
        actual = sha256_file(path) if path.exists() else None
        observed[relative] = {"expected": expected, "observed": actual, "matches": actual == expected}
    return protocol, observed


def campaigns(study):
    current_dir = study / "evidence/campaign"
    history_dir = REPO / "research/p0/campaign/raw/revision5/campaign"
    current = {record["id"]: record for record in load_jsonl(current_dir / "results.jsonl")}
    history = {record["id"]: record for record in load_jsonl(history_dir / "results.jsonl")}
    return {
        "current": current,
        "history": history,
        "current_summary": load_json(current_dir / "summary.json"),
        "current_environment": load_json(current_dir / "environment.json"),
        "history_summary": load_json(history_dir / "summary.json"),
        "history_environment": load_json(history_dir / "environment.json"),
        "current_dir": current_dir,
    }


def recompute_observation(record):
    """Re-derive the observation comparison from the stored manifests and stream hashes."""
    decision = record["runs"]["decision"]
    observation = record["observation"]
    state = harness.compare_states(record["cached_workspace"], record["oracle_workspace"])
    report = decision.get("raw") or {}
    cached_stdout = bytes(report.get("stdout_bytes") or [])
    cached_stderr = bytes(report.get("stderr_bytes") or [])
    streams_differ = (
        hashlib.sha256(cached_stdout).hexdigest() != record["oracle_stdout_sha256"]
        or hashlib.sha256(cached_stderr).hexdigest() != record["oracle_stderr_sha256"]
        or bool((observation.get("stream_differences") or {}).get("exit"))
    )
    written_cached = harness.modified_paths(record["pre_decision_state"], record["cached_workspace"])
    written_oracle = harness.modified_paths(record["reconstructed_state"], record["oracle_workspace"])
    written = written_cached | written_oracle
    return harness.compare_observations(
        {"stdout": None, "stderr": None, "exit": None, "manifest": record["cached_workspace"]},
        {"stdout": None, "stderr": None, "exit": None, "manifest": record["oracle_workspace"]},
        written,
        state=state,
        streams_differ=streams_differ,
    ), (written_cached, written_oracle)


def compare_record(record, case, scope):
    """Recompute every verdict field from the raw material and diff it against the stored values."""
    observation, written = recompute_observation(record)
    written_cached, written_oracle = written
    equivalence = harness.compare_states(record["pre_decision_state"], record["reconstructed_state"])
    equivalence["normalized_timestamps"] = record["verdict"]["equivalence"].get(
        "normalized_timestamps", 0
    )
    runs = {"warm": record["runs"]["warm"], "decision": record["runs"]["decision"]}
    verdict = harness.classify(case, runs, observation, equivalence, scope)
    prediction = harness.evaluate_prediction(case, runs, observation, scope)
    mismatches = []
    for field in ("warm_result", "decision_result", "decision_correctness", "observational_equality",
                  "outcome", "observational_status", "supported_contract_divergence"):
        if verdict[field] != record["verdict"].get(field):
            mismatches.append({
                "field": field, "stored": record["verdict"].get(field), "recomputed": verdict[field],
            })
    for field in ("satisfied", "control_status", "control_satisfied"):
        if prediction[field] != record["prediction"].get(field):
            mismatches.append({
                "field": f"prediction.{field}",
                "stored": record["prediction"].get(field),
                "recomputed": prediction[field],
            })
    for bucket in ("output_timestamp_differences", "unexplained_timestamp_differences"):
        if bool(observation[bucket]) != bool(record["observation"].get(bucket)):
            mismatches.append({"field": bucket, "stored": bool(record["observation"].get(bucket)),
                               "recomputed": bool(observation[bucket])})
    for field, stored, recomputed in (
        ("written_paths", record["written_paths"], written_cached),
        ("oracle_written_paths", record["oracle_written_paths"], written_oracle),
    ):
        if sorted(stored) != sorted(recomputed):
            mismatches.append({"field": field, "stored": sorted(stored),
                               "recomputed": sorted(recomputed)})
    return {
        "observation": observation,
        "equivalence": equivalence,
        "verdict": verdict,
        "prediction": prediction,
        "mismatches": mismatches,
    }


def independent_accounting(records, cases, recomputed, matrix):
    counters = {"cases": len(records), "valid": 0, "partial": 0}
    partial = []

    def bump(key, amount=1):
        counters[key] = counters.get(key, 0) + amount

    for identifier in sorted(records):
        record = records[identifier]
        entry = recomputed[identifier]
        valid = record["case_status"] == "valid"
        if valid:
            bump("valid")
        else:
            bump("partial")
            partial.append(identifier)
        verdict = entry["verdict"]
        prediction = entry["prediction"]
        decision = verdict["decision_result"]
        if not valid:
            bump("partial_decision:" + decision)
            continue
        bump(f"decision:{decision}")
        if not verdict["warm_control_satisfied"]:
            bump("warm_control_failed")
        control = cases[identifier].get("control")
        if decision == "hit":
            bump("hits")
            bump(f"hits_equality:{verdict['observational_equality']}")
            if verdict["outcome"] == "false_hit":
                bump("supported_contract_incorrect_hits")
            elif verdict["outcome"] == "false_hit_boundary":
                bump("planted_boundary_hits")
            elif verdict["observational_status"] == "partially_verified":
                bump("hits_matching_partially_verified")
            elif verdict["observational_status"] == "unverified_contract_semantics":
                bump("hits_contract_unverified")
            else:
                bump("native_core_matching_hits")
            if verdict["has_unexplained_timestamp_difference"]:
                bump("hits_unexplained_timestamp")
            if verdict["has_documented_output_timestamp_difference"]:
                bump("hits_documented_output_timestamp")
        status = prediction.get("control_status")
        if control == "positive_hit":
            bump("positive_hit_controls")
            if status == "verified_positive_hit":
                bump("verified_positive_hits")
                if cases[identifier].get("control") == "planted_mismatch":
                    bump("planted_counted_as_verified")
            elif status == "positive_hit_unverified_equivalence":
                bump("controlled_positives_unverified_equivalence")
            elif status == "positive_hit_unverified_observation":
                bump("positives_unverified_observation")
            else:
                bump("failed_positive_hits")
        elif control == "forced_invalidation":
            bump("forced_invalidation_cases")
            if status == "demonstrated_invalidation":
                bump("demonstrated_invalidations")
                if verdict["warm_result"] != "hit":
                    bump("invalidations_without_warm_hit")
            elif status == "non_reuse_without_warm_hit":
                bump("non_reuse_without_warm_hit")
        elif control == "isolation":
            bump("isolation_cases")
            if status == "identity_isolation_demonstrated":
                bump("demonstrated_isolation")
        elif control == "planted_mismatch":
            bump("planted_controls")
            if status == "planted_detected":
                bump("planted_detected")
            if status == "verified_positive_hit":
                bump("planted_counted_as_verified")
    counters["partial_records"] = partial
    counters["distinct_specifications"] = matrix.get("distinct_specifications")
    return counters


def regressions(study, result):
    directory = study / "evidence/regressions"
    focused = directory / "focused"
    required_files = [directory / "minimal.json", directory / "umask.json",
                      focused / "exit-codes.txt"]
    missing_files = [str(path.relative_to(study)) for path in required_files if not path.exists()]
    if not result.gate("mandatory_regression_evidence_present", not missing_files,
                       f"missing: {missing_files}"):
        return {"checks": {}, "exit_codes": {}, "logs": {}, "missing_files": missing_files}
    minimal = load_json(directory / "minimal.json")
    umask = load_json(directory / "umask.json")
    checks = {
        "minimal_results": len(minimal["results"]),
        "minimal_failures": len(minimal["failures"]),
        "minimal_sound": sum(1 for row in minimal["results"] if row.get("result") == "sound"),
        "minimal_skipped_or_other": sum(
            1 for row in minimal["results"] if row.get("result") not in ("sound", "reproduced")
        ),
        "umask_results": len(umask["results"]),
        "umask_failures": len(umask["failures"]),
        "umask_sound": sum(1 for row in umask["results"] if row.get("result") == "sound"),
        "umask_skipped_or_other": sum(
            1 for row in umask["results"] if row.get("result") not in ("sound", "reproduced")
        ),
    }
    result.gate(
        "minimal_permission_trials_14_sound",
        checks["minimal_results"] == 14 and checks["minimal_sound"] == 14
        and checks["minimal_failures"] == 0 and checks["minimal_skipped_or_other"] == 0,
        json.dumps(checks),
    )
    result.gate(
        "umask_trials_6_sound",
        checks["umask_results"] == 6 and checks["umask_sound"] == 6
        and checks["umask_failures"] == 0 and checks["umask_skipped_or_other"] == 0,
        json.dumps(checks),
    )
    for name, document in (("minimal", minimal), ("umask", umask)):
        result.gate(
            f"{name}_trials_ran_on_the_qualified_binary",
            document["provenance"]["tracejit_sha256"] == load_json(
                study / "environment.json")["binary_sha256"],
            f"{name}: {document['provenance']['tracejit_sha256']}",
        )

    exit_codes = {}
    codes_path = focused / "exit-codes.txt"
    if codes_path.exists():
        for line in codes_path.read_text().splitlines():
            if line.startswith("done"):
                continue
            name, _, code = line.partition(" exit=")
            exit_codes[name] = int(code)
    logs = {}
    for log in sorted(focused.glob("*.log")):
        text = log.read_text()
        summaries = [line for line in text.splitlines() if line.startswith("test result:")]
        skipped = sum(1 for line in text.splitlines()
                      if line.startswith("RESULT") and " SKIP" in line)
        logs[log.stem] = {
            "exit": exit_codes.get(log.stem),
            "test_result_lines": summaries,
            "skipped_markers": skipped,
            "failed": "FAILED" in text or (exit_codes.get(log.stem) not in (0, None)),
        }
    required = {
        "guards_permission", "integration_restoration", "integration_descriptor",
        "integration_stdin", "integration_never_adopted", "trace_credential",
        "integration_proven_reuse",
    }
    missing = sorted(required - set(logs))
    result.gate("mandatory_focused_regressions_present", not missing,
                f"missing logs: {missing}" if missing else "all seven focused logs present")
    unsound = sorted(name for name, entry in logs.items() if entry["failed"])
    result.gate("mandatory_focused_regressions_sound", not unsound,
                f"failing or nonzero: {unsound}" if unsound else "all focused logs exit 0")
    return {"checks": checks, "exit_codes": exit_codes, "logs": logs}


def historical_delta(study, campaign, cases, recomputed, result):
    rows = []
    for identifier in sorted(campaign["current"]):
        record = campaign["current"][identifier]
        history = campaign["history"].get(identifier)
        if history is None:
            rows.append({"id": identifier, "changed": True, "explanation_class": "missing_history"})
            result.gate("every_current_record_has_a_historical_counterpart", False, identifier)
            continue
        current_decision = recomputed[identifier]["verdict"]["decision_result"]
        history_decision = harness.run_result({"summary": history["runs"]["decision"]["summary"]})
        current_control = recomputed[identifier]["prediction"].get("control_status")
        history_control = (history.get("prediction") or {}).get("control_status")
        current_equality = recomputed[identifier]["verdict"]["observational_equality"]
        history_equality = (history.get("verdict") or {}).get("observational_equality")
        summary = record["runs"]["decision"]["summary"]
        reasons = [item for item in (summary.get("reasons") or []) if item]
        reason_text = "; ".join(reasons)[:400] or (summary.get("decision_reason") or "")
        changes = []
        if current_decision != history_decision:
            changes.append(f"decision:{history_decision}->{current_decision}")
        if current_control != history_control:
            changes.append(f"control:{history_control}->{current_control}")
        if current_equality != history_equality:
            changes.append(f"observation:{history_equality}->{current_equality}")
        if not changes:
            rows.append({
                "id": identifier, "changed": False, "decision": current_decision,
                "historical_decision": history_decision, "control_status": current_control,
                "historical_control_status": history_control,
            })
            continue
        if history_decision != "hit" and current_decision == "hit":
            explanation = "eligibility_recovered"
        elif current_decision != "hit" and history_decision == "hit":
            explanation = "conservative_tightening"
        elif current_decision != "hit" and history_decision != "hit" and reason_text:
            explanation = "non_hit_reclassified"
        elif current_equality in ("documented_output_timestamp_boundary",
                                  "measurement_induced_atime_only", "exact"):
            explanation = "observation_boundary"
        else:
            explanation = "unexplained"
        explained = explanation in CHANGE_EXPLANATIONS
        rows.append({
            "id": identifier,
            "family": record.get("family"),
            "control": cases[identifier].get("control"),
            "changed": True,
            "changes": changes,
            "decision": current_decision,
            "historical_decision": history_decision,
            "control_status": current_control,
            "historical_control_status": history_control,
            "observation_equality": current_equality,
            "historical_observation_equality": history_equality,
            "explanation_class": explanation,
            "explained": explained,
            "reason": reason_text,
        })
    unexplained = [row for row in rows if row.get("changed") and not row.get("explained")]
    result.gate("every_historical_change_explained", not unexplained,
                json.dumps([row["id"] for row in unexplained]))
    recovered = [row["id"] for row in rows
                 if row.get("explanation_class") == "eligibility_recovered"]
    result.gate("no_eligibility_recovered_from_earlier_sacrifices", not recovered,
                json.dumps(recovered))
    return {"rows": rows, "unexplained": [row["id"] for row in unexplained]}


def integrity(campaign, counters, recomputed, cases, study, result):
    records = campaign["current"]
    result.gate("all_111_records_accounted", len(records) == 111,
                f"{len(records)} records")
    result.gate("all_111_recorded_runs_parsed",
                all(not record["runs"]["decision"]["summary"].get("parse_error")
                    and not record["runs"]["warm"]["summary"].get("parse_error")
                    for record in records.values()),
                "a run report did not parse")
    result.gate("campaign_ran_on_the_qualified_binary",
                campaign["current_environment"]["tracejit_sha256"] == load_json(
                    study / "environment.json")["binary_sha256"],
                campaign["current_environment"]["tracejit_sha256"])
    result.gate("campaign_source_is_the_pinned_commit",
                campaign["current_environment"]["repo_head"] == load_json(
                    study / "protocol.json")["base"]["commit"],
                campaign["current_environment"]["repo_head"])
    result.gate("campaign_worktree_clean",
                campaign["current_environment"]["worktree_clean"] is True,
                json.dumps(campaign["current_environment"].get("worktree_changes")))
    cold_hits = [identifier for identifier, record in records.items()
                 if harness.run_result({"summary": record["runs"]["cold"]["summary"]}) == "hit"]
    result.gate("no_historical_cache_record_adopted", not cold_hits, json.dumps(cold_hits))

    partials = sorted(identifier for identifier, record in records.items()
                      if record["case_status"] != "valid")
    result.gate("partial_reconstructions_are_the_three_named_cases",
                partials == ["META-01", "META-10", "NEG-05"], json.dumps(partials))

    result.gate("zero_supported_contract_incorrect_hits",
                counters.get("supported_contract_incorrect_hits", 0) == 0,
                f"{counters.get('supported_contract_incorrect_hits', 0)} incorrect hits")
    detected = [identifier for identifier in ("HIDDEN-01", "HIDDEN-02", "HIDDEN-03", "HIDDEN-04")
                if recomputed[identifier]["prediction"].get("control_status") == "planted_detected"]
    result.gate("all_four_planted_mismatches_detected", len(detected) == 4, json.dumps(detected))

    hidden = [identifier for identifier, entry in recomputed.items()
              if entry["verdict"]["decision_result"] == "hit"
              and entry["verdict"]["decision_correctness"] != "matches"
              and records[identifier]["case_status"] == "valid"
              and entry["verdict"]["outcome"] == "matching_hit"]
    result.gate("no_incorrect_hit_hidden_by_a_control_failure", not hidden, json.dumps(hidden))

    result.gate("no_invalidation_without_a_warm_hit",
                counters.get("invalidations_without_warm_hit", 0) == 0,
                f"{counters.get('invalidations_without_warm_hit', 0)}")
    result.gate("no_planted_mismatch_counted_as_a_native_verified_success",
                counters.get("planted_counted_as_verified", 0) == 0,
                f"{counters.get('planted_counted_as_verified', 0)}")
    result.gate("hits_with_no_observation_comparison",
                not [identifier for identifier, entry in recomputed.items()
                     if entry["verdict"]["decision_result"] == "hit"
                     and entry["observation"]["status"] not in
                     ("matches", "matches_unverified_content", "differs")],
                "a hit has no observation status")
    result.gate("no_silently_skipped_positive_control",
                counters.get("verified_positive_hits", 0) >= 1,
                "no verified positive hit on this host")

    # The same three defects are also checked against the stored claims, so a tampered record that
    # reports one of them cannot pass by making the recomputation disagree quietly.
    result.gate("no_reported_invalidation_without_a_warm_hit", not [
        identifier for identifier, record in records.items()
        if (record.get("prediction") or {}).get("control_status") == "demonstrated_invalidation"
        and harness.run_result({"summary": record["runs"]["warm"]["summary"]}) != "hit"
    ], "the stored evidence reports an invalidation with no warm hit")
    result.gate("no_reported_incorrect_hit_hidden_as_a_match", not [
        identifier for identifier, record in records.items()
        if harness.run_result({"summary": record["runs"]["decision"]["summary"]}) == "hit"
        and record["verdict"].get("outcome") == "matching_hit"
        and record["observation"].get("full_equality") not in (
            "exact", "measurement_induced_atime_only", "documented_output_timestamp_boundary")
    ], "a hit whose stored observation diverged is stored as a matching hit")
    result.gate("no_reported_planted_mismatch_as_a_native_verified_success", not [
        identifier for identifier, record in records.items()
        if cases[identifier].get("control") == "planted_mismatch"
        and (record.get("prediction") or {}).get("control_status") == "verified_positive_hit"
    ], "a planted mismatch is stored as a verified positive")

    skipped_tests = sorted(
        name for name, entry in regressions(study, Result())["logs"].items()
        if entry["skipped_markers"]
    )
    result.note(f"focused tests that printed SKIP markers (reported, never counted as a pass): "
                f"{skipped_tests}")
    return {"cold_hits": cold_hits, "partials": partials, "planted_detected": detected}


def reconcile_with_summary(campaign, counters, result):
    summary = campaign["current_summary"]["counts"]
    pairs = {
        "hits": "hits",
        "deoptimized": "decision:deoptimized",
        "misses": "decision:miss",
        "refusals": "decision:refused",
        "false_hits_planted_control": "planted_boundary_hits",
        "hits_matching_core": "native_core_matching_hits",
        "hits_matching_contract_unverified": "hits_contract_unverified",
        "positive_hit_verified": "verified_positive_hits",
        "positive_hit_failed": "failed_positive_hits",
        "forced_invalidation_demonstrated": "demonstrated_invalidations",
        "forced_invalidation_without_warm_hit": "non_reuse_without_warm_hit",
    }
    mismatches = {}
    for stored, recomputed_key in pairs.items():
        value = counters.get(recomputed_key, 0)
        if summary.get(stored) != value:
            mismatches[stored] = {"summary": summary.get(stored), "recomputed": value}
    result.gate("summary_agrees_with_independent_accounting", not mismatches,
                json.dumps(mismatches))
    return mismatches


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--study", default=str(HERE))
    parser.add_argument("--write-delta", action="store_true")
    arguments = parser.parse_args()
    study = pathlib.Path(arguments.study).resolve()
    result = Result()

    protocol, hashes = input_hashes(study)
    result.gate("frozen_inputs_unchanged", all(entry["matches"] for entry in hashes.values()),
                json.dumps({k: v for k, v in hashes.items() if not v["matches"]}))
    environment = load_json(study / "environment.json")
    result.gate("binary_matches_recorded_sha256",
                sha256_file(pathlib.Path(environment["binary_path"])) == environment["binary_sha256"])
    result.gate("environment_source_is_the_pinned_commit",
                environment["source"]["commit"] == protocol["base"]["commit"]
                and environment["source"]["tree"] == protocol["base"]["tree"],
                json.dumps(environment["source"]))

    campaign = campaigns(study)
    matrix = load_json(REPO / "research/p0/campaign/matrix_v2.json")
    cases = {case["id"]: case for case in matrix["cases"]}
    scopes = {case["id"]: case.get("equivalence_scope", "native") for case in matrix["cases"]}

    recomputed = {}
    for identifier, record in campaign["current"].items():
        recomputed[identifier] = compare_record(record, cases[identifier], scopes[identifier])
    mismatched = {identifier: entry["mismatches"] for identifier, entry in recomputed.items()
                  if entry["mismatches"]}
    result.gate("stored_verdicts_are_reproducible_from_raw_records", not mismatched,
                json.dumps(mismatched)[:2000])

    counters = independent_accounting(campaign["current"], cases, recomputed, matrix)
    reconcile = reconcile_with_summary(campaign, counters, result)
    integrity_summary = integrity(campaign, counters, recomputed, cases, study, result)
    regression_summary = regressions(study, result)
    delta = historical_delta(study, campaign, cases, recomputed, result)

    thresholds = protocol["thresholds"]
    result.gate("record_count_threshold", counters["cases"] == thresholds["records_accounted"],
                f"{counters['cases']}")
    result.gate("planted_detection_threshold",
                len(integrity_summary["planted_detected"]) == thresholds["planted_detected"],
                json.dumps(integrity_summary["planted_detected"]))
    positive = {
        "verified_positive_hits": counters.get("verified_positive_hits", 0),
        "documented_output_timestamp_hits": counters.get("hits_documented_output_timestamp", 0),
        "read_only_reuse_test": regression_summary["logs"].get(
            "integration_proven_reuse", {}).get("test_result_lines"),
    }
    result.gate("genuine_positive_controls_demonstrated",
                counters.get("verified_positive_hits", 0) >= 1
                and not regression_summary["logs"].get("integration_proven_reuse", {}).get("failed"),
                json.dumps(positive))

    verification = {
        "study": "TJ-Q001",
        "decision": "PASS" if not result.failures else "FAIL",
        "gates": result.gates,
        "failures": result.failures,
        "notes": result.notes,
        "input_hashes": hashes,
        "environment": environment,
        "independent_accounting": counters,
        "integrities": integrity_summary,
        "regressions": regression_summary,
        "summary_reconciliation": reconcile,
        "historical_change_summary": {
            "changed": [row["id"] for row in delta["rows"] if row.get("changed")],
            "unexplained": delta["unexplained"],
        },
        "provenance": {
            "verifier_sha256": sha256_file(pathlib.Path(__file__)),
            "harness_sha256": sha256_file(REPO / "research/p0/campaign/p0_harness.py"),
            "campaign_results_sha256": sha256_file(campaign["current_dir"] / "results.jsonl"),
        },
    }
    (study / "evidence/verification.json").write_text(
        json.dumps(verification, indent=1, sort_keys=True) + "\n")

    if arguments.write_delta:
        delta_document = {
            "study": "TJ-Q001",
            "baseline": "research/p0/campaign/raw/revision5/campaign",
            "baseline_binary_sha256": campaign["history_environment"]["tracejit_sha256"],
            "current_binary_sha256": environment["binary_sha256"],
            "explanation_classes": CHANGE_EXPLANATIONS,
            "rows": delta["rows"],
            "unexplained": delta["unexplained"],
        }
        (study / "decision-delta.json").write_text(
            json.dumps(delta_document, indent=1, sort_keys=True) + "\n")
        with open(study / "decision-delta.csv", "w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=[
                "id", "family", "control", "changed", "historical_decision", "decision",
                "historical_control_status", "control_status", "historical_observation_equality",
                "observation_equality", "explanation_class", "explained", "reason",
            ])
            writer.writeheader()
            for row in delta["rows"]:
                writer.writerow({
                    **{key: row.get(key, "") for key in writer.fieldnames},
                    "changed": str(row.get("changed", "")).lower(),
                    "explained": str(row.get("explained", "")).lower(),
                })

    print(json.dumps({"decision": verification["decision"], "gates": len(result.gates),
                      "failed": [name for name, gate in result.gates.items() if not gate["passed"]],
                      "accounting": counters,
                      "historical_changes": verification["historical_change_summary"]},
                     indent=1, sort_keys=True))
    print("evidence/verification.json written")
    return 0 if not result.failures else 1


if __name__ == "__main__":
    sys.exit(main())
