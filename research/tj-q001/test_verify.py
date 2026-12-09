#!/usr/bin/env python3
"""Tampering tests for `verify.py`.

Each case copies the qualification evidence into a scratch study directory, damages exactly one
artifact in one of the five ways the assignment names, runs the real verifier against the damaged
copy, and requires a non-zero exit with the gate that should have caught it. The unmodified copy
must pass, so a verifier that fails everything cannot pass this test either.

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
    shutil.copy2(HERE / "protocol.json", destination / "protocol.json")
    shutil.copy2(HERE / "environment.json", destination / "environment.json")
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


CASES = [
    ("skipped_trial_counted_as_pass", tamper_skipped_trial),
    ("invalidation_without_warm_hit", tamper_invalidation_without_warm_hit),
    ("incorrect_hit_hidden_by_control_failure", tamper_hidden_incorrect_hit),
    ("planted_mismatch_as_verified_success", tamper_planted_as_verified_success),
    ("missing_mandatory_regression", tamper_missing_regression),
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
