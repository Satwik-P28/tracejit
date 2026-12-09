#!/usr/bin/env python3
"""TJ-Q001 evidence verifier and independent accounting (review revision 2).

Reads the qualification evidence produced by the frozen protocol and its amendment, and decides
whether the evidence supports the claimed gates. It does not trust the stored verdicts, the stored
summary counts, the stored soundness labels or the stored control populations: every per-record
field it reports is recomputed from the raw run summaries and the stored workspace manifests with
the audited comparator in `p0_harness`, and every disagreement with the stored value is a failure.

Review revision 2 closes these bypasses of the first committed verifier:

* mandatory regression coverage is an exact case-and-trial inventory, so duplicating one sound
  record cannot satisfy a count;
* minimal and umask soundness is recomputed from the stored observations with the predicates the
  original harness uses, and the stored label must agree with the recomputation;
* every required focused regression needs a recorded successful exit, a parseable test-result
  summary that reports exactly one executed test, and the expected test identity; a missing exit
  code, an empty log and a zero-test execution all fail;
* both a genuine verified read-only reuse and a genuine output-producing reuse are required, and
  `RESTORE-10` is required to be the output-producing positive;
* the original revision 2-5 differential corpora are mandatory evidence with exact inventories;
* portable verification of committed evidence is separated from local authentication of an actual
  executable: the committed hash alone never authenticates an absent binary. Pass `--binary PATH`
  to authenticate the bytes the evidence names.

Usage:
  python3 research/tj-q001/verify.py --study research/tj-q001 [--binary PATH] [--write-delta]

Exit status is 0 only when every gate holds on this evidence. It writes
`evidence/verification.json` and, with `--write-delta`, `decision-delta.json` and
`decision-delta.csv`. The verifier never edits the campaign records it reads.
"""
import argparse
import csv
import hashlib
import json
import pathlib
import re
import sys
from collections import Counter

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "research/p0/campaign"))

import p0_harness as harness  # noqa: E402

DECISION_ORDER = ("hit", "deoptimized", "miss", "refused")

# --- Frozen mandatory inventories (review revision 2) -------------------------------------------

# The four groups the original assignment names, each pinned by its original test identity. The
# log file is derived from the module and the test name; the identity is the exact test path the
# runner passes to `--exact`.
FOCUSED_INVENTORY = [
    # creation-transition chronology and completeness
    ("creation_transition", "permission_admission_tests", "permission_admission_tests::"
     "a_creation_and_its_final_state_must_be_connected_by_a_recorded_transition"),
    ("creation_transition", "permission_admission_tests", "permission_admission_tests::"
     "a_valid_ordered_metadata_chain_is_accepted"),
    ("creation_transition", "permission_admission_tests", "permission_admission_tests::"
     "a_reversed_metadata_chain_is_rejected"),
    ("creation_transition", "permission_admission_tests", "permission_admission_tests::"
     "a_duplicated_metadata_occurrence_is_rejected"),
    ("creation_transition", "permission_admission_tests", "permission_admission_tests::"
     "a_metadata_occurrence_before_the_creation_is_rejected"),
    ("creation_transition", "permission_admission_tests", "permission_admission_tests::"
     "an_omitted_later_metadata_mutation_is_rejected"),
    ("creation_transition", "permission_admission_tests", "permission_admission_tests::"
     "dropping_the_creation_observation_with_its_entry_and_guard_is_detected"),
    ("creation_transition", "permission_admission_tests", "permission_admission_tests::"
     "a_lifetime_that_contradicts_the_effect_stream_is_detected"),
    # retired-inode rejection
    ("retired_inode", "lifetime_table_tests",
     "linux::lifetime_table_tests::a_retired_inode_number_is_refused_for_every_name"),
    ("retired_inode", "lifetime_table_tests",
     "linux::lifetime_table_tests::a_retired_inode_is_refused_on_already_associated_and_created_paths"),
    ("retired_inode", "linux_integration",
     "a_delete_then_recreate_that_recycles_the_inode_number_is_refused"),
    # in-place prepublication permission mutation
    ("prepublication_permission", "permission_artifact_tests", "permission_artifact_tests::"
     "an_in_place_permission_change_after_the_backup_is_refused_before_publication"),
    ("prepublication_permission", "linux_integration",
     "an_in_place_permission_mutation_after_the_backup_is_refused"),
    # destination replacement
    ("destination_replacement", "permission_artifact_tests",
     "permission_artifact_tests::publication_identity_is_checked_against_the_transaction"),
    ("destination_replacement", "permission_artifact_tests", "permission_artifact_tests::"
     "a_destination_replaced_after_the_backup_is_refused_before_publication"),
]

