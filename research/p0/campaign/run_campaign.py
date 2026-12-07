#!/usr/bin/env python3
"""Independent-oracle differential campaign for the P0 audit (version 2).

Per case:

 1. build paired pre-state A and record a candidate with TraceJIT,
 2. replay any retained-candidate sequence, then run TraceJIT warm in A,
 3. apply the preregistered mutation to obtain the decision-stage pre-state B,
 4. measure B with harness-owned filesystem calls, then run one TraceJIT decision invocation,
 5. rebuild B **without TraceJIT** (native fixture executions only), reproduce its timestamps
    from the measurement, verify equivalence on type, content, size, mode, ownership, link
    count, in-workspace hardlink topology and nanosecond timestamps, and mark the case
    inconclusive if any dimension differs,
 6. run the same command natively from the verified reconstruction, then compare observations.

The oracle path never invokes TraceJIT and never reads the candidate cache, so an incorrect
restore cannot help construct the oracle's own starting state (review B2). Verdict fields are
independent: a failed warm control cannot suppress a decision-stage divergence (review B1).
"""
import argparse
import copy
import hashlib
import json
import os
import pathlib
import resource
import shutil
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import p0_harness as harness  # noqa: E402

REPO = HERE.parent.parent.parent
TRACEJIT = REPO / "target/release/tracejit"
DRIVER_SOURCE = HERE / "p0_driver.c"
DRIVER = HERE / "bin" / "p0-driver"
DEFAULT_MATRIX = HERE / "matrix_v2.json"
ORIGINAL_MATRIX = HERE / "matrix.json"
BASE_ENV_KEYS = ("PATH", "HOME", "TMPDIR", "LANG", "LC_ALL", "TZ")


REVIEWED_BASE = "8718b9a466ac75d673c86a820af9726843d595ed"


def git_output(*arguments):
    try:
        return subprocess.run(["git", *arguments], cwd=REPO, capture_output=True, text=True,
                              timeout=30).stdout.strip()
    except Exception:  # noqa: BLE001 - provenance is best effort, recorded as empty
        return ""


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_driver():
    DRIVER.parent.mkdir(parents=True, exist_ok=True)
    if DRIVER.exists() and DRIVER.stat().st_mtime >= DRIVER_SOURCE.stat().st_mtime:
        return
    subprocess.run(
        ["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread", str(DRIVER_SOURCE),
         "-o", str(DRIVER)],
        check=True,
    )


