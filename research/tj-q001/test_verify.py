#!/usr/bin/env python3
"""Tampering tests for `verify.py` (review revision 2).

Each case copies the qualification evidence into a scratch study directory, damages exactly one
artifact in one of the ways the reviewer named, runs the real verifier against the damaged copy,
and requires a non-zero exit with the gate that should have caught it. The unmodified copy must
pass, so a verifier that fails everything cannot pass this test either.

The five original cases are kept. Review revision 2 adds the bypasses it closed: a duplicated
mandatory trial set, an empty focused log, a missing focused exit code, a zero-test execution, a
missing output-producing positive control and missing earlier differential corpus evidence. The
verifier runs in portable mode here: the committed evidence is checked, no executable is needed.

Run: python3 research/tj-q001/test_verify.py
"""
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
VERIFY = HERE / "verify.py"
EVIDENCE = HERE / "evidence"


def copy_study(destination):
    destination.mkdir(parents=True)
    for name in ("protocol.json", "environment.json"):
        shutil.copy2(HERE / name, destination / name)
    campaign = destination / "evidence/campaign"
    campaign.mkdir(parents=True)
    for name in ("results.jsonl", "summary.json", "environment.json"):
        shutil.copy2(EVIDENCE / "campaign" / name, campaign / name)
    regressions = destination / "evidence/regressions"
    regressions.mkdir(parents=True)
    for name in ("minimal.json", "umask.json"):
        shutil.copy2(EVIDENCE / "regressions" / name, regressions / name)
    focused = regressions / "focused"
    focused.mkdir(parents=True)
    for path in (EVIDENCE / "regressions/focused").iterdir():
        if path.is_file():
            shutil.copy2(path, focused / path.name)
    differential = destination / "evidence/differential"
    differential.mkdir(parents=True)
    for path in (EVIDENCE / "differential").glob("*.json"):
        shutil.copy2(path, differential / path.name)
    return destination