MINIMAL_CASES = ("FD-06", "PROC-01", "PROC-03", "PROC-04", "PROC-08", "RESTORE-02", "RESTORE-03")
MINIMAL_NATIVE_MODE = {
    "FD-06": "0600", "PROC-01": "0600", "PROC-03": "0664", "PROC-04": "0644",
    "PROC-08": "0600", "RESTORE-02": "0644", "RESTORE-03": "0755",
}
UMASK_CASES = ("R-UMASK-BITS-07111", "R-UMASK-BITS-07777", "R-UMASK-RETURN")
UMASK_EXPECTED = {
    "R-UMASK-BITS-07111": {"mode": "0666", "stdout": "previous=022\n"},
    "R-UMASK-BITS-07777": {"mode": "0000", "stdout": "previous=022\n"},
    "R-UMASK-RETURN": {"mode": None, "stdout": None},
}
TRIALS = (1, 2)

# The original differential corpora the reviewer named. Each file carries its own case list; the
# inventory below is the authority, and a corpus that lost or duplicated a case fails.
DIFFERENTIAL = {
    "revision2": {
        "file": "revision2.json",
        "cases": ("R2-B1-MODE", "R2-B1-ACCESS", "R2-B1-OWNER", "R2-B3-RENAME-SOURCE",
                  "R2-B3-RENAME-DEST", "R2-B6-SETUID-EXEC", "R2-B7-ACL-OUTPUT",
                  "R2-INVAL-DELETE", "R2-POS-CREATE", "R2-POS-UMASK"),
        "privilege_skips": ("R2-B1-OWNER",),
    },
    "revision3": {
        "file": "revision3.json",
        "cases": ("R3-B1-READONLY", "R3-B1-SPECIAL"),
        "privilege_skips": (),
    },
    "revision4": {
        "file": "revision4.json",
        "cases": ("R4-B5-RETIRED-CREATE", "R4-B7-PREPUBLICATION"),
        "privilege_skips": (),
    },
    "revision5": {
        "file": "revision5.json",
        "cases": ("R5-B7-PREPUBLICATION-PERMISSION",),
        "privilege_skips": (),
    },
}

# Source locations that support the historical reconciliation. A change classified as
# `ineligibility_reporting` is only explained if the merged tree still contains this branch.
REFUSAL_SOURCE = "crates/tracejit-core/src/lib.rs"
REFUSAL_MARKERS = (
    '"the record is {:?} and is not eligible for reuse; retracing"',
    "CacheDecision::Executed",
    "CacheDecision::Ineligible",
)
HISTORICAL_LABEL = "cached execution deoptimized"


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


def normalise_reason(text):
    """Drop the scratch root from a reason so two hosts' paths compare equal."""
    return re.sub(r"/workspace/[^\s()]+?/scratch/work/([^\s()]+)", r"<scratch>/\1", text or "")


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


def amendment(study, protocol, result):
    """The appended amendment, and the inputs it adds. Revision 1 is never rewritten."""
    if not result.gate("protocol_amendment_present", bool(protocol.get("amendments")),
                       "protocol.json has no appended amendment"):
        return None
    entries = protocol["amendments"]
    declared = entries[-1]
    omission = " ".join([declared.get("reason", ""), *declared.get("notes", [])]).lower()
    covered = all(term in omission for term in ("omitted", "revision 2", "differential"))
    result.gate("amendment_records_the_omission", covered and declared.get("revision", 0) > 1,
                json.dumps({"revision": declared.get("revision"), "reason": declared.get("reason")}))
    observed = {}
    for relative, expected in (declared.get("inputs_sha256") or {}).items():
        path = REPO / relative
        actual = sha256_file(path) if path.exists() else None
        observed[relative] = {"expected": expected, "observed": actual, "matches": actual == expected}
    result.gate("amendment_inputs_unchanged",
                bool(observed) and all(entry["matches"] for entry in observed.values()),
                json.dumps({key: value for key, value in observed.items() if not value["matches"]}))
    return {"declared": declared, "hashes": observed}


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
    reuse = {
        identifier for identifier, entry in recomputed.items()
        if records[identifier]["case_status"] == "valid"
        and entry["verdict"]["decision_result"] == "hit"
        and entry["prediction"].get("control_status") == "verified_positive_hit"
        and entry["verdict"]["observational_status"] == "verified"
    }
    counters["verified_read_only_reuse"] = sorted(
        identifier for identifier in reuse
        if not records[identifier]["written_paths"]
        and not records[identifier]["oracle_written_paths"])
    counters["verified_output_producing_reuse"] = sorted(
        identifier for identifier in reuse if records[identifier]["written_paths"])
    return counters