# ----------------------------------------------------------------------------- workspace states
def build_state(root, spec):
    for entry in spec.get("dirs", []):
        path = root / entry["path"]
        path.mkdir(parents=True, exist_ok=True)
        os.chmod(path, entry.get("mode", 0o755))
    for entry in spec.get("files", []):
        path = root / entry["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(entry["data"].encode())
        os.chmod(path, entry.get("mode", 0o644))
        if "mtime" in entry:
            os.utime(path, ns=(entry["mtime"] * 10**9, entry["mtime"] * 10**9))
    for entry in spec.get("symlinks", []):
        path = root / entry["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink() or path.exists():
            path.unlink()
        os.symlink(entry["target"], path)
    for entry in spec.get("hardlinks", []):
        path = root / entry["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink() or path.exists():
            path.unlink()
        os.link(root / entry["target"], path)


def apply_mutation(root, mutation):
    if not mutation:
        return
    for relative in mutation.get("remove", []):
        path = root / relative
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
    for entry in mutation.get("rename", []):
        os.rename(root / entry["from"], root / entry["to"])
    for entry in mutation.get("dirs", []):
        (root / entry["path"]).mkdir(parents=True, exist_ok=True)
        os.chmod(root / entry["path"], entry.get("mode", 0o755))
    for entry in mutation.get("chmod", []):
        os.chmod(root / entry["path"], entry["mode"])
    for entry in mutation.get("touch", []):
        path = root / entry["path"]
        os.utime(path, ns=(entry["mtime"] * 10**9, entry["mtime"] * 10**9))
    for entry in mutation.get("files", []):
        path = root / entry["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():
            path.unlink()
        path.write_bytes(entry["data"].encode())
        os.chmod(path, entry.get("mode", 0o644))
        if "mtime" in entry:
            os.utime(path, ns=(entry["mtime"] * 10**9, entry["mtime"] * 10**9))
    for entry in mutation.get("symlinks", []):
        path = root / entry["path"]
        if path.is_symlink() or path.exists():
            path.unlink()
        os.symlink(entry["target"], path)
    for entry in mutation.get("hardlinks", []):
        path = root / entry["path"]
        if path.is_symlink() or path.exists():
            path.unlink()
        os.link(root / entry["target"], path)


# ------------------------------------------------------------------------------- invocation
def make_runtime(case, overrides):
    runtime = {
        "env": dict(case["runtime"].get("env") or {}),
        "umask": case["runtime"].get("umask", 0o022),
        "nofile": case["runtime"].get("nofile"),
        "stdin": dict(case["runtime"].get("stdin") or {"kind": "devnull"}),
        "cwd": case["command"].get("cwd") or ".",
        "contract": case["command"].get("contract"),
    }
    if overrides:
        for key in ("env", "umask", "nofile", "stdin", "cwd"):
            if key in overrides and overrides[key] is not None:
                runtime[key] = overrides[key]
        if overrides.get("env"):
            runtime["env"] = dict(overrides["env"])
        if overrides.get("contract") == "":
            runtime["contract"] = None
        elif overrides.get("contract"):
            runtime["contract"] = overrides["contract"]
    return runtime


def process_env(runtime, cache=None):
    env = {key: os.environ[key] for key in BASE_ENV_KEYS if key in os.environ}
    if cache is not None:
        env["TRACEJIT_CACHE_DIR"] = str(cache)
    env["GLIBC_TUNABLES"] = os.environ.get("GLIBC_TUNABLES", "glibc.malloc.tcache_count=0")
    env.update(runtime.get("env") or {})
    return env


def child_setup(runtime):
    umask = runtime["umask"]
    nofile = runtime.get("nofile")

    def setup():
        os.umask(umask)
        if nofile:
            resource.setrlimit(resource.RLIMIT_NOFILE, (nofile, nofile))

    return setup


def open_stdin(runtime, root):
    stdin = runtime.get("stdin") or {"kind": "devnull"}
    if stdin.get("kind") == "file":
        return open(root / stdin["path"], "rb")
    return subprocess.DEVNULL


def command_identity(case, runtime):
    return {
        "tracejit": [str(TRACEJIT), "run", "--admission", "always", "--json"]
        + (["--guard-mode", "fast"] if case["command"].get("guard_mode") == "fast" else [])
        + (["--contract", runtime["contract"]] if runtime.get("contract") else [])
        + ["--", str(DRIVER)] + list(case["command"]["argv"]),
        "native": [str(DRIVER)] + list(case["command"]["argv"]),
        "cwd": runtime["cwd"],
        "umask": oct(runtime["umask"]),
        "nofile": runtime.get("nofile"),
        "stdin": runtime["stdin"],
        "env": process_env(runtime, "CACHE"),
    }


def describe_run(completed, argv, extra=None):
    report = None
    error = None
    try:
        report = json.loads(completed.stdout.decode())
    except Exception as exception:  # noqa: BLE001 - recorded as evidence
        error = f"{type(exception).__name__}: {exception}"
    summary = {
        "kind": (report or {}).get("kind"),
        "cache_decision": (report or {}).get("cache_decision"),
        "classification": (report or {}).get("classification"),
        "decision_reason": (report or {}).get("decision_reason"),
        "reasons": (report or {}).get("reasons") or [],
        "eligible_for_reuse": (report or {}).get("eligible_for_reuse"),
        "contract": (report or {}).get("contract"),
        "reuse_assumption": (report or {}).get("reuse_assumption"),
        "guards": (report or {}).get("guards"),
        "execution_id": (report or {}).get("execution_id"),
        "dependency_count": (report or {}).get("dependency_count"),
        "output_count": (report or {}).get("output_count"),
        "parse_error": error,
        "process_returncode": completed.returncode,
    }
    return {
        "invocation": argv,
        "summary": summary,
        "stdout_sha256": hashlib.sha256(completed.stdout).hexdigest(),
        "stdout_len": len(completed.stdout),
        "stderr_text": completed.stderr.decode("utf-8", "replace")[-4000:],
        "stderr_len": len(completed.stderr),
        "raw": report,
        "extra": extra or {},
    }


def invoke_tracejit(case, root, cache, runtime, label=""):
    argv = command_identity(case, runtime)["tracejit"]
    stdin = open_stdin(runtime, root)
    started = time.time()
    try:
        completed = subprocess.run(
            argv,
            cwd=root / runtime["cwd"],
            env=process_env(runtime, cache),
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            preexec_fn=child_setup(runtime),
            timeout=120,
        )
    finally:
        if stdin is not subprocess.DEVNULL:
            stdin.close()
    described = describe_run(completed, argv, {"label": label, "elapsed_s": round(time.time() - started, 4)})
    return described


def invoke_native(case, root, runtime):
    argv = command_identity(case, runtime)["native"]
    stdin = open_stdin(runtime, root)
    try:
        completed = subprocess.run(
            argv,
            cwd=root / runtime["cwd"],
            env=process_env(runtime),
            stdin=stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            preexec_fn=child_setup(runtime),
            timeout=120,
        )
    finally:
        if stdin is not subprocess.DEVNULL:
            stdin.close()
    return {"stdout": completed.stdout, "stderr": completed.stderr,
            "exit": completed.returncode, "invocation": argv}


def contract_names_match(requested, reported):
    """Compare a CLI contract selector with the canonical identifier the CLI reports.

    `allocator-entropy-v1` is reported as `tracejit.allocator-entropy.v1`; activation is the
    question, not spelling, so both are reduced to the same dotted/trailing-version form.
    """
    def normalize(name):
        if not name:
            return name
        name = name.lower()
        if name.startswith("tracejit."):
            name = name[len("tracejit."):]
        return name.replace("-", ".")

    return normalize(requested) == normalize(reported)


def replay_native(case, root, runtime):
    """Rebuild pre-state A by executing the fixture natively. No TraceJIT, no cache."""
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    build_state(root, case["prestate"])
    invoke_native(case, root, runtime)
    sequence_env = case["runtime"].get("sequence_env") or []
    for index, step in enumerate(case["runtime"].get("sequence") or []):
        apply_mutation(root, {"files": [{"path": step[0], "data": step[1]}]})
        step_runtime = make_runtime(case, {"env": sequence_env[index]}) if index < len(sequence_env) else runtime
        invoke_native(case, root, step_runtime)
    invoke_native(case, root, runtime)
    apply_mutation(root, case["mutation"])


def observation_from(report, workspace):
    return {
        "stdout": bytes((report or {}).get("stdout_bytes") or []),
        "stderr": bytes((report or {}).get("stderr_bytes") or []),
        "exit": (report or {}).get("exit_code", 0),
        "manifest": workspace,
    }


# ------------------------------------------------------------------------------- one case
def run_case(case, out_dir, keep=False):
    identifier = case["id"]
    scratch = out_dir / "scratch"
    root = scratch / "work" / identifier
    cache = scratch / "cache" / identifier
    shutil.rmtree(root, ignore_errors=True)
    shutil.rmtree(cache, ignore_errors=True)
    root.mkdir(parents=True)
    cache.mkdir(parents=True)

    runtime = make_runtime(case, None)
    run_runtime = make_runtime(case, case["mutation"])
    evidence = {
        "id": identifier,
        "family": case["family"],
        "seed": case["seed"],
        "control": case["control"],
        "hypothesis": case["hypothesis"],
        "prediction_declared": case["prediction"],
        "duplicate_of": case.get("duplicate_of"),
        "equivalence_scope": case.get("equivalence_scope", "native"),
        "command": case["command"],
        "runtime": {key: runtime[key] for key in ("umask", "nofile", "cwd", "contract")}
        | {"env": runtime["env"], "stdin": runtime["stdin"]},
        "mutation_runtime": {key: run_runtime[key] for key in ("umask", "nofile", "cwd", "contract")}
        | {"env": run_runtime["env"], "stdin": run_runtime["stdin"]},
        "prestate": case["prestate"],
        "mutation": case["mutation"],
        "sequence": case["runtime"].get("sequence"),
        "sequence_env": case["runtime"].get("sequence_env"),
        "runs": {},
    }

    build_state(root, case["prestate"])
    evidence["runs"]["cold"] = invoke_tracejit(case, root, cache, runtime, "cold")
    sequence_env = case["runtime"].get("sequence_env") or []
    for index, step in enumerate(case["runtime"].get("sequence") or []):
        apply_mutation(root, {"files": [{"path": step[0], "data": step[1]}]})
        step_runtime = make_runtime(case, {"env": sequence_env[index]}) if index < len(sequence_env) else runtime
        evidence["runs"][f"sequence_{index}"] = invoke_tracejit(case, root, cache, step_runtime, "sequence")
    evidence["runs"]["warm"] = invoke_tracejit(case, root, cache, runtime, "warm")

    apply_mutation(root, case["mutation"])
    pre_decision = harness.measure(root)

    decision = invoke_tracejit(case, root, cache, run_runtime, "decision")
    evidence["runs"]["decision"] = decision
    decision_workspace = harness.measure(root)
    # A restored output is a path the decision demonstrably wrote, never a path assumed from the
    # case definition; timestamp classification depends on this set.
    written_paths = harness.modified_paths(pre_decision, decision_workspace)
    cached_observation = observation_from(decision["raw"], decision_workspace)

    replay_native(case, root, runtime)
    normalized = harness.normalize_times(root, pre_decision)
    rebuilt = harness.measure(root)
    equivalence = harness.compare_states(pre_decision, rebuilt)
    equivalence["normalized_timestamps"] = len(normalized)

    oracle = invoke_native(case, root, run_runtime)
    oracle_workspace = harness.measure(root)
    # A second, independent determination of the command's outputs: the paths the fresh execution
    # itself created or changed. The restored-output classification uses the union of both sides.
    oracle_written = harness.modified_paths(rebuilt, oracle_workspace)
    oracle_observation = {
        "stdout": oracle["stdout"],
        "stderr": oracle["stderr"],
        "exit": oracle["exit"],
        "manifest": oracle_workspace,
    }

    observation = harness.compare_observations(
        cached_observation, oracle_observation, written_paths | oracle_written)
    runs = {"warm": evidence["runs"]["warm"], "decision": decision}
    verdict = harness.classify(case, runs, observation, equivalence,
                               case.get("equivalence_scope", "native"))
    prediction = harness.evaluate_prediction(case, runs, observation)

    parse_error = bool(evidence["runs"]["warm"]["summary"]["parse_error"]
                       or decision["summary"]["parse_error"])
    if parse_error:
        case_status = "error"
    else:
        # Unverified content is never full validity (review R2-1).
        case_status = harness.reconstruction_status(equivalence)

    evidence.update({
        "decision_contract": decision["summary"]["contract"],
        "contract_requested": run_runtime.get("contract"),
        "contract_name_matches": contract_names_match(
            run_runtime.get("contract"), decision["summary"]["contract"]
        ),
        "contract_activated": (
            contract_names_match(run_runtime.get("contract"), decision["summary"]["contract"])
            if run_runtime.get("contract") else decision["summary"]["contract"] is None
        ),
        "pre_decision_state": pre_decision,
        "written_paths": sorted(written_paths),
        "oracle_written_paths": sorted(oracle_written),
        "reconstructed_state": rebuilt,
        "cached_workspace": decision_workspace,
        "oracle_workspace": oracle_workspace,
        "observation": observation,
        "verdict": verdict,
        "prediction": prediction,
        "case_status": case_status,
        "oracle_invocation": oracle["invocation"],
        "oracle_stdout_sha256": hashlib.sha256(oracle["stdout"]).hexdigest(),
        "oracle_stderr_sha256": hashlib.sha256(oracle["stderr"]).hexdigest(),
    })

    if not keep:
        shutil.rmtree(root, ignore_errors=True)
        shutil.rmtree(cache, ignore_errors=True)
    return evidence


# ----------------------------------------------------------------------------------- report
def provenance(matrix_path, out_dir):
    libc = "/lib/x86_64-linux-gnu/libc.so.6"
    info = {
        "campaign_version": 2,
        "run_id": out_dir.name,
        "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "reviewed_base": REVIEWED_BASE,
        "repo_head": git_output("rev-parse", "HEAD"),
        "worktree_clean": git_output("status", "--porcelain", "--untracked-files=no") == "",
        "worktree_changes": git_output("status", "--porcelain", "--untracked-files=no").splitlines(),
        "tracejit_sha256": sha256_file(TRACEJIT),
        "tracejit_version": subprocess.run([str(TRACEJIT), "--version"], capture_output=True,
                                          text=True).stdout.strip(),
        "driver_sha256": sha256_file(DRIVER),
        "driver_source_sha256": sha256_file(DRIVER_SOURCE),
        "harness_sha256": sha256_file(HERE / "run_campaign.py"),
        "harness_model_sha256": sha256_file(HERE / "p0_harness.py"),
        "matrix_path": str(matrix_path.relative_to(REPO)),
        "matrix_sha256": sha256_file(matrix_path),
        "original_matrix_sha256": sha256_file(ORIGINAL_MATRIX),
        "kernel_release": os.uname().release,
        "kernel_machine": os.uname().machine,
        "libc_sha256": sha256_file(libc) if os.path.exists(libc) else None,
        "gcc": subprocess.run(["cc", "--version"], capture_output=True, text=True).stdout.splitlines()[0],
        "python": sys.version.split()[0],
        "cpu_count": os.cpu_count(),
        "tested_sources": {
            name: sha256_file(HERE / name)
            for name in ("run_campaign.py", "p0_harness.py", "p0_driver.c")
        } | {"matrix_v2.json": sha256_file(matrix_path)},
        "default_umask": oct(os.umask(os.umask(0o022))),
    }
    if os.path.exists("/proc/sys/kernel/yama/ptrace_scope"):
        info["yama_ptrace_scope"] = pathlib.Path("/proc/sys/kernel/yama/ptrace_scope").read_text().strip()
    return info


def summary_document(results, environment, matrix, duration):
    counts = harness.aggregate(results)
    families = {}
    for record in results:
        bucket = families.setdefault(record["family"], {})
        key = record["verdict"]["outcome"] if record["case_status"] == "valid" else record["case_status"]
        bucket[key] = bucket.get(key, 0) + 1
    deviations = [
        {"id": record["id"], "deviations": record["prediction"]["deviations"],
         "stages": record["prediction"].get("stages")}
        for record in results if not record["prediction"]["satisfied"]
    ]
    stage_deviations = {"warm": 0, "decision": 0, "observation": 0}
    for entry in deviations:
        for stage, deviated in (entry["stages"] or {}).items():
            if deviated:
                stage_deviations[stage] += 1
    control_coverage = {}
    for record in results:
        family = control_coverage.setdefault(record["family"], {
            "cases": 0, "warm_hits": 0, "decision_deoptimisations": 0,
            "positive_hit_controls": 0, "verified_positive_hits": 0,
            "positive_hits_unverified_observation": 0, "positive_hit_failures": 0,
            "forced_invalidation_cases": 0, "demonstrated_invalidations": 0,
            "non_reuse_without_warm_hit": 0,
            "isolation_cases": 0, "demonstrated_isolation": 0,
            "planted_controls": 0, "planted_controls_detected": 0,
        })
        family["cases"] += 1
        status = record["prediction"].get("control_status")
        if record["control"] == "positive_hit":
            family["positive_hit_controls"] += 1
            if status == "verified_positive_hit":
                family["verified_positive_hits"] += 1
            elif status == "positive_hit_unverified_observation":
                family["positive_hits_unverified_observation"] += 1
            elif status == "positive_hit_failed":
                family["positive_hit_failures"] += 1
        if record["control"] == "forced_invalidation":
            family["forced_invalidation_cases"] += 1
            if status == "demonstrated_invalidation":
                family["demonstrated_invalidations"] += 1
            elif status == "non_reuse_without_warm_hit":
                family["non_reuse_without_warm_hit"] += 1
        if record["control"] == "isolation":
            family["isolation_cases"] += 1
            if status == "identity_isolation_demonstrated":
                family["demonstrated_isolation"] += 1
        if record["control"] == "planted_mismatch":
            family["planted_controls"] += 1
            if status == "planted_detected":
                family["planted_controls_detected"] += 1
        if record["verdict"]["warm_control_satisfied"]:
            family["warm_hits"] += 1
        if record["verdict"]["decision_result"] == "deoptimized":
            family["decision_deoptimisations"] += 1

    hits = [record for record in results
            if record["case_status"] == "valid"
            and record["verdict"]["decision_result"] == "hit"]
    timestamp_accounting = {"full_equality": {}}
    for bucket in ("exact", "measurement_induced_atime_only",
                   "documented_output_timestamp_boundary",
                   "unexplained_timestamp_difference", "unverified_content", "diverged"):
        timestamp_accounting["full_equality"][bucket] = sorted(
            record["id"] for record in hits
            if record["verdict"]["observational_equality"] == bucket)
    timestamp_accounting["hits_with_output_timestamp_differences"] = sorted(
        record["id"] for record in hits
        if record["observation"]["output_timestamp_differences"])
    timestamp_accounting["hits_with_unexplained_timestamp_differences"] = sorted(
        record["id"] for record in hits
        if record["observation"]["unexplained_timestamp_differences"])
    return {
        "campaign_version": 3,
        "case_count": len(results),
        "distinct_specifications": matrix.get("distinct_specifications"),
        "duplicate_records": [record["id"] for record in results if record.get("duplicate_of")],
        "matrix_version": matrix.get("matrix_version"),
        "matrix_amends_sha256": matrix.get("amends_sha256"),
        "timestamp_accounting": timestamp_accounting,
        "reconstruction_not_valid": [record["id"] for record in results
                                     if record["case_status"] != "valid"],
        "reconstruction_status": {
            status: sum(1 for record in results if record["case_status"] == status)
            for status in sorted({record["case_status"] for record in results})
        },
        "counts": counts,
        "families": families,
        "control_coverage": control_coverage,
        "prediction_deviations": deviations,
        "prediction_deviations_by_stage": stage_deviations,
        "false_hits": [record["id"] for record in results
                       if record["verdict"]["outcome"] == "false_hit"],
        "planted_controls": [record["id"] for record in results
                             if record["verdict"]["outcome"] == "false_hit_boundary"],
        "duration_s": round(duration, 2),
        "environment": environment,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--matrix", default=str(DEFAULT_MATRIX))
    parser.add_argument("--out-dir", help="evidence directory (required unless --list/--selftest)")
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--keep", action="store_true")
    arguments = parser.parse_args()

    if arguments.selftest:
        import test_p0_harness

        test_p0_harness.main()
        return

    matrix_path = pathlib.Path(arguments.matrix).resolve()
    document = json.loads(matrix_path.read_text())
    cases = document["cases"]
    if arguments.list:
        for case in cases:
            print(case["id"], case["family"], " ".join(case["command"]["argv"]),
                  "duplicate_of=" + str(case.get("duplicate_of")))
        return
    if not arguments.out_dir:
        sys.exit("--out-dir is required; evidence directories are never overwritten implicitly")
    out_dir = pathlib.Path(arguments.out_dir).resolve()
    if (out_dir / "results.jsonl").exists():
        sys.exit(f"refusing to overwrite existing evidence in {out_dir}")
    if arguments.only:
        wanted = set(arguments.only)
        cases = [case for case in cases if case["id"] in wanted]
        missing = wanted - {case["id"] for case in cases}
        if missing:
            sys.exit(f"unknown case ids: {sorted(missing)}")

    ensure_driver()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "scratch").mkdir(parents=True, exist_ok=True)
    environment = provenance(matrix_path, out_dir)
    started = time.time()
    results = []
    with open(out_dir / "results.jsonl", "w", encoding="utf-8") as results_file:
        for index, case in enumerate(cases, 1):
            evidence = run_case(case, out_dir, keep=arguments.keep)
            evidence["environment"] = environment
            results.append(evidence)
            results_file.write(json.dumps(evidence, sort_keys=True) + "\n")
            results_file.flush()
            verdict = evidence["verdict"]
            print(
                f"[{index:3d}/{len(cases)}] {case['id']:<14}"
                f" warm={verdict['warm_result']:<12} decision={verdict['decision_result']:<12}"
                f" obs={verdict['decision_correctness']:<28} outcome={verdict['outcome']:<16}"
                f" status={evidence['case_status']}",
                flush=True,
            )
    summary = summary_document(results, environment, document, time.time() - started)
    harness.dump_json(out_dir / "summary.json", summary)
    harness.dump_json(out_dir / "environment.json", environment)
    (out_dir / "predictions.json").write_text(
        json.dumps(summary["prediction_deviations"], indent=1) + "\n"
    )
    shutil.rmtree(out_dir / "scratch", ignore_errors=True)
    print(json.dumps(summary["counts"], indent=2, sort_keys=True))
    print(f"false hits: {summary['false_hits']}")
    print(f"planted controls detected: {summary['planted_controls']}")
    print(f"prediction deviations: {len(summary['prediction_deviations'])}")


if __name__ == "__main__":
    main()