def load_records(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def dump_records(path, records):
    path.write_text("".join(json.dumps(record, sort_keys=True) + "\n" for record in records))


def tamper_skipped_trial(study):
    """A skipped trial left in the evidence is never a positive pass."""
    path = study / "evidence/regressions/minimal.json"
    document = json.loads(path.read_text())
    document["results"][0]["result"] = "skipped"
    path.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n")
    return "minimal_permission_trials_14_sound"


def tamper_invalidation_without_warm_hit(study):
    """A reported invalidation whose warm run never hit."""
    path = study / "evidence/campaign/results.jsonl"
    records = load_records(path)
    target = next(record for record in records
                  if (record.get("prediction") or {}).get("control_status")
                  == "demonstrated_invalidation")
    target["runs"]["warm"]["summary"]["kind"] = "Executed"
    target["runs"]["warm"]["summary"]["cache_decision"] = "Ineligible"
    dump_records(path, records)
    return "no_reported_invalidation_without_a_warm_hit"


def tamper_hidden_incorrect_hit(study):
    """A diverged hit stored as a matching hit, with the control failure kept aside."""
    path = study / "evidence/campaign/results.jsonl"
    records = load_records(path)
    target = next(record for record in records if record["verdict"]["outcome"] == "false_hit_boundary")
    target["verdict"]["outcome"] = "matching_hit"
    target["verdict"]["decision_correctness"] = "matches"
    dump_records(path, records)
    return "no_reported_incorrect_hit_hidden_as_a_match"


def tamper_planted_as_verified_success(study):
    """A planted mismatch reported as a native verified positive."""
    path = study / "evidence/campaign/results.jsonl"
    records = load_records(path)
    target = next(record for record in records if record["id"] == "HIDDEN-01")
    target["prediction"]["control_status"] = "verified_positive_hit"
    target["prediction"]["control_satisfied"] = True
    dump_records(path, records)
    return "no_reported_planted_mismatch_as_a_native_verified_success"


def tamper_missing_regression(study):
    """A mandatory regression result that is simply absent."""
    (study / "evidence/regressions/umask.json").unlink()
    return "mandatory_regression_evidence_present"


def tamper_duplicated_trials(study):
    """Fourteen copies of one sound record do not satisfy the fourteen-trial inventory."""
    path = study / "evidence/regressions/minimal.json"
    document = json.loads(path.read_text())
    template = next(row for row in document["results"] if row.get("result") == "sound")
    document["results"] = [dict(template) for _ in range(14)]
    path.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n")
    return "mandatory_minimal_inventory_exact"


def tamper_empty_focused_log(study):
    """An empty focused log is not evidence that a test ran."""
    log = next((study / "evidence/regressions/focused").glob("*.log"))
    log.write_text("")
    return "focused_logs_nonempty_and_parse"


def tamper_missing_focused_exit(study):
    """A focused log with no recorded exit code cannot be counted as a pass."""
    path = study / "evidence/regressions/focused/exit-codes.txt"
    lines = [line for line in path.read_text().splitlines() if line.startswith("done")]
    first = next(line for line in path.read_text().splitlines() if " exit=" in line)
    path.write_text("\n".join([line for line in path.read_text().splitlines() if line != first] + lines) + "\n")
    return "focused_exit_codes_recorded"


def tamper_zero_executed_tests(study):
    """A log that reports zero executed tests is not a passing regression."""
    log = next((study / "evidence/regressions/focused").glob("*.log"))
    text = log.read_text()
    lines = []
    for line in text.splitlines():
        if line.startswith("test result:"):
            lines.append("test result: ok. 0 passed; 0 failed; 0 ignored; 0 measured; 1 filtered out; finished in 0.00s")
        elif line.startswith("test ") and line.endswith(" ... ok"):
            continue
        else:
            lines.append(line)
    log.write_text("\n".join(lines) + "\n")
    return "focused_tests_executed"


def tamper_missing_output_positive(study):
    """Removing the only output-producing positive control must be caught."""
    path = study / "evidence/campaign/results.jsonl"
    records = [record for record in load_records(path) if record["id"] != "RESTORE-10"]
    dump_records(path, records)
    return "output_producing_positive_control"


def tamper_missing_differential(study):
    """The earlier differential corpus is mandatory evidence."""
    (study / "evidence/differential/revision5.json").unlink()
    return "differential_evidence_present"


CASES = [
    ("skipped_trial_counted_as_pass", tamper_skipped_trial),
    ("invalidation_without_warm_hit", tamper_invalidation_without_warm_hit),
    ("incorrect_hit_hidden_by_control_failure", tamper_hidden_incorrect_hit),
    ("planted_mismatch_as_verified_success", tamper_planted_as_verified_success),
    ("missing_mandatory_regression", tamper_missing_regression),
    ("duplicated_mandatory_trials", tamper_duplicated_trials),
    ("empty_focused_log", tamper_empty_focused_log),
    ("missing_focused_exit_code", tamper_missing_focused_exit),
    ("zero_executed_tests", tamper_zero_executed_tests),
    ("missing_output_producing_positive", tamper_missing_output_positive),
    ("missing_differential_corpus", tamper_missing_differential),
]


def run_verify(study):
    completed = subprocess.run(
        [sys.executable, str(VERIFY), "--study", str(study)],
        capture_output=True, text=True, timeout=300,
    )
    failed = []
    try:
        document, _ = json.JSONDecoder().raw_decode(completed.stdout)
        failed = document.get("failed") or []
    except Exception:  # noqa: BLE001 - a crash is itself a failure to report
        return completed.returncode, failed, completed.stdout + completed.stderr
    return completed.returncode, failed, ""


def main():
    failures = []
    results = []
    with tempfile.TemporaryDirectory(prefix="tj-q001-tamper-") as temporary:
        root = pathlib.Path(temporary)

        clean = copy_study(root / "clean")
        code, failed, output = run_verify(clean)
        results.append({"case": "unmodified_evidence", "exit": code, "failed_gates": failed})
        if code != 0:
            failures.append(f"unmodified evidence did not pass: {code} {failed} {output[:400]}")

        for name, tamper in CASES:
            study = copy_study(root / name)
            expected_gate = tamper(study)
            code, failed, output = run_verify(study)
            rejected = code != 0
            named = expected_gate in failed
            results.append({
                "case": name, "expected_gate": expected_gate, "exit": code,
                "failed_gates": failed, "rejected": rejected, "named_gate": named,
            })
            if not rejected:
                failures.append(f"{name}: tampered evidence was accepted")
            elif not named:
                failures.append(f"{name}: rejected, but {expected_gate} did not fire: {failed}")

    document = {"cases": results, "failures": failures,
                "all_tampered_copies_rejected": not failures}
    (HERE / "evidence/verifier-tamper-tests.json").write_text(
        json.dumps(document, indent=1, sort_keys=True) + "\n")
    for entry in results:
        print(json.dumps(entry, sort_keys=True))
    if failures:
        print(f"{len(failures)} tampering case(s) failed")
        return 1
    print(f"{len(CASES)} tampered copies rejected, unmodified evidence accepted")
    return 0


if __name__ == "__main__":
    sys.exit(main())