def inventory(rows, expected, identifier="id", trial="trial"):
    """Exact multiset comparison: a duplicated record is as fatal as a missing one."""
    seen = Counter((row.get(identifier), row.get(trial)) for row in rows)
    required = Counter(expected)
    return {
        "missing": sorted(set(required) - set(seen)),
        "duplicate": sorted(key for key, count in seen.items() if count > 1),
        "extra": sorted(set(seen) - set(required)),
        "count": len(rows),
    }


def minimal_sound(record):
    """Recompute the original `sound_trial_accepts` predicate from the stored observations."""
    decision = record.get("decision") or {}
    observed = record.get("decision_observation") or {}
    oracle = record.get("oracle_observation") or {}
    reasons = []
    if not observed.get("present") or not oracle.get("present"):
        reasons.append("expected output missing")
    if decision.get("kind") not in ("Reused", "Executed"):
        reasons.append(f"kind {decision.get('kind')!r}")
    if oracle.get("exit") != 0:
        reasons.append(f"oracle exit {oracle.get('exit')!r}")
    for field in ("exit", "stdout", "stderr", "content_sha256", "mode"):
        if observed.get(field) != oracle.get(field):
            reasons.append(f"{field} differs")
    expected = MINIMAL_NATIVE_MODE.get(record.get("id"))
    if expected and oracle.get("mode") != expected:
        reasons.append(f"oracle mode {oracle.get('mode')!r} != {expected}")
    return reasons


def umask_sound(record):
    """Recompute the umask acceptance predicate from the stored streams and modes."""
    reasons = []
    if record.get("decision_kind") not in ("Reused", "Executed"):
        reasons.append(f"kind {record.get('decision_kind')!r}")
    if record.get("decision_stdout") != record.get("oracle_stdout"):
        reasons.append("stdout differs")
    if record.get("decision_mode") != record.get("oracle_mode"):
        reasons.append("mode differs")
    recomputed = (record.get("decision_stdout") == record.get("oracle_stdout")
                  and record.get("decision_mode") == record.get("oracle_mode"))
    if record.get("matches") is not recomputed:
        reasons.append(f"stored matches {record.get('matches')!r} disagrees with the fields")
    expected = UMASK_EXPECTED.get(record.get("id"), {})
    if expected.get("mode") and (record.get("decision_mode") != expected["mode"]
                                 or record.get("oracle_mode") != expected["mode"]):
        reasons.append(f"mode {record.get('oracle_mode')!r} != {expected['mode']}")
    if expected.get("stdout") and record.get("oracle_stdout") != expected["stdout"]:
        reasons.append(f"stdout {record.get('oracle_stdout')!r} != {expected['stdout']!r}")
    return reasons


def regression_files(study, result):
    directory = study / "evidence/regressions"
    focused = directory / "focused"
    required_files = [directory / "minimal.json", directory / "umask.json",
                      focused / "exit-codes.txt", focused / "provenance.json"]
    missing_files = [str(path.relative_to(study)) for path in required_files if not path.exists()]
    result.gate("mandatory_regression_evidence_present", not missing_files,
                f"missing: {missing_files}")
    return directory, focused, not missing_files


def trial_inventories(study, directory, result):
    """Exact case-and-trial inventories and recomputed soundness for the two trial suites."""
    expected_minimal = Counter((case, trial) for case in MINIMAL_CASES for trial in TRIALS)
    expected_umask = Counter((case, trial) for case in UMASK_CASES for trial in TRIALS)
    minimal = load_json(directory / "minimal.json")
    umask = load_json(directory / "umask.json")
    summary = {"minimal": {}, "umask": {}}

    minimal_rows = minimal.get("results") or []
    found = inventory(minimal_rows, expected_minimal)
    result.gate("mandatory_minimal_inventory_exact",
                not found["missing"] and not found["duplicate"] and not found["extra"]
                and len(minimal_rows) == 14,
                json.dumps(found))
    recomputed = {}
    for row in minimal_rows:
        reasons = minimal_sound(row)
        recomputed[(row.get("id"), row.get("trial"))] = reasons
    unsound = {f"{key[0]}/{key[1]}": reasons for key, reasons in recomputed.items() if reasons}
    label_mismatch = [f"{row.get('id')}/{row.get('trial')}"
                      for row in minimal_rows
                      if (row.get("result") == "sound") != (not recomputed[(row.get("id"), row.get("trial"))])]
    result.gate("minimal_permission_trials_14_sound",
                not unsound and not label_mismatch and not minimal.get("failures")
                and len(minimal_rows) == 14,
                json.dumps({"unsound": unsound, "label_mismatch": label_mismatch,
                            "failures": len(minimal.get("failures") or [])}))
    summary["minimal"] = {"inventory": found, "unsound": unsound,
                          "label_mismatch": label_mismatch, "rows": len(minimal_rows)}

    umask_rows = umask.get("results") or []
    found = inventory(umask_rows, expected_umask)
    result.gate("mandatory_umask_inventory_exact",
                not found["missing"] and not found["duplicate"] and not found["extra"]
                and len(umask_rows) == 6,
                json.dumps(found))
    recomputed = {}
    for row in umask_rows:
        recomputed[(row.get("id"), row.get("trial"))] = umask_sound(row)
    unsound = {f"{key[0]}/{key[1]}": reasons for key, reasons in recomputed.items() if reasons}
    label_mismatch = [f"{row.get('id')}/{row.get('trial')}"
                      for row in umask_rows
                      if (row.get("result") == "sound") != (not recomputed[(row.get("id"), row.get("trial"))])]
    result.gate("umask_trials_6_sound",
                not unsound and not label_mismatch and not umask.get("failures")
                and len(umask_rows) == 6,
                json.dumps({"unsound": unsound, "label_mismatch": label_mismatch,
                            "failures": len(umask.get("failures") or [])}))
    summary["umask"] = {"inventory": found, "unsound": unsound,
                        "label_mismatch": label_mismatch, "rows": len(umask_rows)}

    environment = load_json(study / "environment.json")
    for name, document in (("minimal", minimal), ("umask", umask)):
        result.gate(
            f"{name}_trials_ran_on_the_qualified_binary",
            document["provenance"]["tracejit_sha256"] == environment["binary_sha256"]
            and all(row.get("provenance", {}).get("tracejit_sha256")
                    == environment["binary_sha256"] for row in document["results"]),
            f"{name}: {document['provenance']['tracejit_sha256']}",
        )
    return summary


def focused_regressions(study, focused, result):
    """Each required identity must have its own log, exit code and exactly one executed test."""
    entries = []
    for area, module, identity in FOCUSED_INVENTORY:
        entries.append({"area": area, "module": module, "identity": identity,
                        "log": f"{module}__{identity.split('::')[-1]}.log"})
    present = sorted(path.name for path in focused.glob("*.log"))
    expected = sorted(entry["log"] for entry in entries)
    result.gate("mandatory_focused_inventory_present", present == expected,
                json.dumps({"missing": sorted(set(expected) - set(present)),
                            "extra": sorted(set(present) - set(expected))}))

    codes = {}
    for line in (focused / "exit-codes.txt").read_text().splitlines():
        name, _, value = line.partition(" exit=")
        if value:
            try:
                codes[name] = int(value)
            except ValueError:
                codes[name] = None
    missing_exit = sorted(entry["log"][:-4] for entry in entries
                          if not isinstance(codes.get(entry["log"][:-4]), int))
    result.gate("focused_exit_codes_recorded", not missing_exit,
                f"missing exit code: {missing_exit}")

    parse = {}
    for entry in entries:
        path = focused / entry["log"]
        text = path.read_text() if path.exists() else ""
        lines = [line for line in text.splitlines() if line.startswith("test result:")]
        body = [line for line in text.splitlines()
                if line.strip() and not line.startswith("#")]
        parse[entry["log"]] = {"exists": path.exists(), "bytes": len(text),
                               "summaries": lines, "body_lines": len(body)}
    empty = sorted(name for name, entry in parse.items()
                   if not entry["exists"] or entry["bytes"] == 0 or entry["body_lines"] == 0
                   or len(entry["summaries"]) != 1)
    result.gate("focused_logs_nonempty_and_parse", not empty,
                f"empty or unparseable: {empty}")

    executed = {}
    for entry in entries:
        summaries = parse[entry["log"]]["summaries"]
        passed = 0
        match = re.search(r"(\d+) passed; (\d+) failed; (\d+) ignored", summaries[0]) \
            if summaries else None
        if match:
            passed = int(match.group(1))
        executed[entry["log"]] = passed
    zero = sorted(name for name, passed in executed.items() if passed != 1)
    result.gate("focused_tests_executed", not zero,
                f"executed test count is not exactly one: {zero}")

    identity_errors = {}
    for entry in entries:
        text = (focused / entry["log"]).read_text() if (focused / entry["log"]).exists() else ""
        header = next((line[len("# identity: "):] for line in text.splitlines()
                       if line.startswith("# identity: ")), None)
        ran = re.search(rf"^test {re.escape(entry['identity'])} \.\.\. ok$", text, re.MULTILINE)
        if header != entry["identity"] or not ran:
            identity_errors[entry["log"]] = {"header": header, "ran_expected_identity": bool(ran)}
    result.gate("focused_identities_recorded", not identity_errors, json.dumps(identity_errors))

    unsound = sorted(entry["log"] for entry in entries
                     if codes.get(entry["log"][:-4]) != 0
                     or "FAILED" in (focused / entry["log"]).read_text()
                     or "panicked at" in (focused / entry["log"]).read_text())
    result.gate("mandatory_focused_regressions_sound", not unsound,
                f"failing or nonzero: {unsound}")
    return {"entries": entries, "exit_codes": codes, "executed": executed,
            "parse": parse, "unsound": unsound}


def differential_evidence(study, protocol, amendment_entry, result):
    """The original revision 2-5 corpora, with exact inventories and pinned provenance."""
    directory = study / "evidence/differential"
    files = {name: directory / spec["file"] for name, spec in DIFFERENTIAL.items()}
    missing = sorted(str(path.relative_to(study)) for path in files.values() if not path.exists())
    if not result.gate("differential_evidence_present", not missing, f"missing: {missing}"):
        return {}
    environment = load_json(study / "environment.json")
    base = protocol["base"]
    summary = {}
    inventories = {}
    unsound = {}
    provenance_errors = {}
    for name, spec in DIFFERENTIAL.items():
        document = load_json(files[name])
        rows = document.get("results") or document.get("trials") or []
        expected = Counter((case, trial) for case in spec["cases"] for trial in TRIALS)
        found = inventory(rows, expected)
        inventories[name] = found
        for row in rows:
            result_name = row.get("result")
            allowed_skip = result_name == "skipped" and row.get("id") in spec["privilege_skips"]
            if result_name != "sound" and not allowed_skip:
                unsound[f"{name}:{row.get('id')}/{row.get('trial')}"] = result_name
        if document.get("failures"):
            unsound[f"{name}:failures"] = document["failures"]
        provenance = document.get("provenance") or {}
        if (provenance.get("binary_sha256") != environment["binary_sha256"]
                or provenance.get("git_head") != base["commit"]
                or provenance.get("git_status_clean") is not True):
            provenance_errors[name] = {key: provenance.get(key) for key in
                                       ("binary_sha256", "git_head", "git_status_clean")}
        summary[name] = {"rows": len(rows), "skipped": sum(
            1 for row in rows if row.get("result") == "skipped")}
    result.gate("differential_inventories_exact",
                all(not found["missing"] and not found["duplicate"] and not found["extra"]
                    for found in inventories.values()),
                json.dumps(inventories))
    result.gate("differential_trials_sound", not unsound, json.dumps(unsound))
    result.gate("differential_ran_on_the_qualified_binary", not provenance_errors,
                json.dumps(provenance_errors))
    if amendment_entry:
        provenance = load_json(files["revision4"]).get("provenance") or {}
        expected_driver = amendment_entry["hashes"].get(
            "research/p0/campaign/revision4_driver.c", {}).get("expected")
        result.gate("differential_fixture_source_pinned",
                    expected_driver is None or provenance.get("driver_source_sha256") == expected_driver,
                    f"revision4 driver source: {provenance.get('driver_source_sha256')}")
    summary["inventories"] = inventories
    summary["unsound"] = unsound
    summary["provenance_errors"] = provenance_errors
    return summary


def positive_controls(counters, regression_summary, result):
    read_only = counters.get("verified_read_only_reuse") or []
    output = counters.get("verified_output_producing_reuse") or []
    result.gate("read_only_positive_control", bool(read_only),
                f"verified read-only reuse: {read_only[:5]}")
    result.gate("output_producing_positive_control",
                "RESTORE-10" in output,
                json.dumps({"output_producing": output, "RESTORE-10_present": "RESTORE-10" in output}))
    result.gate("genuine_positive_controls_demonstrated",
                bool(read_only) and "RESTORE-10" in output
                and not regression_summary["unsound"],
                json.dumps({"read_only": len(read_only), "output": len(output)}))


def stage(record, name):
    summary = record["runs"][name]["summary"]
    return {
        "kind": summary.get("kind"),
        "cache_decision": summary.get("cache_decision"),
        "classification": summary.get("classification"),
        "eligible_for_reuse": summary.get("eligible_for_reuse"),
        "decision_reason": summary.get("decision_reason"),
        "reasons": [item for item in (summary.get("reasons") or []) if item],
    }


def historical_delta(study, campaign, cases, recomputed, result):
    """Reconcile every changed record. A change is only explained by a named mechanism."""
    source = REPO / REFUSAL_SOURCE
    source_text = source.read_text() if source.exists() else ""
    sources_present = all(marker in source_text for marker in REFUSAL_MARKERS)
    result.gate("historical_reconciliation_sources_exist", sources_present,
                f"{REFUSAL_SOURCE} is missing one of {REFUSAL_MARKERS}")
    current_environment = campaign["current_environment"]
    history_environment = campaign["history_environment"]
    comparable = (
        current_environment.get("kernel_release") == history_environment.get("kernel_release")
        and current_environment.get("python") == history_environment.get("python")
        and current_environment.get("worktree_clean") is True
        and history_environment.get("worktree_clean") is True
    )
    result.gate("historical_environments_comparable", comparable,
                json.dumps({"current": current_environment.get("kernel_release"),
                            "historical": history_environment.get("kernel_release")}))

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
        current_cold = stage(record, "cold")
        history_cold = stage(history, "cold")
        current_warm = stage(record, "warm")
        history_warm = stage(history, "warm")
        current_decision_stage = stage(record, "decision")
        history_decision_stage = stage(history, "decision")
        changes = []
        if current_decision != history_decision:
            changes.append(f"decision:{history_decision}->{current_decision}")
        if current_control != history_control:
            changes.append(f"control:{history_control}->{current_control}")
        if current_equality != history_equality:
            changes.append(f"observation:{history_equality}->{current_equality}")
        base_row = {
            "id": identifier,
            "family": record.get("family"),
            "control": cases[identifier].get("control"),
            "changed": bool(changes),
            "changes": changes,
            "decision": current_decision,
            "historical_decision": history_decision,
            "control_status": current_control,
            "historical_control_status": history_control,
            "observation_equality": current_equality,
            "historical_observation_equality": history_equality,
            "cold": current_cold,
            "historical_cold": history_cold,
            "warm": current_warm,
            "historical_warm": history_warm,
            "decision_stage": current_decision_stage,
            "historical_decision_stage": history_decision_stage,
            "reason": current_decision_stage.get("decision_reason") or "",
            "historical_reason": history_decision_stage.get("decision_reason") or "",
            "environment": {
                "kernel_same": current_environment.get("kernel_release")
                == history_environment.get("kernel_release"),
                "python_same": current_environment.get("python") == history_environment.get("python"),
                "matrix_sha256": load_json(REPO / "research/p0/campaign/matrix_v2.json").get("sha256"),
                "historical_binary_sha256": campaign["history_environment"].get("tracejit_sha256"),
                "current_binary_sha256": current_environment.get("tracejit_sha256"),
                "path_only_difference": True,
            },
        }
        if not changes:
            base_row["explanation_class"] = None
            base_row["explained"] = True
            rows.append(base_row)
            continue
        explanation = classify_change(base_row)
        base_row["explanation_class"] = explanation["class"]
        base_row["explained"] = explanation["explained"]
        base_row["source_location"] = explanation["source"]
        base_row["note"] = explanation["note"]
        rows.append(base_row)

    unexplained = [row for row in rows if row.get("changed") and not row.get("explained")]
    result.gate("every_historical_change_explained", not unexplained,
                json.dumps({row["id"]: row.get("explanation_class") for row in unexplained}))
    recovered = [row["id"] for row in rows
                 if row.get("explanation_class") == "eligibility_recovered"]
    result.gate("no_eligibility_recovered_from_earlier_sacrifices", not recovered,
                json.dumps(recovered))
    incomplete = [row["id"] for row in rows if row.get("changed") and not all(
        key in row for key in ("cold", "historical_cold", "warm", "historical_warm",
                               "decision_stage", "historical_decision_stage", "environment"))]
    result.gate("historical_reconciliation_complete", not incomplete, json.dumps(incomplete))
    return {"rows": rows, "unexplained": [row["id"] for row in unexplained]}


def classify_change(row):
    """Classify one changed record. Only a named mechanism explains a non-hit change."""
    current = row["decision"]
    historical = row["historical_decision"]
    if historical != "hit" and current == "hit":
        return {"class": "eligibility_recovered", "explained": False,
                "source": "", "note": "a record became a cache hit; this is never explained here"}
    if historical == "hit" and current != "hit":
        return {"class": "conservative_tightening", "explained": True,
                "source": "admission rule", "note": "the decision moved away from a cache hit"}
    same_warm = (row["warm"]["cache_decision"] == row["historical_warm"]["cache_decision"]
                 and row["warm"]["classification"] == row["historical_warm"]["classification"]
                 and row["warm"]["eligible_for_reuse"] == row["historical_warm"]["eligible_for_reuse"]
                 and normalise_reason(row["warm"].get("reasons", [""])[0] if row["warm"].get("reasons")
                                      else "") == normalise_reason(
                     row["historical_warm"].get("reasons", [""])[0]
                     if row["historical_warm"].get("reasons") else ""))
    same_cold = (row["cold"]["classification"] == row["historical_cold"]["classification"]
                 and row["cold"]["eligible_for_reuse"] == row["historical_cold"]["eligible_for_reuse"])
    names_ineligibility = ("is not eligible for reuse" in (row["reason"] or "")
                           and "the record is" in (row["reason"] or ""))
    historical_label = (row["historical_reason"] or "") == HISTORICAL_LABEL
    if (historical == "deoptimized" and current in ("refused", "miss")
            and same_warm and same_cold and names_ineligibility and historical_label
            and row["observation_equality"] == row["historical_observation_equality"]
            and row["control_status"] == row["historical_control_status"]):
        return {
            "class": "ineligibility_reporting",
            "explained": True,
            "source": (f"{REFUSAL_SOURCE}:589-606 records the refusal and "
                       f"{REFUSAL_SOURCE}:1501-1509 labels the executed retrace "
                       "Executed/Ineligible; the reviewed r5 binary set `last_deopt_reason` for the "
                       "same un-reusable record and reported it as Deoptimized "
                       "(diff 143a45a..3fe2d399, last_deopt_reason vs record_refusal)"),
            "note": ("the same un-reusable warm record is still declined; only the stage that "
                     "reports the decline changed, from a deoptimisation label to a recorded "
                     "refusal or a plain retrace"),
        }
    return {"class": "unexplained", "explained": False, "source": "",
            "note": "the recorded reason does not name a mechanism that accounts for the change"}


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


def binary_authentication(study, environment, path, result):
    """Local authentication of the executable bytes, or an explicit statement that it was skipped."""
    declared = environment.get("binary_sha256") or ""
    result.gate("binary_sha256_declared", len(declared) == 64
                and all(character in "0123456789abcdef" for character in declared), declared)
    if path is None:
        result.gate("binary_authentication_declared", True,
                    "portable verification: the committed evidence was checked, the executable was "
                    "not present and its bytes were not authenticated")
        return {"performed": False, "mode": "portable", "declared": declared,
                "detail": "the committed hash declares the build; it does not authenticate bytes"}
    candidate = pathlib.Path(path)
    actual = sha256_file(candidate) if candidate.is_file() else None
    matches = actual == declared
    result.gate("local_binary_matches_recorded_sha256", matches,
                json.dumps({"path": str(candidate), "actual": actual, "declared": declared}))
    return {"performed": True, "mode": "local", "path": str(candidate), "actual": actual,
            "declared": declared, "matches": matches}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--study", default=str(HERE))
    parser.add_argument("--binary", help="authenticate these bytes against environment.json")
    parser.add_argument("--write-delta", action="store_true")
    arguments = parser.parse_args()
    study = pathlib.Path(arguments.study).resolve()
    result = Result()

    protocol, hashes = input_hashes(study)
    result.gate("frozen_inputs_unchanged", all(entry["matches"] for entry in hashes.values()),
                json.dumps({k: v for k, v in hashes.items() if not v["matches"]}))
    amendment_entry = amendment(study, protocol, result)
    environment = load_json(study / "environment.json")
    authentication = binary_authentication(study, environment, arguments.binary, result)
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
    directory, focused, complete = regression_files(study, result)
    trials = trial_inventories(study, directory, result) if complete else {}
    focused_summary = focused_regressions(study, focused, result) if complete else {"unsound": ["missing"]}
    differential = differential_evidence(study, protocol, amendment_entry, result)
    delta = historical_delta(study, campaign, cases, recomputed, result)
    positive_controls(counters, focused_summary, result)

    thresholds = protocol["thresholds"]
    result.gate("record_count_threshold", counters["cases"] == thresholds["records_accounted"],
                f"{counters['cases']}")
    result.gate("planted_detection_threshold",
                len(integrity_summary["planted_detected"]) == thresholds["planted_detected"],
                json.dumps(integrity_summary["planted_detected"]))
    unamended = sorted(entry["log"] for entry in focused_summary.get("entries", [])
                       if focused_summary.get("exit_codes", {}).get(entry["log"][:-4], 1) != 0)
    result.gate("positive_controls_threshold",
                bool(counters.get("verified_read_only_reuse"))
                and "RESTORE-10" in (counters.get("verified_output_producing_reuse") or [])
                and not unamended, json.dumps({"read_only": len(
                    counters.get("verified_read_only_reuse") or []), "output": len(
                    counters.get("verified_output_producing_reuse") or [])}))
    skipped = sorted(entry["log"] for entry in focused_summary.get("entries", [])
                     if "SKIP" in (focused / entry["log"]).read_text()) \
        if focused_summary.get("entries") else []
    result.note(f"focused tests that printed SKIP markers (reported, never counted as a pass): {skipped}")

    verification = {
        "study": "TJ-Q001",
        "verifier_revision": 2,
        "decision": "PASS" if not result.failures else "FAIL",
        "gates": result.gates,
        "failures": result.failures,
        "notes": result.notes,
        "input_hashes": hashes,
        "amendment": amendment_entry["declared"] if amendment_entry else None,
        "environment": environment,
        "binary_authentication": authentication,
        "independent_accounting": counters,
        "integrities": integrity_summary,
        "trials": trials,
        "focused_regressions": focused_summary,
        "differential": differential,
        "summary_reconciliation": reconcile,
        "historical_change_summary": {
            "changed": [row["id"] for row in delta["rows"] if row.get("changed")],
            "classes": {row["id"]: row.get("explanation_class")
                        for row in delta["rows"] if row.get("changed")},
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
            "explanation_classes": {
                "conservative_tightening": "the decision moved away from a cache hit",
                "ineligibility_reporting": ("the same un-reusable record is now reported as a "
                                            "refused or missed retrace instead of a deoptimisation"),
                "eligibility_recovered": "never explained: the record became a hit",
                "unexplained": "no named mechanism accounts for the change",
            },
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
                "historical_reason", "source_location",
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
